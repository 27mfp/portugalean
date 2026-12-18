#!/usr/bin/env python3
"""Write the portal: a reading site for the ingested codes, into build/site/lei.

One page per article, with every resolved citation as a link to the unit it names, the
article's status and amendment history, what it cites and what cites it, and the defect
candidates found in it. Around them: a home page with search, a table of contents per
code, a page that checks the citations of a document in the browser, a page that collects
readings of the candidates, and a page for questions in plain Portuguese.

Everything is read from the database the pipeline builds (build/ptlaw.sqlite, after
`make import references`) and from the committed reports and readings. Nothing on the
pages is typed here but the copy. No language model is involved anywhere in this build.

usage: python3 portal/build.py [--db build/ptlaw.sqlite] [--as-of YYYY-MM-DD]
                               [--out build/site/lei] [--service-url URL [--ask]]
"""

from __future__ import annotations

import argparse
import bisect
import gzip
import html
import json
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlencode

# Feature modules (portal/features/) import this module as `build`; run as a script it is
# __main__, and a second import would make a second, empty copy of SITE and the helpers.
sys.modules.setdefault("build", sys.modules[__name__])
ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
sys.path.insert(1, str(ROOT))
import features  # noqa: E402
from ptlaw.parsers import eurlex  # noqa: E402

REPO = "https://github.com/microchipgnu/portugalean"
ISSUE_FORM = ROOT / ".github" / "ISSUE_TEMPLATE" / "contest-finding.yml"
ISSUE_URL = REPO + "/issues/new?template=contest-finding.yml"

# Presentation order: the Constitution, then civil and criminal law, procedure, labour, tax.
# A code not listed here is placed after these, alphabetically.
ORDER = ["crp", "cc", "cp", "cpc", "cpp", "ct", "cirs", "circ", "civa"]
# DRE's designation, before " - ", is used as the heading; this one is too long for that.
SHORT = {"circ": "Código do IRC"}
# Words a reader types for a code, besides its acronym. Used by the search and the
# document check (the browser code reads them from data/codes.json).
ALIASES = {
    "crp": ["constituição", "constituição da república portuguesa", "crp"],
    "cc": ["código civil", "cc", "c.c.", "c.c", "cód. civil", "c. civil", "civil"],
    "cp": ["código penal", "cp", "c.p.", "c.p", "cód. penal", "c. penal", "penal"],
    "cpc": ["código de processo civil", "processo civil", "cpc", "c.p.c.", "c.p.c", "cód. proc. civil", "cód. processo civil", "c. proc. civil", "cód. proc. civ."],
    "cpp": ["código de processo penal", "processo penal", "cpp", "c.p.p.", "c.p.p", "cód. proc. penal", "cód. processo penal", "c. proc. penal"],
    "ct": ["código do trabalho", "trabalho", "ct", "c.t.", "c.t", "cód. trabalho", "cód. do trabalho"],
    "cirs": ["código do irs", "cirs", "código do imposto sobre o rendimento das pessoas singulares", "irs"],
    "circ": ["código do irc", "circ", "código do imposto sobre o rendimento das pessoas coletivas", "irc"],
    "civa": ["código do iva", "civa", "código do imposto sobre o valor acrescentado", "iva"],
}
CONTAINERS = {"livro", "parte", "titulo", "subtitulo", "capitulo", "seccao", "subseccao", "divisao", "subdivisao"}
TRANSPARENT = {"diploma", "anexo"}
MARKER = ".portal-build"
LINKED = {"resolved", "resolved_revoked", "resolved_suspended", "target_missing"}
STATUS_PT = {"in_force": "em vigor", "revoked": "revogado", "suspended": "suspenso"}
REF_PT = {
    "resolved": "em vigor",
    "resolved_revoked": "revogado",
    "resolved_suspended": "suspenso",
    "target_missing": "não existe",
}
RULE_PT = {
    "nonexistent_target": "Remete para «{q}», que não existe no texto.",
    "repealed_target": "Remete para «{q}», que está revogado.",
    "suspended_target": "Remete para «{q}», que está suspenso.",
    "repealed_act": "Remete para «{q}», de um diploma sem nenhum artigo em vigor.",
}
VERDICT_PT = {
    "confirmed": "confirmado nos diplomas publicados",
    "uncertain": "incerto: a norma citada pode ainda aplicar-se",
    "rejected": "rejeitado: não é um defeito",
}
MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


# ---- small helpers -------------------------------------------------------------------------

def web(url: object) -> str:
    """A link taken from the data, only if it is an ordinary web address."""
    url = str(url or "").strip()
    return url if re.match(r"^https?://[^\s\"'<>]+$", url) else ""


def e(text: object) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def day(iso: str | None) -> str:
    """'2026-12-10' -> '10 dez 2026'."""
    if not iso or not re.match(r"\d{4}-\d{2}-\d{2}", iso):
        return iso or ""
    y, m, d = iso[:10].split("-")
    return f"{int(d)} {MONTHS[int(m) - 1]} {y}"


def count(n: int) -> str:
    """Portuguese grouping with a thin space: 12 812."""
    return f"{n:,}".replace(",", " ")


def clean_epigrafe(text: str | None) -> str:
    """Older codes print the heading in parentheses, '(Actos proibidos ao tutor)', and many
    container headings in capitals, 'DIREITO DA FAMÍLIA'. Display only; the data keeps both."""
    text = (text or "").strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    if text.isupper() and len(text) > 3:
        text = text.capitalize()
    return text


def code_name(inst: dict) -> str:
    return SHORT.get(inst["slug"], inst["name"].split(" - ")[0].strip())


def article_key(inst: dict, article_id: str) -> str:
    """The article's file name inside its code's folder: '1937', '10-A', 'b0-art-1', 'frag-…'."""
    tail = article_id.split("#", 1)[1]
    prefix = f"b{inst['principal_body']}/art-"
    if tail.startswith(prefix):
        return tail[len(prefix):]
    return tail.replace("/", "-")


def unit_anchor(unit_id: str, article_id: str) -> str:
    """'…#b1/art-1937/n-2/al-e' inside '…#b1/art-1937' -> 'n-2-al-e'."""
    return unit_id[len(article_id) + 1:].replace("/", "-")


def where(path: str | None) -> str:
    """'Diploma > Anexo > … > Artigo 463.º > n.º 3' -> 'Artigo 463.º, n.º 3'."""
    path = path or ""
    return ", ".join(path[max(path.find("Artigo"), 0):].split(" > "))


def snippet(text: str, start: int, end: int, before: int = 90, after: int = 70) -> str:
    """The words around [start, end) with the cited words marked; cut at word boundaries."""
    a, b = max(0, start - before), min(len(text), end + after)
    if a > 0:
        space = text.find(" ", a, start)
        a = space + 1 if space != -1 else a
    if b < len(text):
        space = text.rfind(" ", end, b)
        b = space if space != -1 else b
    head = ("…" if a > 0 else "") + text[a:start]
    tail = text[end:b] + ("…" if b < len(text) else "")
    flat = lambda s: re.sub(r"\s+", " ", plain(s))  # noqa: E731
    return f"{e(flat(head))}<mark>{e(flat(text[start:end]))}</mark>{e(flat(tail))}"


# DRE's consolidated text carries a little HTML: <br/> between units (110 articles of the nine
# codes), links to EUR-Lex (15), one table (CIRS art. 68.º); and some codes (CPC, CIRC)
# separate units with a bare carriage return. Offsets of units and citations count every
# character of that text, so it is cut into runs, never rewritten.
MARKUP = re.compile(
    rf"{eurlex.LINK.pattern}|<table\b.*?</table\s*>|<br\s*/?>|</?div\b[^>]*>|</?a\b[^>]*>|\r\n|\r|\n",
    re.I | re.S,
)


def segments(text: str) -> list[tuple[str, int, int]]:
    """(kind, start, end) over the text: kind is text, break, table, or drop (a tag that
    carries no words, such as a link's)."""
    out, pos = [], 0
    for m in MARKUP.finditer(text):
        if m.start() > pos:
            out.append(("text", pos, m.start()))
        if m["label"]:
            # CIRC 95.º, n.º 3. Keep the printed number at its source offsets,
            # even if the opening tag has no '>' or the closing tag is damaged.
            a, b = m.span("label")
            out.extend((("drop", m.start(), a), ("text", a, b), ("drop", b, m.end())))
            pos = m.end()
            continue
        token = m.group(0).lower()
        kind = "table" if token.startswith("<table") else "drop" if token.startswith(("<a", "</a")) else "break"
        out.append((kind, m.start(), m.end()))
        pos = m.end()
    if pos < len(text):
        out.append(("text", pos, len(text)))
    return out


CUT_HEAD = re.compile(r'^(?:/?(?:br|a|div|td|tr|th|table)\s*/?|[^<>]*="[^"]*"[^<>]*)>', re.I)


def plain(text: str) -> str:
    """The words of a stretch of DRE text, markup out (previews, snippets, data files). A
    stretch cut out of an article may start or end inside a tag; those halves go too."""
    if "\ufffd" in text:
        text = eurlex.LINK.sub(r"\g<label>", text)
    text = re.sub(r"<br\s*/?>|</?(div|tr|p)\b[^>]*>|\r\n?", "\n", text, flags=re.I)
    text = re.sub(r"</t[dh]\s*>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]*>", "", text)
    # The tail of a tag cut at the start ('br/>', 'title="…">') and the head of one cut at the end.
    text = CUT_HEAD.sub("", text, count=1)
    return re.sub(r"<[^>]*$", "", text)


class _Table(HTMLParser):
    """DRE's table markup with every attribute dropped but colspan and rowspan."""

    KEEP = {"table", "thead", "tbody", "tr", "th", "td"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.KEEP:
            spans = "".join(f' {k}="{int(v)}"' for k, v in attrs if k in ("colspan", "rowspan") and v and v.isdigit())
            self.out.append(f"<{tag}{spans}>")
        elif tag == "br":
            self.out.append("<br>")

    def handle_endtag(self, tag):
        if tag in self.KEEP:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        self.out.append(e(data))


def clean_table(raw: str) -> str:
    parser = _Table()
    parser.feed(raw)
    parser.close()
    return f'<div class="tbl"><table class="lawtable">{"".join(parser.out).replace("<table>", "", 1).rsplit("</table>", 1)[0]}</table></div>'


def fix_label(text: str) -> str:
    """DRE prints 78 article labels without the ordinal sign: 'Artigo 552', 'Artigo 112-A'."""
    return re.sub(r"\bArtigo (\d+)(-[A-Z]+)?(?=$|[,\s)])", lambda m: f"Artigo {m.group(1)}.º{m.group(2) or ''}", text)


def published(title: str | None) -> str | None:
    """'Lei n.º 13/2019 - Diário da República n.º 30/2019, Série I de 2019-02-12' -> '2019-02-12'."""
    found = re.findall(r"\d{4}-\d{2}-\d{2}", title or "")
    return found[-1] if found else None


def act_name(title: str | None) -> str:
    return (title or "").split(" - ")[0]


def issue_options(field: str) -> list[str]:
    """The options of a dropdown in the issue form, so that prefilled values match it."""
    lines = ISSUE_FORM.read_text(encoding="utf-8").splitlines()
    options, inside, listing = [], False, False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("- type:"):
            inside = listing = False
        if stripped == f"id: {field}":
            inside = True
        elif inside and stripped == "options:":
            listing = True
        elif inside and listing:
            if stripped.startswith("- "):
                options.append(stripped[2:])
            elif stripped:
                listing = False
    return options


# ---- the data ------------------------------------------------------------------------------

class Corpus:
    """The database and the committed reports, indexed for the pages."""

    def __init__(self, db: Path, as_of: str):
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        self.as_of = as_of
        self.instruments = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM instrument")}
        self.provisions = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM provision ORDER BY instrument_id, ord")}
        self.refs = [dict(r) for r in conn.execute("SELECT * FROM reference ORDER BY source_article_id, start, id")]
        self.amendments: dict[str, list[dict]] = defaultdict(list)
        for r in conn.execute("SELECT * FROM amendment ORDER BY provision_id, seq"):
            self.amendments[r["provision_id"]].append(dict(r))
        conn.close()

        self.slugs = sorted(
            (i["slug"] for i in self.instruments.values()),
            key=lambda s: (ORDER.index(s) if s in ORDER else len(ORDER), s),
        )
        self.by_slug = {i["slug"]: i for i in self.instruments.values()}
        self.children: dict[str | None, list[str]] = defaultdict(list)
        self.units: dict[str, list[dict]] = defaultdict(list)
        self.articles: dict[str, list[dict]] = defaultdict(list)  # instrument -> articles in order
        for p in self.provisions.values():
            self.children[p["parent_id"]].append(p["id"])
            if p["kind"] == "artigo":
                self.articles[p["instrument_id"]].append(p)
            elif p["article_id"] and p["article_id"] != p["id"]:
                self.units[p["article_id"]].append(p)

        self.outgoing: dict[str, list[dict]] = defaultdict(list)
        self.incoming: dict[str, list[dict]] = defaultdict(list)
        for ref in self.refs:
            self.outgoing[ref["source_article_id"]].append(ref)
            target = self.article_of(ref["target_id"])
            if ref["status"] in LINKED and target and target != ref["source_article_id"]:
                self.incoming[target].append(ref)

        self.defects = self._defects()
        self.catalog, self.full_report = self._catalog(db), self._full_report()

    def _catalog(self, db: Path) -> dict[str, dict]:
        """DRE's list of consolidated acts (titles, numbers, addresses; text only for the ingested ones), by key."""
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        try:
            return {r["key"]: dict(r) for r in conn.execute("SELECT * FROM catalog") if not r["error"]}
        except sqlite3.OperationalError:
            return {}
        finally:
            conn.close()

    def _full_report(self) -> dict:
        """The pipeline's run over every consolidated act, if it was committed (reports/<as-of>-all)."""
        path = ROOT / "reports" / f"{self.as_of}-all" / "report.json.gz"
        return json.loads(gzip.decompress(path.read_bytes())) if path.exists() else {}

    def article_of(self, provision_id: str | None) -> str | None:
        p = self.provisions.get(provision_id or "")
        if not p:
            return None
        return p["id"] if p["kind"] == "artigo" else p["article_id"]

    def inst(self, provision_id: str) -> dict:
        return self.instruments[self.provisions[provision_id]["instrument_id"]]

    def url(self, provision_id: str, base: str) -> str:
        """Relative link to the article page holding this provision, with the unit's anchor."""
        article = self.article_of(provision_id)
        inst = self.inst(article)
        link = f"{base}{inst['slug']}/{quote(article_key(inst, article))}.html"
        if provision_id != article:
            link += "#" + unit_anchor(provision_id, article)
        return link

    def body_note(self, provision_id: str) -> str:
        """'' for the code itself; otherwise which part of the diploma the article is in. The
        approving decree and the annexes number their articles from 1 too."""
        p = self.provisions[provision_id]
        inst = self.inst(provision_id)
        if p["body"] is None or p["body"] == inst["principal_body"]:
            return ""
        if p["body"] == 0:
            return "diploma de aprovação"
        labels = {b["body"]: b["label"] for b in json.loads(inst["bodies"])}
        return labels.get(p["body"], f"corpo {p['body']}")

    def label(self, provision_id: str, with_code: bool = True) -> str:
        p = self.provisions[provision_id]
        text = fix_label(where(p["path"]) or p["label"] or provision_id)
        note = self.body_note(provision_id)
        if note:
            text += f" ({note})"
        return f"{text} · {self.inst(provision_id)['slug'].upper()}" if with_code else text

    def unit_text(self, provision_id: str) -> str:
        p = self.provisions[provision_id]
        if p["kind"] == "artigo":
            return plain(p["text"] or "")
        article = self.provisions[p["article_id"]]
        return plain((article["text"] or "")[p["text_start"]:p["text_end"]])

    def citations_of(self, article_id: str) -> list[dict]:
        """What cites this article, one entry per citing unit and place: the page and the
        data files count the same list."""
        seen, out = set(), []
        refs = sorted(self.incoming.get(article_id, []), key=lambda r: (self.provisions[r["source_id"]]["instrument_id"] != self.provisions[article_id]["instrument_id"], self.provisions[r["source_article_id"]]["ord"], r["start"]))
        for ref in refs:
            key = (ref["source_id"], ref["start"])
            if key not in seen:
                seen.add(key)
                out.append(ref)
        return out

    def _defects(self) -> dict[str, list[dict]]:
        """Article id -> defect candidates of the reviewed report, with their readings."""
        report_path = ROOT / "reports" / self.as_of / "report.json"
        found: dict[str, list[dict]] = defaultdict(list)
        if not report_path.exists():
            return found
        report = json.loads(report_path.read_text(encoding="utf-8"))
        readings: dict[str, list[dict]] = defaultdict(list)
        for path in sorted((ROOT / "datasets/reviews/contributed" / self.as_of).glob("F-*.json")):
            reading = json.loads(path.read_text(encoding="utf-8"))
            readings[reading["finding"]].append(reading)
        for defect in report["defects"]:
            article = self.article_of(defect["source"]["provision"])
            if article:
                defect = dict(defect, readings=readings.get(defect["id"], []))
                found[article].append(defect)
        return found

    def all_defects(self) -> list[dict]:
        return sorted((d for ds in self.defects.values() for d in ds), key=lambda d: d["rank"] or 0)


def lawyer_readings(defect: dict) -> list[dict]:
    return [r for r in defect["readings"] if r["reviewer"]["kind"] == "lawyer"]


def ai_verdict(defect: dict) -> str | None:
    review = defect.get("review")
    if review and review["reviewer"].startswith("AI agent"):
        return review["verdict"]
    return None


# ---- page frame ----------------------------------------------------------------------------

# Set by build(): whether the question service is offered on the pages.
# "as_of" goes in every footer: without a daily refresh, "em vigor" on a page is only true on
# the snapshot date, and the reader has to see which date that is. "index" is off until the
# owner turns it on, so that search engines do not keep copies of a text that is ageing.
SITE = {"ask": False, "as_of": "", "index": False}


def frame(title: str, body: str, base: str, here: str = "", scripts: tuple[str, ...] = ("app.js",), meta: str = "", search: bool = True, kind: str = "page") -> str:
    nav = [(href, label) for _, (href, label) in features.NAV]
    nav += [("verificar.html", 'Verificar<span class="long"> documento</span>'), ("rever.html", 'Rever<span class="long"> remissões</span>')]
    if SITE["ask"]:
        nav.append(("perguntar.html", "Perguntar"))
    current = ' aria-current="page"'
    links = "".join(f'<a href="{base}{href}"{current if href == here else ""}>{label}</a>' for href, label in nav)
    names = list(dict.fromkeys([*scripts, *features.scripts_for(kind)]))
    tags = "".join(f'<script src="{base}assets/{s}" defer></script>' for s in names)
    finder = f"""<form class="find" role="search" action="{base}index.html">
    <label class="sr" for="find">Procurar um artigo</label>
    <input id="find" name="q" type="search" autocomplete="off" placeholder="Procurar: art. 1937 CC" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="find-hits">
    <ol class="hits" id="find-hits" role="listbox" hidden></ol>
  </form>"""
    robots = "" if SITE["index"] else '<meta name="robots" content="noindex">\n'
    return f"""<!doctype html>
<html lang="pt-PT">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="portal-base" content="{base}">
{robots}{meta}<title>{e(title)}</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%2337352f'/%3E%3Ctext x='16' y='23' font-size='20' text-anchor='middle' fill='white' font-family='Georgia'%3E%C2%A7%3C/text%3E%3C/svg%3E">
<link rel="stylesheet" href="{base}assets/style.css">
{tags}
</head>
<body>
<header class="top">
  <a class="brand" href="{base}index.html"><span class="mark">§</span>portugalean</a>
  {finder if search else ""}
  <nav>{links}</nav>
</header>
<main>
{body}
</main>
<footer class="foot">Texto consolidado do DRE em <time datetime="{e(SITE["as_of"])}">{e(day(SITE["as_of"]))}</time>, sem valor legal; alterações posteriores não estão aqui. A versão oficial é a do <a href="https://diariodarepublica.pt">Diário da República</a>. Nada aqui é aconselhamento jurídico. <a href="{REPO}">Código e método</a></footer>
</body>
</html>
"""


def chip(text: str, tone: str) -> str:
    return f'<span class="chip {tone}">{e(text)}</span>'


def status_chip(status: str) -> str:
    return chip(STATUS_PT.get(status, status), "ok" if status == "in_force" else "bad")


# ---- article page --------------------------------------------------------------------------

def article_number(art: str) -> re.Pattern:
    """'1777' or '10-A' as printed in a citation: '1777.º', '10.º-A'."""
    num, _, sfx = art.partition("-")
    tail = rf"\s*-\s*{re.escape(sfx)}" if sfx else ""
    return re.compile(rf"(?<![\d.]){re.escape(num)}(?:\s*\.?\s*º)?{tail}(?!\d)")


def link_spans(c: Corpus, article: dict, line_of) -> list[tuple[int, int, list[dict]]]:
    """Which words become links, and to what. The resolver reads one citation of several
    articles ('artigos 1776.º e 1777.º do Código Civil') as several references over the same
    words; each article number then gets its own link, so a repealed one shows as repealed.
    References that share words some other way (units of one article, a shared head) keep
    one link, coloured as a problem when any of them is one."""
    text = article["text"] or ""
    groups: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for ref in c.outgoing.get(article["id"], []):
        if ref["status"] not in LINKED:
            continue
        if not c.article_of(ref["target_id"]) and ref["status"] != "target_missing":
            continue
        if line_of(ref["start"]) != line_of(ref["end"] - 1):
            continue
        groups[(ref["start"], ref["end"])].append(ref)
    candidates = []
    for (start, end), refs in groups.items():
        arts = [r["target_article"] for r in refs]
        if len(refs) > 1 and all(arts) and len(set(arts)) == len(refs):
            words, pos, placed = text[start:end], 0, []
            for ref in sorted(refs, key=lambda r: r["id"]):
                m = article_number(ref["target_article"]).search(words, pos) or article_number(ref["target_article"]).search(words)
                if not m:
                    placed = []
                    break
                placed.append((start + m.start(), start + m.end(), [ref]))
                pos = m.end()
            if placed:
                candidates.extend(placed)
                continue
        candidates.append((start, end, refs))
    chosen: list[tuple[int, int, list[dict]]] = []
    for span in sorted(candidates, key=lambda x: (x[0], -(x[1] - x[0]))):
        if chosen and span[0] < chosen[-1][1]:
            continue
        chosen.append(span)
    return chosen


def link_open(c: Corpus, refs: list[dict], base: str) -> tuple[str, str]:
    """The opening and closing tags for one link, with its preview."""
    bad = any(r["status"] != "resolved" for r in refs)
    tone = " bad" if bad else ""
    lines = []
    for ref in refs[:6]:
        target = ref["target_id"]
        if ref["status"] == "target_missing":
            where_ = c.label(c.article_of(target)) if target and c.article_of(target) else "no código"
            lines.append(f"Não existe: {ref['quote']} — não encontrado em {where_}")
        else:
            lines.append(f"{c.label(target)} — {REF_PT[ref['status']]}")
    if len(refs) > 6:
        lines.append(f"e mais {len(refs) - 6}")
    if len(refs) == 1 and refs[0]["status"] != "target_missing":
        body = re.sub(r"\s+", " ", c.unit_text(refs[0]["target_id"])).strip()
        lines.append(body[:320] + ("…" if len(body) > 320 else ""))
    preview = e("\n".join(lines))
    linked = [r for r in refs if r["status"] != "target_missing" and c.article_of(r["target_id"])]
    if not linked:
        return f'<span class="ref{tone}" tabindex="0" data-p="{preview}">', "</span>"
    articles = {c.article_of(r["target_id"]) for r in linked}
    if len(linked) == 1:
        href = c.url(linked[0]["target_id"], base)
    elif len(articles) == 1:
        href = c.url(articles.pop(), base)  # several units of one article: the article
    else:
        href = c.url(linked[0]["target_id"], base)
    return f'<a class="ref{tone}" href="{href}" data-p="{preview}">', "</a>"


def render_text(c: Corpus, article: dict, base: str) -> str:
    """The article's text as paragraphs, with an anchor for every unit and a link for every
    citation the resolver settled. The source text is never altered, only cut and wrapped:
    its markup becomes line breaks or, for a table, a cleaned table."""
    text = article["text"] or ""
    aid = article["id"]
    starts: dict[int, list[dict]] = defaultdict(list)
    for unit in c.units.get(aid, []):
        if unit["text_start"] is not None:
            starts[unit["text_start"]].append(unit)

    parts = segments(text)
    walls = [a for kind, a, _ in parts if kind in ("break", "table")]
    line_of = lambda i: bisect.bisect_right(walls, i)  # noqa: E731
    opens: dict[int, tuple[int, str, str]] = {}
    for start, end, refs in link_spans(c, article, line_of):
        tag, close = link_open(c, refs, base)
        opens[start] = (end, tag, close)

    # Lines: runs of text between breaks; a table stands alone.
    blocks: list[tuple[str, list[tuple[int, int]] | str]] = []
    runs: list[tuple[int, int]] = []
    for kind, a, b in parts:
        if kind == "text":
            runs.append((a, b))
        elif kind in ("break", "table"):
            if runs:
                blocks.append(("line", runs))
            runs = []
            if kind == "table":
                blocks.append(("table", clean_table(text[a:b])))
    if runs:
        blocks.append(("line", runs))

    out, indent = [], ""
    for kind, block in blocks:
        if kind == "table":
            out.append(block)
            continue
        first = next((i for a, b in block for i in range(a, b) if not text[i].isspace()), None)
        if first is None:
            continue
        line = "".join(text[a:b] for a, b in block)
        lead = block[0][0]
        here = [u for i in range(lead, first + 1) for u in starts.get(i, [])]
        kinds = {u["kind"] for u in here}
        cls = "n" if "numero" in kinds else "al" if "alinea" in kinds else "sub" if kinds & {"subalinea", "item"} else ""
        if not cls:
            cls = "al" if re.match(r"\s*[a-z]{1,2}\)\s", line) else "n" if re.match(r"\s*\d+\s*-\s", line) else ""
        if cls:
            indent = cls if cls in ("al", "sub") else ""
        else:
            cls = indent  # a formula or a list printed under an alínea belongs to it
        if re.fullmatch(r"\s*(\d+\s*-\s*|[a-z]{1,2}\)\s*)?\(Revogad[oa]\.?\)\s*", line):
            cls += " gone"
        ids = [unit_anchor(u["id"], aid) for u in sorted(here, key=lambda u: u["level"])]
        attr = f' id="{ids[-1]}"' if ids else ""
        chunk = [f'<span id="{i}"></span>' for i in ids[:-1]]
        open_end, close_tag = None, ""
        for a, b in block:
            for i in range(a, b):
                if open_end is not None and i >= open_end:
                    chunk.append(close_tag)
                    open_end = None
                if i > first and starts.get(i):
                    chunk.extend(f'<span id="{unit_anchor(u["id"], aid)}"></span>' for u in starts[i])
                if open_end is None and i in opens:
                    open_end, tag, close_tag = opens[i]
                    chunk.append(tag)
                chunk.append(e(text[i]))
        if open_end is not None:
            chunk.append(close_tag)
        out.append(f'<p class="{cls.strip()}"{attr}>{"".join(chunk).strip()}</p>')
    return "\n".join(out)


def breadcrumb(c: Corpus, article: dict) -> list[dict]:
    chain, parent = [], article["parent_id"]
    while parent:
        p = c.provisions.get(parent)
        if not p:
            break
        if p["kind"] in CONTAINERS:
            chain.append(p)
        parent = p["parent_id"]
    return list(reversed(chain))


def defect_note(c: Corpus, defect: dict, base: str) -> str:
    rule = RULE_PT.get(defect["rule"], "Remete para «{q}».").format(q=e(defect["quote"]))
    verdict = ai_verdict(defect)
    lawyers = lawyer_readings(defect)
    ai = f"IA: {VERDICT_PT.get(verdict, verdict)}" if verdict else "IA: por ler"
    who = f"Juristas: {len(lawyers)}" if lawyers else "Juristas: ainda ninguém"
    published = web((defect.get("as_published") or {}).get("url") or defect["source"]["url"])
    dre = f' <a href="{e(published)}">Ato no DRE</a>' if published else ""
    return f"""<aside class="note" id="{e(defect['id'])}">
  <p><b>{e(where(defect['source']['path']))}</b> — {rule}</p>
  <p class="meta">{e(defect['id'])} · {e(ai)} · {e(who)}</p>
  <p class="acts"><a class="btn" href="{base}rever.html#{e(defect['id'])}">Rever</a>{dre}</p>
</aside>"""


def article_page(c: Corpus, article: dict, prev: dict | None, nxt: dict | None) -> str:
    base = "../"
    inst = c.instruments[article["instrument_id"]]
    slug = inst["slug"]
    epigrafe = clean_epigrafe(article["epigrafe"])
    crumbs = breadcrumb(c, article)
    trail = " · ".join(e(p["label"]) for p in crumbs)

    props = [("Estado", status_chip(article["status"]))]
    if article["repealed_on"]:
        props.append(("Revogação", f"com efeitos a {e(day(article['repealed_on']))}"))
    if article["status"] == "suspended" and article["suspended_date"]:
        props.append(("Suspensão", f"desde {e(day(article['suspended_date']))}"))
    history = c.amendments.get(article["id"], [])
    if article["version_date"]:
        # The act that gave the wording is the one published that day; otherwise only the date.
        maker = next((a for a in history if published(a["amending_title"]) == article["version_date"]), None)
        by = f" · {e(act_name(maker['amending_title']))}" if maker else ""
        props.append(("Redação", f"{e(day(article['version_date']))}{by}"))
    rows = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in props)
    # DRE's consolidated text sometimes already carries a wording that takes effect after the
    # data's date (CPC 549.º, Decreto-Lei n.º 222/2026, from 10 Jun 2027). Say so above the text:
    # until then the earlier wording applies, and these data do not have it.
    if article["version_date"] and maker and (maker["effective_date"] or "") > c.as_of:
        # In force, but not in the wording shown: say both in the status line.
        rows = rows.replace(status_chip(article["status"]), chip("em vigor, na redação anterior", "ok"), 1)
        rows += f'<dt>Efeitos</dt><dd>{chip("esta redação a partir de " + day(maker["effective_date"]), "bad")}</dd>'
        notes_future = (f'<aside class="note future"><p><b>Esta redação ainda não está em vigor.</b> O DRE já a publica como texto '
                        f'consolidado, mas a alteração do {e(act_name(maker["amending_title"]))} só produz efeitos a '
                        f'{e(day(maker["effective_date"]))}. Até lá vigora a redação anterior, que estes dados não incluem.</p></aside>')
    else:
        notes_future = ""
    if article["status"] == "revoked":
        # The text kept for a revoked article is its last wording before the repeal: say so,
        # and by which act when DRE's notes name one.
        repeal = next((a for a in history if (a["action"] or "").lower().startswith("revog")), None)
        by_act = f" pelo {e(act_name(repeal['amending_title']))}" if repeal and act_name(repeal["amending_title"]) else ""
        when = (repeal and repeal["effective_date"]) or article["repealed_on"]
        when_txt = f", com efeitos a {e(day(when))}" if when else ""
        notes_future += (f'<aside class="note future"><p><b>Artigo revogado{by_act}{when_txt}.</b> O texto abaixo é o da última '
                         f'redação antes da revogação, mostrado só para referência.</p></aside>')
        rows = re.sub(r"<dt>Redação</dt><dd>.*?</dd>", "", rows)

    notes = "".join(defect_note(c, d, base) for d in c.defects.get(article["id"], []))

    # What this article cites, outside itself.
    targets: dict[str, dict] = {}
    for ref in c.outgoing.get(article["id"], []):
        target = ref["target_id"]
        if ref["status"] in LINKED and c.article_of(target) and c.article_of(target) != article["id"]:
            targets.setdefault(target, ref)
    cites = "".join(
        f'<li><a href="{c.url(t, base)}">{e(c.label(t))}</a>'
        f'{"" if r["status"] == "resolved" else " " + chip(REF_PT[r["status"]], "bad")}</li>'
        for t, r in targets.items()
    )

    # What cites it, one entry per citing unit; a citation of a unit this article lacks says so.
    cited = []
    for ref in c.citations_of(article["id"]):
        source = c.provisions[ref["source_article_id"]]
        flag = " " + chip("cita uma divisão que não existe", "bad") if ref["status"] == "target_missing" else ""
        cited.append(
            f'<li><a href="{c.url(ref["source_id"], base)}">{e(c.label(ref["source_id"]))}</a>{flag}'
            f'<span class="ctx">{snippet(source["text"] or "", ref["start"], ref["end"])}</span></li>'
        )
    shown, rest = cited[:12], cited[12:]
    cited_html = "".join(shown)
    if rest:
        cited_html += f'<li class="more"><details><summary>mais {len(rest)}</summary><ol class="plain">{"".join(rest)}</ol></details></li>'

    # The history as a timeline (features/lawyer.py: acts, dates of publication and of effect,
    # the wording shown); without that feature, a plain list of the acts.
    lawyer = sys.modules.get("features.lawyer")
    if lawyer:
        changes = lawyer.timeline(c, article, history)
    else:
        changes = "".join(f"<li>{e(a['action'].capitalize())} · {e(act_name(a['amending_title']))}</li>" for a in history)

    sections = []
    if cited:
        sections.append(f'<section><h2>Citado por <span class="n">{len(cited)}</span></h2><ol class="plain refs">{cited_html}</ol></section>')
    if targets:
        sections.append(f'<section><h2>Remete para <span class="n">{len(targets)}</span></h2><ul class="plain">{cites}</ul></section>')
    if changes:
        sections.append(f'<section class="tl"><h2>Linha do tempo <span class="n">{len(history)}</span></h2><ol class="plain tl-list">{changes}</ol></section>')

    pager = '<nav class="pager">'
    pager += f'<a href="{quote(article_key(inst, prev["id"]))}.html">← {e(fix_label(prev["label"]))}</a>' if prev else "<span></span>"
    pager += f'<a href="{quote(article_key(inst, nxt["id"]))}.html">{e(fix_label(nxt["label"]))} →</a>' if nxt else "<span></span>"
    pager += "</nav>"

    label = fix_label(article["label"])
    note = c.body_note(article["id"])
    title = f"{label}{f' ({note})' if note else ''} — {code_name(inst)}"
    where_ = e(code_name(inst)) + (f" · {e(note[:1].upper() + note[1:])}" if note else "")
    body = f"""<article class="read">
  <p class="trail"><a href="index.html">{where_}</a>{(" · " + trail) if trail else ""}</p>
  <h1>{e(label)}</h1>
  {f'<p class="epi">{e(epigrafe)}</p>' if epigrafe else ""}
  <dl class="props">{rows}</dl>
  {features.render(features.ARTICLE["head"], c, article, base)}
  {notes_future}
  {notes}
  <div class="law{' gone' if article['status'] == 'revoked' else ''}">
{render_text(c, article, base)}
  </div>
  {features.render(features.ARTICLE["after_text"], c, article, base)}
  {"".join(sections)}
  {features.render(features.ARTICLE["sections"], c, article, base)}
  {features.render(features.ARTICLE["end"], c, article, base)}
  {pager}
</article>"""
    desc = f'<meta name="description" content="{e(title)}{": " + e(epigrafe) if epigrafe else ""}">\n'
    return frame(title, body, base, meta=desc, kind="article")


# ---- table of contents per code ------------------------------------------------------------

def toc_page(c: Corpus, inst: dict) -> str:
    base = "../"
    principal = inst["principal_body"]

    def has_articles(pid: str) -> bool:
        p = c.provisions[pid]
        if p["kind"] == "artigo":
            return p["body"] == principal
        return any(has_articles(k) for k in c.children.get(pid, []))

    def item(pid: str, depth: int) -> str:
        p = c.provisions[pid]
        if p["kind"] == "artigo":
            if p["body"] != principal:
                return ""
            gone = " gone" if p["status"] != "in_force" else ""
            epi = clean_epigrafe(p["epigrafe"])
            # DRE nests a few added articles under the one they follow (CPC art. 72.º-A).
            nested = "".join(item(k, depth) for k in c.children.get(pid, []) if c.provisions[k]["kind"] == "artigo")
            return f'<li class="art{gone}"><a href="{quote(article_key(inst, pid))}.html">{e(fix_label(p["label"]))}</a> <span>{e(epi)}</span></li>{nested}'
        inner = "".join(item(k, depth + (p["kind"] in CONTAINERS)) for k in c.children.get(pid, []) if has_articles(k))
        if p["kind"] in TRANSPARENT or p["kind"] not in CONTAINERS:
            return inner
        epi = clean_epigrafe(p["epigrafe"])
        heading = f'{e(p["label"])}{" · " + e(epi) if epi else ""}'
        return f'<li class="box"><details{" open" if depth > 0 else ""}><summary>{heading}</summary><ol class="toc">{inner}</ol></details></li>'

    roots = [pid for pid in c.children.get(None, []) if c.provisions[pid]["instrument_id"] == inst["id"]]
    tree = "".join(item(r, 0) for r in roots)
    others = [a for a in c.articles[inst["id"]] if a["body"] != principal]
    approving = ""
    if others:
        lis = "".join(f'<li class="art"><a href="{quote(article_key(inst, a["id"]))}.html">{e(fix_label(a["label"]))} ({e(c.body_note(a["id"]))})</a> <span>{e(clean_epigrafe(a["epigrafe"]))}</span></li>' for a in others)
        approving = f'<details class="aside"><summary>Diploma de aprovação e anexos</summary><ol class="toc">{lis}</ol></details>'
    articles = [a for a in c.articles[inst["id"]] if a["body"] == principal]
    in_force = sum(1 for a in articles if a["status"] == "in_force")
    body = f"""<div class="read">
  <h1>{e(code_name(inst))}</h1>
  <p class="epi">{count(len(articles))} artigos, {count(in_force)} em vigor · texto consolidado de {e(day(inst['last_consolidated']))} {f' · <a href="{e(web(inst["source_url"]))}">no DRE</a>' if web(inst["source_url"]) else ""}</p>
  {features.render(features.TOC, c, inst)}
  <ol class="toc root">{tree}</ol>
  {approving}
</div>"""
    return frame(code_name(inst), body, base, kind="toc")


# ---- home ----------------------------------------------------------------------------------

def home_page(c: Corpus) -> str:
    # The tool list is grouped; a tool chooses its group with features.tool(group=…), and one
    # that does not is placed by its order.
    groups = ["Ler", "Verificar", "Acompanhar", "Contribuir"]
    defects = c.all_defects()
    unread: dict[str, int] = defaultdict(int)
    for d in defects:
        if not lawyer_readings(d):
            unread[c.inst(c.article_of(d["source"]["provision"]))["slug"]] += 1
    refs_of: dict[str, int] = defaultdict(int)
    for r in c.refs:
        refs_of[c.provisions[r["source_article_id"]]["instrument_id"]] += 1
    rows = []
    for slug in c.slugs:
        inst = c.by_slug[slug]
        arts = [a for a in c.articles[inst["id"]] if a["body"] == inst["principal_body"]]
        todo = unread.get(slug, 0)
        flag = f'<a class="bad-n" href="rever.html?codigo={slug}">{count(todo)}</a>' if todo else '<span class="none">—</span>'
        rows.append(
            f'<tr><th scope="row"><a href="{slug}/index.html">{e(code_name(inst))}</a></th>'
            f'<td class="num">{count(len(arts))}</td><td class="num">{count(refs_of.get(inst["id"], 0))}</td><td class="num">{flag}</td></tr>'
        )
    articles = sum(len(v) for v in c.articles.values())

    # Built-in pages first in their group, then what the features registered.
    tools: list[tuple[str, str, str, int]] = [
        ("verificar.html", "Verificar documento", "As citações de um contrato ou parecer ainda estão certas?", 0),
        ("rever.html", "Rever remissões", f"{len(defects)} remissões para normas inexistentes ou revogadas · {sum(1 for d in defects if lawyer_readings(d))} lidas por juristas", 0),
    ]
    if SITE["ask"]:
        tools.append(("perguntar.html", "Perguntar", "Em português, com citações verificadas", 0))
    tools += [(href, title, line, order) for order, (href, title, line) in features.TOOLS]

    def group(href: str, order: int) -> str:
        chosen = {"verificar.html": "Verificar", "rever.html": "Contribuir", "perguntar.html": "Ler"}.get(href) or getattr(features, "GROUPS", {}).get(href)
        if chosen in groups:
            return chosen
        return groups[0 if order < 40 else 1 if order < 60 else 2 if order < 80 else 3]

    grouped: dict[str, list[str]] = defaultdict(list)
    for href, title, line, order in tools:
        grouped[group(href, order)].append(f'<li><a href="{href}"><b>{title}</b><span>{line}</span></a></li>')
    blocks = "".join(
        f'<section class="tgroup" aria-labelledby="g-{i}"><h2 id="g-{i}">{name}</h2><ul>{"".join(grouped[name])}</ul></section>'
        for i, name in enumerate(groups) if grouped.get(name)
    )
    body = f"""<div class="home">
  <h1>A lei portuguesa, ligada.</h1>
  <p class="lead">Cada artigo, número e alínea tem endereço próprio. Cada remissão é uma ligação que pode seguir.</p>
  <form class="find big" role="search" action="index.html">
    <label class="sr" for="q">Procurar um artigo</label>
    <input id="q" name="q" type="search" autocomplete="off" placeholder="art. 1937 CC, ou uma palavra: arrendamento" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="q-hits">
    <ol class="hits" id="q-hits" role="listbox" hidden></ol>
  </form>
  <p class="stats">{count(articles)} artigos · {count(len(c.refs))} remissões · texto do DRE em vigor a {e(day(c.as_of))}</p>
  <div class="tgroups">{blocks}</div>
  <h2 class="codes-h">Códigos</h2>
  <div class="tbl codes-t"><table>
    <thead><tr><th scope="col"><span class="sr">Código</span></th><th scope="col" class="num">Artigos</th><th scope="col" class="num">Remissões</th><th scope="col" class="num"><abbr title="Remissões para normas que não existem ou estão revogadas, ainda sem leitura de um jurista">Partidas<span class="m-hide"> por rever</span></abbr></th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table></div>
  {features.render(features.HOME, c)}
</div>"""
    return frame("portugalean — a lei portuguesa, ligada", body, "", scripts=("app.js",), search=False, kind="home")


# ---- document check, review, questions -----------------------------------------------------

def check_page(c: Corpus) -> str:
    options = '<option value="">nenhum: assinalar</option>' + "".join(f'<option value="{s}">{e(code_name(c.by_slug[s]))}</option>' for s in c.slugs)
    body = f"""<div class="read wide">
  <h1>Verificar documento</h1>
  <p class="epi">Cole o texto ou escolha um ficheiro .docx ou .txt. Cada citação de um dos códigos é procurada e comparada com o texto em vigor; as de outros diplomas são listadas, sem verificação. O documento não sai do seu computador: tudo corre no navegador.</p>
  <div class="drop" id="drop">
    <label for="file" class="btn">Escolher ficheiro</label>
    <input id="file" type="file" accept=".docx,.txt" class="sr">
    <span id="fname">ou arraste-o para aqui</span>
  </div>
  <p id="ferr" class="ferr" role="alert" hidden></p>
  <label class="sr" for="paste">Texto do documento</label>
  <textarea id="paste" rows="7" placeholder="…ou cole aqui o texto. Ex.: nos termos do n.º 4 do artigo 1074.º do Código Civil"></textarea>
  <div class="row checkrow">
    <label>Data do documento <input id="docdate" type="date"></label>
    <label>Quando o código não é nomeado <select id="defcode">{options}</select></label>
    <button id="run" class="btn dark" type="button">Verificar</button>
  </div>
  <p class="print-only" id="print-head"></p>
  <div id="summary" class="chips"></div>
  <div class="export" id="export" role="group" aria-label="Exportar o relatório" hidden>
    <button id="copy" class="btn" type="button">Copiar relatório</button>
    <button id="csv" class="btn" type="button">Descarregar CSV</button>
    <button id="print" class="btn" type="button">Imprimir</button>
    <span id="export-msg" class="meta" role="status"></span>
  </div>
  <div id="result"></div>
</div>"""
    # The report says which data it was checked against; the date is the snapshot's.
    meta = f'<meta name="data-as-of" content="{e(c.as_of)}">\n'
    return frame("Verificar documento", body, "", here="verificar.html", scripts=("app.js", "check.js"), meta=meta, kind="check")


def review_page(c: Corpus) -> str:
    """The candidates as a queue: those no lawyer has read first, in the program's order. In
    the browser review.js shows one at a time, with Saltar and the next three; without it
    every card is on the page."""
    verdicts = issue_options("verdict")
    defects = sorted(c.all_defects(), key=lambda d: (bool(lawyer_readings(d)), d["rank"] or 0))
    kinds = {"lawyer": "Jurista", "person": "Outra pessoa", "ai_agent": "Agente de IA"}
    cards = []
    for d in defects:
        article = c.article_of(d["source"]["provision"])
        slug = c.inst(article)["slug"]
        context = e(d.get("context") or d["quote"])
        context = context.replace("⟦", "<mark>").replace("⟧", "</mark>")
        rule = RULE_PT.get(d["rule"], "Remete para «{q}».").format(q=e(d["quote"]))
        lawyers = lawyer_readings(d)
        published = web((d.get("as_published") or {}).get("url") or d["source"]["url"])

        # Who has read it: the project's review, then each contributed reading, each labelled
        # with the kind of reader it declared. Lawyers and AI agents are never counted together.
        readers = []
        review = d.get("review")
        if review:
            ai = review["reviewer"].startswith("AI agent")
            who = "Agente de IA do projeto" if ai else review["reviewer"]
            acts = len(review.get("checked_against") or [])
            note = f'<details class="ai"><summary>Nota{" (em inglês)" if ai else ""}</summary><p>{e(review.get("note"))}</p></details>' if review.get("note") else ""
            readers.append(f'<li><b>{e(who)}</b> · {e(VERDICT_PT.get(review["verdict"], review["verdict"]))}{f" · {e(day(review.get('date')))}" if review.get("date") else ""}{f" · leu {acts} {'ato' if acts == 1 else 'atos'} publicados" if acts else ""}{note}</li>')
        for r in sorted(d["readings"], key=lambda r: (r["reviewer"]["kind"] != "lawyer", r["date"])):
            rv = r["reviewer"]
            name = rv.get("name") or rv["github"]
            model = f" ({e(rv['model'])})" if rv["kind"] == "ai_agent" and rv.get("model") else ""
            note = f'<details class="ai"><summary>Nota</summary><p>{e(r["note"])}</p></details>' if r.get("note") else ""
            readers.append(f'<li><b>{e(kinds.get(rv["kind"], rv["kind"]))}</b>{model} · {e(name)} · {e(VERDICT_PT.get(r["verdict"], r["verdict"]))} · {e(day(r["date"]))}{note}</li>')
        if not lawyers:
            readers.append('<li class="none">Nenhum jurista, ainda.</li>')
        cards.append(f"""<section class="card" id="{e(d['id'])}" data-id="{e(d['id'])}" data-code="{e(slug)}" data-read="{len(lawyers)}" aria-labelledby="h-{e(d['id'])}">
  <h2 id="h-{e(d['id'])}" tabindex="-1"><a href="{c.url(d['source']['provision'], '')}">{e(where(d['source']['path']))}</a> <span class="code">{e(slug.upper())}</span></h2>
  <blockquote class="law">{context}</blockquote>
  <p>{rule}</p>
  <p class="meta">{e(d['id'])}{f' · <a href="{e(published)}">ato no DRE</a>' if published else ""}</p>
  <h3 class="who-h">Quem já leu</h3>
  <ul class="who">{"".join(readers)}</ul>
  <fieldset>
    <legend>O programa tem razão?</legend>
    <label><input type="radio" name="v-{e(d['id'])}" value="0"> Sim, está partida</label>
    <label><input type="radio" name="v-{e(d['id'])}" value="1"> Incerto: pode ainda aplicar-se</label>
    <label><input type="radio" name="v-{e(d['id'])}" value="2"> Não, não é defeito</label>
  </fieldset>
  <label class="sr" for="w-{e(d['id'])}">Porquê</label>
  <textarea id="w-{e(d['id'])}" rows="2" placeholder="Porquê? Uma frase e o artigo em que se baseia."></textarea>
  <p class="sendrow"><a class="btn send" href="{e(ISSUE_URL + '&' + urlencode({'title': d['id'] + ': ', 'finding': d['id']}))}" target="_blank" rel="noopener">Enviar leitura</a> <span class="sent-note" hidden>Abriu o formulário no GitHub. Obrigado.</span></p>
</section>""")
    read = sum(1 for d in defects if lawyer_readings(d))
    tally = {v: sum(1 for d in defects if ai_verdict(d) == v) for v in ("confirmed", "uncertain", "rejected")}
    ai = f"{tally['confirmed']} confirmadas e {tally['uncertain']} incertas" + (f", {tally['rejected']} rejeitadas" if tally["rejected"] else "")
    names = {s: code_name(c.by_slug[s]) for s in c.slugs}
    body = f"""<div class="read review">
  <h1>Rever remissões</h1>
  <p class="epi">Um programa encontrou {len(defects)} remissões para normas que não existem ou estão revogadas nos {len(c.slugs)} códigos. Uma IA leu-as nos atos publicados: {ai}. Falta o olhar de um jurista.</p>
  <div class="progress"><progress max="{len(defects)}" value="{read}" aria-labelledby="prog-l"></progress> <span id="prog-l">{read} de {len(defects)} lidas por juristas</span> <span id="mine" class="meta"></span></div>
  <p class="meta">Enviar abre o formulário do projeto no GitHub, já preenchido. É preciso uma conta GitHub; o seu nome só é publicado se o autorizar lá. Nada é enviado por este site.</p>
  <div class="queue" id="queue" hidden>
    <span id="qpos" aria-live="polite"></span>
    <span id="qcode"></span>
    <button id="skip" class="btn" type="button">Saltar</button>
    <button id="all" class="btn" type="button" aria-pressed="false">Ver todas</button>
  </div>
  <div id="cards">
  {"".join(cards)}
  </div>
  <nav class="next" id="next" aria-labelledby="next-h" hidden><h2 id="next-h">A seguir na fila</h2><ol></ol></nav>
</div>"""
    meta = (
        f'<meta name="issue-url" content="{e(ISSUE_URL)}">\n<meta name="issue-verdicts" content="{e(json.dumps(verdicts, ensure_ascii=False))}">\n'
        f'<meta name="code-names" content="{e(json.dumps(names, ensure_ascii=False))}">\n'
    )
    return frame("Rever remissões", body, "", here="rever.html", scripts=("app.js", "review.js"), meta=meta, kind="review")


def ask_page(c: Corpus, service: str | None, ask: bool) -> str:
    """Two ways to ask: through one's own assistant (MCP, hosted or local), which costs the
    project nothing, and, when the service has a model configured, a box on the page."""
    local = json.dumps({"mcpServers": {"portugalean": {"command": "python3", "args": ["/caminho/para/portugalean/portal/mcp_server.py"]}}}, indent=2)
    remote = ""
    if service:
        remote = f"""<p>No Claude, ou noutro assistente compatível com MCP, adicione um conector personalizado com este endereço:</p>
  <pre><code>{e(service.rstrip('/'))}/mcp</code></pre>
"""
    setup = f"""<section class="plainbox">
  <h2>No seu assistente</h2>
  <p>Ligue o seu próprio assistente aos códigos. Ele procura, lê e cita os artigos verificados; o custo é o do seu assistente, não o deste site.</p>
  {remote}
  <details class="ai"><summary>Sem internet: servidor local</summary>
  <pre><code>{e(local)}</code></pre>
  <p class="meta">Requer Python 3.12 e a base de dados construída com <code>make import references</code>. Ver <a href="{REPO}/tree/main/portal">portal/README.md</a>.</p></details>
</section>"""
    if service and ask:
        box = f"""<form id="ask" class="ask" data-endpoint="{e(service.rstrip('/'))}/ask">
  <label class="sr" for="question">Pergunta</label>
  <textarea id="question" rows="3" maxlength="600" placeholder="Ex.: o que remete para o artigo 2192.º do Código Civil?"></textarea>
  <details class="ai"><summary>Esconder também outros nomes</summary>
    <label class="sr" for="terms">Nomes a esconder, separados por vírgulas</label>
    <input id="terms" type="text" placeholder="Nomes a esconder, separados por vírgulas">
  </details>
  <div class="row"><span class="meta">Nomes, NIF, moradas e contactos são escondidos no seu navegador, e vê o que sai antes de enviar.</span><button class="btn dark" type="submit" data-stage="review">Rever antes de enviar</button></div>
  <div id="review" aria-live="polite"></div>
</form>
<div id="answer" aria-live="polite"></div>"""
        lead = "Pergunte em português. Cada artigo citado na resposta é confirmado no texto antes de ser mostrado."
        scripts = ("app.js", "privacy.js", "ask.js")
    else:
        box, lead, scripts = "", "Faça perguntas sobre os códigos no seu próprio assistente.", ("app.js",)
    body = f"""<div class="read">
  <h1>Perguntar</h1>
  <p class="epi">{lead}</p>
  {box}
  {setup}
</div>"""
    return frame("Perguntar", body, "", here="perguntar.html", scripts=scripts, kind="ask")


# ---- data for the browser and for the question service -------------------------------------

def write_data(c: Corpus, out: Path) -> None:
    data = out / "data"
    (data / "units").mkdir(parents=True, exist_ok=True)
    (data / "a").mkdir(parents=True, exist_ok=True)

    codes = {
        s: {"name": code_name(c.by_slug[s]), "aliases": ALIASES.get(s, [s]), "id": c.by_slug[s]["id"]}
        for s in c.slugs
    }
    (data / "codes.json").write_text(json.dumps(codes, ensure_ascii=False), encoding="utf-8")

    search = []
    for slug in c.slugs:
        inst = c.by_slug[slug]
        units_out = {}
        (data / "a" / slug).mkdir(exist_ok=True)
        for a in c.articles[inst["id"]]:
            key = article_key(inst, a["id"])
            principal = a["body"] == inst["principal_body"]
            note = c.body_note(a["id"])
            label = fix_label(a["label"]) + (f" ({note})" if note else "")
            search.append([slug, key, label, clean_epigrafe(a["epigrafe"]), a["status"], 1 if principal else 0])
            history = c.amendments.get(a["id"], [])
            maker = next((h for h in history if published(h["amending_title"]) == a["version_date"]), None)
            units = {unit_anchor(u["id"], a["id"]): u["status"] for u in c.units.get(a["id"], [])}
            if principal:
                units_out[key] = [a["status"], a["version_date"], clean_epigrafe(a["epigrafe"]), act_name(maker["amending_title"]) if maker else "", units]
                # A sixth field only for a wording DRE already shows but whose act takes effect
                # after the data's date (CPC 549.º, from 10 Jun 2027): the document check must
                # call that a scheduled change, not a change.
                if maker and re.match(r"\d{4}-\d{2}-\d{2}$", maker["effective_date"] or "") and maker["effective_date"] > c.as_of:
                    units_out[key].append(maker["effective_date"])
            outgoing = []
            for ref in c.outgoing.get(a["id"], []):
                if ref["status"] in LINKED and c.article_of(ref["target_id"]):
                    outgoing.append({"quote": plain(ref["quote"]), "target": c.label(ref["target_id"]), "url": c.url(ref["target_id"], ""), "status": ref["status"]})
            cited = c.citations_of(a["id"])
            incoming = [{"source": c.label(r["source_id"]), "url": c.url(r["source_id"], ""), "status": r["status"]} for r in cited][:60]
            record = {
                "id": a["id"], "code": slug, "key": key, "label": label,
                "epigrafe": clean_epigrafe(a["epigrafe"]), "status": a["status"],
                "version_date": a["version_date"], "text": plain(a["text"] or ""), "units": units,
                "cites": outgoing, "cited_by": incoming, "cited_by_count": len(cited),
                "url": c.url(a["id"], ""),
            }
            (data / "a" / slug / f"{key}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        (data / "units" / f"{slug}.json").write_text(json.dumps(units_out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (data / "search.json").write_text(json.dumps(search, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# ---- main ----------------------------------------------------------------------------------

def build(db: Path, as_of: str, out: Path, service: str | None = None, ask: bool = False, index: bool = False) -> Corpus:
    features.load()
    c = Corpus(db, as_of)
    SITE.update(ask=bool(service and ask), as_of=as_of, index=index)
    if out.exists():
        # Only a folder this script made (or an empty one) is replaced: PORTAL_OUT=_site
        # would otherwise take the main site with it.
        if not (out / MARKER).exists() and any(out.iterdir()):
            raise SystemExit(f"{out} exists and was not made by portal/build.py; choose another --out (e.g. {out}/lei)")
        shutil.rmtree(out)
    (out / "assets").mkdir(parents=True)
    (out / MARKER).write_text("made by portal/build.py; replaced on every build\n")
    for asset in (HERE / "assets").iterdir():
        if asset.is_file():
            shutil.copy(asset, out / "assets" / asset.name)
    # Each feature's stylesheet joins the one the pages load.
    with (out / "assets" / "style.css").open("a", encoding="utf-8") as css:
        for sheet in sorted((HERE / "assets" / "css").glob("*.css")):
            css.write(f"\n/* ---- {sheet.name} */\n" + sheet.read_text(encoding="utf-8"))
    for slug in c.slugs:
        inst = c.by_slug[slug]
        folder = out / slug
        folder.mkdir()
        (folder / "index.html").write_text(toc_page(c, inst), encoding="utf-8")
        arts = c.articles[inst["id"]]
        for i, a in enumerate(arts):
            prev = arts[i - 1] if i > 0 and arts[i - 1]["body"] == a["body"] else None
            nxt = arts[i + 1] if i + 1 < len(arts) and arts[i + 1]["body"] == a["body"] else None
            (folder / f"{article_key(inst, a['id'])}.html").write_text(article_page(c, a, prev, nxt), encoding="utf-8")
    (out / "index.html").write_text(home_page(c), encoding="utf-8")
    (out / "verificar.html").write_text(check_page(c), encoding="utf-8")
    (out / "rever.html").write_text(review_page(c), encoding="utf-8")
    (out / "perguntar.html").write_text(ask_page(c, service, ask), encoding="utf-8")
    write_data(c, out)
    for _, write in features.PAGES:
        write(c, out)
    return c


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "ptlaw.sqlite")
    parser.add_argument("--as-of", default="2026-12-10")
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "site" / "lei")
    parser.add_argument("--service-url", default=None, help="base URL of portal/worker: the page then offers its MCP endpoint")
    parser.add_argument("--ask", action="store_true", help="also show the question box (the service must have a model configured)")
    parser.add_argument("--index", action="store_true", help="let search engines index the pages (off by default: the text ages until the snapshot is refreshed daily)")
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"{args.db} not found: run `make import references` first")
    c = build(args.db, args.as_of, args.out, args.service_url, args.ask, args.index)
    pages = sum(len(v) for v in c.articles.values())
    print(f"portal: {pages} article pages, {len(c.slugs)} codes -> {args.out}")


if __name__ == "__main__":
    main()
