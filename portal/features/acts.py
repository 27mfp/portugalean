"""Acts outside the nine codes, and the chain a citation leads into.

- `diplomas.html`: every act of DRE's catalog of consolidated acts, searchable in the browser
  from one compressed file that only that page loads.
- `diplomas/<tipo>-<key>.html`: a page per act the codes cite or a subject (Matérias) names,
  with every citing article, what it changed in the codes, and the subjects that list it.
- `revogados.html`: the acts the whole-corpus report finds repealed and still cited, and the
  repeals already published that take effect later.
- On each article page: the other acts it cites and the state the data gives them, and, for
  a cited provision of the codes that is repealed, the act that repealed it and that act's state.

The text of acts outside the nine codes is not in the database yet; only DRE's catalog
(titles, numbers, summaries, addresses) and the whole-corpus report (articles in force per
act, acts repealed and still cited). The pages say so wherever it limits an answer: a lawyer
reads them to decide whether a cited act still applies.

An act is tied to a citation in three ways, all exact: the act number the pipeline matched in
the catalog, the number the text gives (`features.common.acts`), or a name that equals the
catalog's name of one act once accents, spelling before the 1990 agreement, hyphens and short
function words are set aside. A name that several acts carry is shown with all of them; a name
that matches none stays unmatched. No name is guessed.
"""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter, defaultdict
from urllib.parse import quote

import build as core
import features as F
from features.common import Acts, acts, fold, full_year

EXTERNAL = ("external_named", "not_ingested", "historical")
CONSOLIDATED = "https://diariodarepublica.pt/dr/legislacao-consolidada/"
# The pipeline's note when it found a numbered act in the catalog (ptlaw/analysis/pipeline.py).
PIPELINE_KEY = re.compile(r"DRE consolidates it as ([a-z-]+)/([\w-]+)")
# "the article belongs to 'lei geral tributária', which is not a recognised instrument": the
# words after the article, which the resolver could not tie to an act.
TAIL = re.compile(r"belongs to '([^']+)'")
# An act named by kind and number, with or without a year ("Decreto-Lei n.º 32171, de 29 de
# Julho de 1942" has none): if the catalog does not have it, DRE does not consolidate it.
NUMBERED = re.compile(r"^\s*(decreto[\s-]+lei|lei(\s+org[aâ]nica)?|decreto(\s+regulamentar|\s+legislativo\s+regional)?|portaria|resolu[cç][aã]o)\b[^0-9]{0,12}\d", re.I)
# "daquele diploma", "mesma lei", "desse Regime": the act was named earlier in the text.
ANAPHORA = re.compile(r"^\s*(d?aquel[ea]s?|d?ess[ea]s?|d?est[ea]s?|mesm[oa]s?|referid[oa]s?)\b", re.I)
STOP = {"o", "a", "os", "as", "de", "do", "da", "dos", "das", "e", "em", "no", "na", "nos", "nas", "ao", "aos", "a", "as", "pelo", "pela"}
ACRONYM = re.compile(r"^[A-Z][A-Za-z]{1,7}$")

# Flags in data/diplomas.json.gz (bits), read by assets/acts.js.
REPEALED_CITED, NONE_IN_FORCE, PENDING, IN_PORTAL, FULL_TITLE, HAS_PAGE = 1, 2, 4, 8, 16, 32

F.nav("diplomas.html", "Diplomas", order=30)
F.tool("diplomas.html", "Diplomas", "Os atos que o DRE consolida: procurar por número ou palavras, ver quais os códigos citam", 30, group="Ler")
F.tool("revogados.html", "Revogados ainda citados", "Diplomas sem nenhum artigo em vigor que outros ainda citam: onde a cadeia de remissões se parte", 31, group="Verificar")
F.script("acts.js", ("diplomas",))


# ---- names ---------------------------------------------------------------------------------

def name_key(text: str) -> str:
    """Two names are the same name when these keys are equal. Accents, case, hyphens and short
    function words go ("Código de Procedimento e de Processo Tributário" is the catalog's
    "Código de Procedimento e Processo Tributário"), and so do the silent consonants of the
    spelling before the 1990 agreement ("Transacções" / "Transações", "Infracções")."""
    s = fold(text)
    s = re.sub(r"c(?=[cçt])|p(?=[cçt])", "", s)
    words = [w for w in re.split(r"[^a-z0-9]+", s) if w and w not in STOP]
    return "".join(words)


def catalog_names(row: dict) -> tuple[list[str], str | None]:
    """The names a catalog row goes by: its designation, and the part before ' - ' when the
    rest is an acronym ("Código das Sociedades Comerciais - CSC"); and that acronym."""
    designacao = (row.get("designacao") or "").strip()
    names, acronym = [designacao], None
    parts = [p.strip() for p in designacao.split(" - ")]
    if len(parts) >= 2 and ACRONYM.match(parts[-1]) and sum(ch.isupper() for ch in parts[-1]) >= 2:
        acronym = parts[-1]
        names.append(" - ".join(parts[:-1]))
    if len(parts) >= 2:
        names.append(parts[0])
    return [n for n in names if n], acronym


def short_name(row: dict) -> str:
    """The designation without a trailing acronym, for headings."""
    names, acronym = catalog_names(row)
    return names[1] if acronym and len(names) > 1 else names[0] if names else ""


def act_url(row: dict) -> str:
    return Acts.url(row)


def page_name(row: dict) -> str:
    return f"{row['tipo']}-{row['key']}.html"


def act_title(row: dict) -> str:
    """'Decreto-Lei n.º 262/86'; a few catalog rows have no title and only a kind."""
    return (row.get("titulo") or "").strip() or row["tipo"].replace("-", " ").capitalize()


# ---- the index -----------------------------------------------------------------------------

class Index:
    """Everything this feature reads, computed once per corpus."""

    def __init__(self, c):
        self.c = c
        self.rows = c.catalog
        self.by_tk = {(r["tipo"], r["key"]): r for r in self.rows.values()}
        report = c.full_report or {}
        self.has_report = bool(report)
        # The whole-corpus run: articles and articles in force for every consolidated act.
        self.coverage: dict[tuple[str, str], dict] = {}
        self.by_instrument: dict[str, tuple[str, str]] = {}
        for entry in (report.get("coverage") or {}).get("instruments", []):
            tk = self._tk(entry.get("url"))
            if tk:
                self.coverage[tk] = entry
                self.by_instrument[entry["id"]] = tk
        self.repealed: dict[tuple[str, str], dict] = {}
        for entry in report.get("repealed_acts_still_cited") or []:
            tk = self._tk(entry.get("url")) or self.by_instrument.get(entry.get("instrument"))
            if tk:
                self.repealed[tk] = entry
        self.pending: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for entry in report.get("pending_repeals") or []:
            tk = self.by_instrument.get(entry.get("instrument"))
            if tk:
                self.pending[tk].append(entry)
        # The nine codes are in the catalog too; their rows link to the portal's own pages.
        self.portal = {(i["dre_tipo"], i["dre_key"]): i["slug"] for i in c.instruments.values()}
        self.ingested = set(c.instruments)

        # features.common.Acts keeps one row per number; the catalog has a few numbers twice
        # (Decreto Regulamentar n.º 31/83 has two rows), and picking one would be a guess.
        self.numbered: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for row in self.rows.values():
            if row.get("numero"):
                self.numbered[(row["tipo"], full_year(row["numero"]).lower())].append(row)
        # Acts the subject pages (Matérias) name get a page here too, cited by the codes or not.
        self.subjects: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for subject in subject_files():
            for group in ("acts", "related_by_title"):
                for entry in subject.get(group) or []:
                    tk = (entry.get("tipo"), entry.get("key"))
                    if tk in self.by_tk and not any(s["slug"] == subject.get("slug") for s in self.subjects[tk]):
                        self.subjects[tk].append({"slug": subject.get("slug"), "title": subject.get("title"), "role": entry.get("role"), "related": group == "related_by_title"})

        # What each act changed in the codes, from DRE's amendment notes: one lookup per title.
        self.changed: dict[tuple[str, str], list[tuple[str, dict]]] = defaultdict(list)
        found: dict[str, list[dict]] = {}
        for provision_id, notes in c.amendments.items():
            if not c.article_of(provision_id):
                continue  # a note on a chapter or on the whole code has no page to link to
            for a in notes:
                title = core.act_name(a["amending_title"])
                if title not in found:
                    found[title] = self.find_all(title)
                if len(found[title]) == 1:
                    self.changed[(found[title][0]["tipo"], found[title][0]["key"])].append((provision_id, a))

        names: dict[str, list[dict]] = defaultdict(list)
        acronyms: dict[str, list[dict]] = defaultdict(list)
        for row in self.rows.values():
            got, acronym = catalog_names(row)
            for key in {name_key(n) for n in got}:
                if key:
                    names[key].append(row)
            if acronym:
                acronyms[acronym].append(row)
        self.names = names
        self.acronyms = acronyms

        # Every citation of an act outside the codes, per citing article, and per act.
        self.by_article: dict[str, list[dict]] = defaultdict(list)
        self.citing: dict[tuple[str, str], list[dict]] = defaultdict(list)
        groups: dict[tuple[str, str], dict] = {}
        for ref in c.refs:
            if ref["status"] not in EXTERNAL or ref["target_instrument"] in self.ingested:
                continue
            found = self.resolve(ref)
            if found is None:
                continue
            ident = found["ident"]
            entry = groups.get((ref["source_article_id"], ident))
            if entry is None:
                entry = groups[(ref["source_article_id"], ident)] = dict(found, refs=[])
                self.by_article[ref["source_article_id"]].append(entry)
            seen = {(r["source_id"], r["start"]) for r in entry["refs"]}
            if (ref["source_id"], ref["start"]) not in seen:
                entry["refs"].append(ref)
                if found["kind"] == "act" and not self.predates(found, c.provisions[ref["source_article_id"]]):
                    self.citing[(found["rows"][0]["tipo"], found["rows"][0]["key"])].append(ref)

    @staticmethod
    def _tk(url: str | None) -> tuple[str, str] | None:
        if url and url.startswith(CONSOLIDATED):
            parts = url[len(CONSOLIDATED):].strip("/").split("/")
            if len(parts) == 2:
                return parts[0], parts[1]
        return None

    def resolve(self, ref: dict) -> dict | None:
        """What a reference to another act names: {ident, text, rows, how, kind}.
        kind: 'act' (one catalog row), 'several' (a name several rows carry), 'unconsolidated'
        (an act number the catalog lacks), 'anaphora' (named earlier in the text), 'unknown'."""
        text = (ref["target_instrument_text"] or "").strip()
        note = ref["note"] or ""
        how = None
        numbered = self.find_all(text)
        if len(numbered) > 1:
            return {"ident": "s:" + numbered[0]["tipo"] + "/" + numbered[0]["numero"], "text": re.split(r",\s*de\s", text)[0].strip(), "rows": numbered, "how": "number", "kind": "several"}
        m = PIPELINE_KEY.search(note)
        row = self.by_tk.get((m.group(1), m.group(2))) if m else None
        if not row and numbered:
            row = numbered[0]
        how = "number" if row else None
        # Without a target text, the words the resolver could not place ("the article belongs
        # to 'lei geral tributária'") are tried as a name, and dropped unless one act carries it:
        # they are often half a sentence ("lei geral tributária e segue os termos do artigo 90").
        from_tail = False
        if not text:
            tail = TAIL.search(note)
            text, from_tail = (tail.group(1).strip() if tail else ""), True
            if not text:
                return None
        if row:
            return {"ident": f"{row['tipo']}/{row['key']}", "text": text, "rows": [row], "how": how, "kind": "act"}
        if from_tail:
            rows = self.names.get(name_key(text), [])
            return {"ident": f"{rows[0]['tipo']}/{rows[0]['key']}", "text": text, "rows": rows, "how": "name", "kind": "act"} if len(rows) == 1 else None
        if NUMBERED.match(text):
            return {"ident": "n:" + name_key(re.split(r",\s*de\s", text)[0]), "text": re.split(r",\s*de\s", text)[0].strip(), "rows": [], "how": None, "kind": "unconsolidated"}
        if ANAPHORA.match(text):
            return {"ident": "a:" + fold(text), "text": text, "rows": [], "how": None, "kind": "anaphora"}
        rows = self.names.get(name_key(text), [])
        how = "name"
        if not rows and ACRONYM.match(text) and text.isupper():
            rows, how = self.acronyms.get(text, []), "acronym"
            if len(rows) != 1:
                rows = []  # an acronym two acts share names neither
        if len(rows) == 1:
            row = rows[0]
            return {"ident": f"{row['tipo']}/{row['key']}", "text": text, "rows": rows, "how": how, "kind": "act"}
        if rows:
            rows = sorted(rows, key=lambda r: (r.get("data_publicacao") or "", r["key"]))
            return {"ident": "s:" + name_key(text), "text": text, "rows": rows, "how": how, "kind": "several"}
        return {"ident": "u:" + name_key(text), "text": text, "rows": [], "how": None, "kind": "unknown"}

    def find_all(self, text: str | None) -> list[dict]:
        """Every catalog row with the kind and number of the first act named in `text`."""
        row = acts(self.c).find(text)
        if not row:
            return []
        rows = self.numbered.get((row["tipo"], full_year(row["numero"]).lower()), [row])
        return sorted(rows, key=lambda r: (r.get("data_publicacao") or "", r["key"]))

    def has_page(self, row: dict) -> bool:
        """An act page is written for acts the codes cite and acts a subject names."""
        tk = (row["tipo"], row["key"])
        return tk not in self.portal and (bool(self.cited_articles(row)) or tk in self.subjects)

    @staticmethod
    def predates(found: dict, article: dict) -> bool:
        """A name can outlive an act: if the citing wording is older than the act the name
        found, the text cannot mean that act. Only this direction is certain."""
        row = found["rows"][0]
        wording, published = article.get("version_date"), row.get("data_publicacao")
        return found["how"] in ("name", "acronym") and bool(wording and published and wording < published)

    def state(self, row: dict) -> dict:
        tk = (row["tipo"], row["key"])
        cov = self.coverage.get(tk)
        return {
            "articles": cov["articles"] if cov else None,
            "in_force": cov["articles_in_force"] if cov else None,
            "repealed": self.repealed.get(tk),
            "pending": self.pending.get(tk, []),
            "portal": self.portal.get(tk),
        }

    def cited_articles(self, row: dict) -> int:
        return len({r["source_article_id"] for r in self.citing.get((row["tipo"], row["key"]), [])})


def subject_files() -> list[dict]:
    """The subject files of Matérias, read as plain JSON; none when the folder is absent."""
    folder = core.ROOT / "datasets" / "subjects"
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue  # a broken file is the subject feature's to report, not this page's
    return out


def index(c) -> Index:
    """One index per corpus, kept on the corpus: an id() cache could hand a new corpus the
    index of a freed one that had the same id (the tests build several)."""
    if getattr(c, "_acts_index", None) is None:
        c._acts_index = Index(c)
    return c._acts_index


# ---- shared bits of html -------------------------------------------------------------------

def chip(text: str, tone: str) -> str:
    return f'<span class="chip {tone}">{core.e(text)}</span>'


def state_html(ix: Index, row: dict, base: str, long: bool = False) -> str:
    """The state the data gives an act, as chips; with `long`, a sentence per fact."""
    st = ix.state(row)
    chips, lines = [], []
    if st["portal"]:
        chips.append(chip("no portal", "ok"))
    if st["repealed"]:
        rep = st["repealed"]
        chips.append(chip("revogado, ainda citado", "bad"))
        lines.append(f"Nenhum artigo em vigor no texto consolidado do DRE; no conjunto dos diplomas consolidados, {core.count(rep['references'])} remissões de {core.count(rep['citing_instruments'])} diplomas ainda o citam.")
    elif st["articles"] and st["in_force"] == 0:
        # Not "revoked": the pipeline reads no article as in force, which for some acts (e.g.
        # Portaria n.º 9/2013) is how their status was recorded, not a repeal. Ask to confirm.
        chips.append(chip("nenhum artigo lido como em vigor · confirme no DRE", "warn"))
        lines.append(f"Dos {core.count(st['articles'])} artigos do texto consolidado do DRE, o programa não leu nenhum como em vigor. Pode ser um erro de leitura do estado: confirme no DRE antes de concluir que foi revogado.")
    elif st["articles"]:
        chips.append(chip("consolidado no DRE", "plain"))
        lines.append(f"{core.count(st['in_force'])} de {core.count(st['articles'])} artigos em vigor no texto consolidado do DRE.")
    else:
        chips.append(chip("consolidado no DRE", "plain"))
        if st["articles"] == 0:
            lines.append("O DRE não o divide em artigos.")
    for p in st["pending"]:
        chips.append(chip(f"revogação a {core.day(p['takes_effect'])}", "warn"))
        lines.append(f"Há artigos com revogação já publicada que produz efeitos a {core.day(p['takes_effect'])}; {core.count(p['references'])} remissões citam-nos.")
    out = " ".join(chips)
    if long and lines:
        out += "".join(f'<p class="act-fact">{core.e(line)}</p>' for line in lines)
    return out


def act_href(ix: Index, row: dict, base: str) -> str:
    """The act's page here when the codes cite it (or the code's own pages), else DRE."""
    slug = ix.portal.get((row["tipo"], row["key"]))
    if slug:
        return f"{base}{slug}/index.html"
    if ix.has_page(row):
        return f"{base}diplomas/{quote(page_name(row))}"
    return act_url(row)


def act_link(ix: Index, row: dict, base: str, title_first: bool = False) -> str:
    """'Código das Sociedades Comerciais Decreto-Lei n.º 262/86': the name when the catalog's
    designation is a name, the number first when it is a long summary or when asked."""
    name, title = short_name(row), act_title(row)
    if title_first or not name or len(name) > 90:
        name, number = title, ""
    else:
        number = title if name != title else ""
    num = f' <span class="act-num">{core.e(number)}</span>' if number else ""
    return f'<a class="act-name" href="{core.e(act_href(ix, row, base))}">{core.e(name)}</a>{num}'


def dre_after(ix: Index, row: dict, base: str) -> str:
    """'texto no DRE' next to an act's name, unless the name already goes there."""
    return "" if act_href(ix, row, base) == act_url(row) else " " + dre_link(row)


def dre_link(row: dict, label: str = "texto no DRE") -> str:
    return f'<a class="dre" href="{core.e(act_url(row))}" rel="noopener">{core.e(label)}</a>'


HOW_PT = {
    "number": "identificado pelo número",
    "name": "Identificado pelo nome: é o único diploma do catálogo do DRE com este nome (sem contar acentos, grafia antiga e preposições).",
    "acronym": "Identificado pela sigla, que só este diploma do catálogo do DRE usa.",
}


def predates(c, en: dict, article: dict) -> str:
    row = en["rows"][0]
    wording, published = article.get("version_date"), row.get("data_publicacao")
    if Index.predates(en, article):
        return (f'<p class="meta warn-t">A redação deste artigo ({core.e(core.day(wording))}) é anterior a esse diploma: '
                'a remissão refere-se a outro, que não foi identificado.</p>')
    return ""


# ---- article page: other acts and the chain ------------------------------------------------

def quotes(c, refs: list[dict], base: str) -> str:
    """The citing words, each a link to the unit of this article that holds it."""
    out = []
    for ref in sorted(refs, key=lambda r: r["start"])[:6]:
        anchor = core.unit_anchor(ref["source_id"], ref["source_article_id"]) if ref["source_id"] != ref["source_article_id"] else ""
        words = core.e(re.sub(r"\s+", " ", core.plain(ref["quote"])))
        out.append(f'<a href="#{core.e(anchor)}">«{words}»</a>' if anchor else f"«{words}»")
    more = f" e mais {len(refs) - 6}" if len(refs) > 6 else ""
    return f'<p class="act-q">{" · ".join(out)}{more}</p>'


def other_acts(c, ix: Index, article: dict, base: str) -> str:
    entries = ix.by_article.get(article["id"], [])
    if not entries:
        return ""
    items = []
    for en in sorted(entries, key=lambda x: min(r["start"] for r in x["refs"])):
        if en["kind"] == "act" and Index.predates(en, article):
            row = en["rows"][0]
            head = f'<div class="act-h"><b>{core.e(en["text"])}</b></div>'
            status = f'<div class="act-s">{chip("diploma por identificar", "warn")}</div>'
            how = f'<p class="meta">O único diploma do catálogo do DRE com este nome é {act_link(ix, row, base)}, de {core.e(core.day(row.get("data_publicacao")))}.</p>' + predates(c, en, article)
        elif en["kind"] == "act":
            row = en["rows"][0]
            head = f'<div class="act-h">{act_link(ix, row, base)}</div>'
            status = f'<div class="act-s">{state_html(ix, row, base)}{dre_after(ix, row, base)}</div>'
            how = (f'<p class="meta">{HOW_PT[en["how"]]}</p>' if en["how"] != "number" else "") + predates(c, en, article)
        elif en["kind"] == "several":
            head = f'<div class="act-h"><b>{core.e(en["text"])}</b></div>'
            options = "".join(f"<li>{act_link(ix, r, base)} {state_html(ix, r, base)}{dre_after(ix, r, base)}</li>" for r in en["rows"])
            what = "número" if en["how"] == "number" else "nome"
            status = f'<div class="act-s">{chip(f"vários atos com este {what}", "warn")}</div><p class="meta">{len(en["rows"])} diplomas do catálogo do DRE têm este {what}. O texto não diz qual; não escolhemos.</p><ul class="act-alts">{options}</ul>'
            how = ""
        elif en["kind"] == "unconsolidated":
            head = f'<div class="act-h"><b>{core.e(en["text"])}</b></div>'
            status = f'<div class="act-s">{chip("não consolidado no DRE", "warn")} <span class="meta">confirme se está em vigor</span></div>'
            how = ""
        elif en["kind"] == "anaphora":
            head = f'<div class="act-h"><b>{core.e(en["text"])}</b></div>'
            status = '<p class="meta">Diploma nomeado antes no texto; o programa não o identificou.</p>'
            how = ""
        else:
            head = f'<div class="act-h"><b>{core.e(en["text"])}</b></div>'
            status = f'<div class="act-s">{chip("não encontrado no catálogo", "plain")}</div><p class="meta">Nenhum diploma do catálogo do DRE tem exatamente este nome. Nomes aproximados não são ligados.</p>'
            how = ""
        items.append(f"<li>{head}{status}{quotes(c, en['refs'], base)}{how}</li>")
    unconsolidated = "«Não consolidado no DRE»: o diploma não está no catálogo de legislação consolidada do DRE, o que acontece muitas vezes a diplomas revogados. " if any(en["kind"] == "unconsolidated" for en in entries) else ""
    return (
        f'<section class="acts-cited"><h2>Outros diplomas citados <span class="n">{len(items)}</span></h2>'
        f'<ul class="plain acts-list">{"".join(items)}</ul>'
        f'<p class="meta">{unconsolidated}O texto destes diplomas ainda não está nos dados: o estado vem do catálogo e do relatório sobre todos os diplomas consolidados pelo DRE. <a href="{base}diplomas.html">Todos os diplomas</a></p></section>'
    )


def repeals_of(c, provision_id: str) -> list[dict]:
    return [a for a in c.amendments.get(provision_id, []) if a["action"] == "revogado"]


def amending_act(c, ix: Index, a: dict, base: str) -> tuple[str, str]:
    """The act named in an amendment note, and a line on its state: its catalog entry when
    DRE consolidates it, else its text as published."""
    name = core.act_name(a["amending_title"]) or "diploma não indicado"
    rows = ix.find_all(name)
    if len(rows) == 1:
        row = rows[0]
        return act_link(ix, row, base), f'<div class="act-s">{state_html(ix, row, base)}{dre_after(ix, row, base)}</div>'
    published = core.web(a["amending_url"])
    if rows:
        link = f'<a class="act-name" href="{core.e(published)}" rel="noopener">{core.e(name)}</a>' if published else core.e(name)
        options = " · ".join(act_link(ix, r, base) for r in rows)
        return link, f'<div class="act-s">{chip("vários atos com este número", "warn")} <span class="meta">no catálogo do DRE: {options}</span></div>'
    if published:
        link = f'<a class="act-name" href="{core.e(published)}" rel="noopener">{core.e(name)}</a>'
        return link, f'<div class="act-s">{chip("não consolidado no DRE", "warn")} <span class="meta">a ligação abre o diploma como foi publicado</span></div>'
    return core.e(name), ""


def chain(c, ix: Index, article: dict, base: str) -> str:
    """For each cited provision of the codes that is repealed, suspended or about to be
    repealed: by which act, from when, and what the data says about that act."""
    seen, items = set(), []
    for ref in c.outgoing.get(article["id"], []):
        target = ref["target_id"]
        if not target or target in seen or target not in c.provisions:
            continue
        tart = c.article_of(target)
        if not tart or tart == article["id"]:
            continue
        p, ap = c.provisions[target], c.provisions[tart]
        pending = ref["status"] == "resolved" and ap["repealed_on"] and ap["repealed_on"] > c.as_of
        if ref["status"] not in ("resolved_revoked", "resolved_suspended") and not pending:
            continue
        seen.add(target)
        anchor = core.unit_anchor(ref["source_id"], ref["source_article_id"]) if ref["source_id"] != ref["source_article_id"] else ""
        words = core.e(re.sub(r"\s+", " ", core.plain(ref["quote"])))
        cited = f'<a href="#{core.e(anchor)}">«{words}»</a>' if anchor else f"«{words}»"
        steps = []
        if ref["status"] == "resolved_suspended":
            since = ap["suspended_date"]
            steps.append(f"<li>Suspenso{f' desde {core.e(core.day(since))}' if since else ''}. O DRE não diz até quando.</li>")
        # A unit of a repealed article goes with its article; a unit repealed on its own has no note.
        whole = p["kind"] == "artigo" or ap["status"] != "in_force"
        repeals = repeals_of(c, tart) if whole else []
        if ref["status"] == "resolved_revoked" or pending:
            if repeals:
                for a in repeals:
                    # The note's date of effect; without one, only the publication date is known.
                    effect, out = a["effective_date"], core.published(a["amending_title"])
                    when = f", com efeitos a {core.e(core.day(effect))}" if effect else f", publicado a {core.e(core.day(out))} (o DRE não indica a data de efeitos)" if out else ""
                    verb = "Revogação publicada" if pending else "Revogado"
                    link, state = amending_act(c, ix, a, base)
                    steps.append(f"<li>{verb} por {link}{when}.{state}</li>")
            elif whole:
                when = ap["repealed_on"]
                steps.append(f"<li>Revogado{f' com efeitos a {core.e(core.day(when))}' if when else ''}. O DRE não indica por que diploma.</li>")
            else:
                # DRE records amendments per article; a número or alínea marked "(Revogado.)"
                # has no note of its own. The article's amendments are listed, not chosen from.
                history = [a for a in c.amendments.get(tart, []) if a["action"] in ("alterado", "republicado", "revogado")]
                listed = "; ".join(f'{core.e(core.act_name(a["amending_title"]))} ({core.e(core.day(core.published(a["amending_title"]) or a["effective_date"]))})' for a in history[-3:])
                lead = "O texto marca esta divisão como revogada. O DRE regista as alterações por artigo, por isso não diz que diploma a revogou."
                steps.append(f"<li>{lead}{f' Últimas alterações ao artigo: {listed}.' if listed else ''} <a href=\"{c.url(tart, base)}\">Histórico do artigo</a></li>")
        tone = "warn" if pending else "bad"
        label = "revogação publicada" if pending else core.REF_PT.get(ref["status"], ref["status"])
        items.append(
            f'<li><div class="act-h">{cited} → <a href="{c.url(target, base)}">{core.e(c.label(target))}</a> {chip(label, tone)}</div>'
            f'<ol class="chain">{"".join(steps)}</ol></li>'
        )
    if not items:
        return ""
    return (
        f'<section class="acts-chain"><h2>Normas citadas que deixaram de vigorar <span class="n">{len(items)}</span></h2>'
        f'<ul class="plain acts-list">{"".join(items)}</ul>'
        '<p class="meta">Os dados dizem que a norma foi revogada e, quando o DRE o regista, por que diploma. Não dizem se esse diploma manda aplicar outra norma no lugar desta nem se tem regime transitório: confirme no diploma revogatório.</p></section>'
    )


@F.article("sections", order=20)
def article_panel(c, article: dict, base: str) -> str:
    ix = index(c)
    return chain(c, ix, article, base) + other_acts(c, ix, article, base)


# ---- pages ---------------------------------------------------------------------------------

def kind_names(ix: Index) -> dict[str, str]:
    """'decreto-lei' -> 'Decreto-Lei', from the catalog's own titles."""
    seen: dict[str, Counter] = defaultdict(Counter)
    for row in ix.rows.values():
        title = row.get("titulo") or ""
        seen[row["tipo"]][title.split(" n.º ")[0] if " n.º " in title else ""] += 1
    out = {}
    for tipo, counter in seen.items():
        name = next((n for n, _ in counter.most_common() if n), "")
        out[tipo] = name or tipo.replace("-", " ").capitalize()
    return out


def write_data(c, ix: Index, out) -> tuple[list, dict]:
    """data/diplomas.json.gz: one row per catalog act, compact. A title the kind and number
    rebuild ('Decreto-Lei' + ' n.º ' + '262/86') is stored as the number only."""
    names = kind_names(ix)
    tipos = sorted(names, key=lambda t: (-sum(1 for r in ix.rows.values() if r["tipo"] == t), t))
    tindex = {t: i for i, t in enumerate(tipos)}
    rows = []
    for row in sorted(ix.rows.values(), key=lambda r: (r.get("data_publicacao") or "", r["key"]), reverse=True):
        st = ix.state(row)
        flags = 0
        flags |= REPEALED_CITED if st["repealed"] else 0
        flags |= NONE_IN_FORCE if st["articles"] and st["in_force"] == 0 else 0
        flags |= PENDING if st["pending"] else 0
        flags |= IN_PORTAL if st["portal"] else 0
        flags |= HAS_PAGE if ix.has_page(row) else 0
        title = act_title(row)
        prefix = names[row["tipo"]] + " n.º "
        if title.startswith(prefix):
            number = title[len(prefix):]
        else:
            number, flags = title, flags | FULL_TITLE
        rec = [tindex[row["tipo"]], row["key"], number, row.get("designacao") or "", (row.get("data_publicacao") or "").replace("-", ""), ix.cited_articles(row), flags]
        if st["portal"]:
            rec.append(st["portal"])
        rows.append(rec)
    payload = {"kinds": [[t, names[t]] for t in tipos], "dre": CONSOLIDATED, "rows": rows}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    (out / "data").mkdir(exist_ok=True)
    with gzip.GzipFile(out / "data" / "diplomas.json.gz", "wb", mtime=0, compresslevel=9) as fh:
        fh.write(raw)
    return tipos, names


def row_html(ix: Index, row: dict, base: str) -> str:
    """One act in the list; assets/acts.js draws the same markup."""
    n = ix.cited_articles(row)
    st = ix.state(row)
    marks = []
    if st["portal"]:
        marks.append(chip("no portal", "ok"))
    elif n:
        marks.append(chip(f"citado nos códigos ({n})", "plain"))
    if st["repealed"]:
        marks.append(chip("revogado, ainda citado", "bad"))
    elif st["articles"] and st["in_force"] == 0:
        marks.append(chip("nenhum artigo lido como em vigor · confirme", "warn"))
    if st["pending"]:
        marks.append(chip("revogação publicada", "warn"))
    date = core.day(row.get("data_publicacao"))
    return (
        f'<li><div class="act-h">{act_link(ix, row, base, title_first=True)}</div>'
        f'<p class="act-d">{core.e(row.get("designacao") or "")}</p>'
        f'<p class="meta">{core.e(date)}{" · " if date else ""}{dre_link(row)} {" ".join(marks)}</p></li>'
    )


def diplomas_page(c, ix: Index, tipos: list, names: dict) -> str:
    cited = sorted((r for r in ix.rows.values() if ix.cited_articles(r) and not ix.portal.get((r["tipo"], r["key"]))), key=lambda r: (-ix.cited_articles(r), act_title(r)))
    counts = Counter(r["tipo"] for r in ix.rows.values())
    options = '<option value="">Todos os tipos</option>' + "".join(f'<option value="{core.e(t)}">{core.e(names[t])} ({core.count(counts[t])})</option>' for t in tipos)
    repealed = sum(1 for r in ix.rows.values() if ix.state(r)["repealed"])
    body = f"""<div class="read wide diplomas">
  <h1>Diplomas</h1>
  <p class="epi">Os {core.count(len(ix.rows))} atos que o DRE consolida. {core.count(len(cited))} são citados nos códigos deste portal; {core.count(repealed)} estão revogados e ainda são citados por outros diplomas (<a href="revogados.html">ver lista</a>).</p>
  <form class="acts-find" role="search" onsubmit="return false">
    <label class="sr" for="acts-q">Procurar um diploma</label>
    <input id="acts-q" type="search" autocomplete="off" placeholder="Número ou palavras: 262/86, sociedades comerciais" aria-describedby="acts-count">
    <label class="sr" for="acts-kind">Tipo de diploma</label>
    <select id="acts-kind">{options}</select>
    <label class="acts-only"><input id="acts-cited" type="checkbox"> só os citados nos códigos</label>
  </form>
  <p class="meta" id="acts-count" aria-live="polite">Citados nos códigos, por número de artigos que os citam:</p>
  <ol class="plain acts-list acts-rows" id="acts-rows">{"".join(row_html(ix, r, "") for r in cited)}</ol>
  <p id="acts-more-wrap" hidden><button class="btn" type="button" id="acts-more">Mostrar mais</button></p>
  <p class="meta">Só o catálogo destes diplomas está nos dados (número, título, sumário, endereço) e o relatório sobre o texto de todos eles; o texto, artigo a artigo, ainda não. «Sem artigos em vigor no DRE»: o texto consolidado tem artigos e nenhum em vigor, o que costuma querer dizer que o diploma foi revogado; confirme no DRE.</p>
</div>"""
    meta = '<meta name="acts-data" content="data/diplomas.json.gz">\n'
    # The top bar's article finder also reads ?q= (assets/app.js) and would open its own
    # list over this page's search; here the page's own box takes the query.
    return core.frame("Diplomas", body, "", here="diplomas.html", meta=meta, search=False, kind="diplomas")


def act_page(c, ix: Index, row: dict) -> str:
    base = "../"
    refs = ix.citing[(row["tipo"], row["key"])]
    by_code: dict[str, list[dict]] = defaultdict(list)
    for ref in refs:
        by_code[c.inst(ref["source_article_id"])["slug"]].append(ref)
    blocks = []
    for slug in [s for s in c.slugs if s in by_code]:
        lis = []
        for ref in sorted(by_code[slug], key=lambda r: (c.provisions[r["source_article_id"]]["ord"], r["start"])):
            source = c.provisions[ref["source_article_id"]]
            gone = " " + chip(core.STATUS_PT.get(source["status"], source["status"]), "bad") if source["status"] != "in_force" else ""
            lis.append(f'<li><a href="{c.url(ref["source_id"], base)}">{core.e(c.label(ref["source_id"]))}</a>{gone}<span class="ctx">{core.snippet(source["text"] or "", ref["start"], ref["end"])}</span></li>')
        name = core.code_name(c.by_slug[slug])
        articles = len({r["source_article_id"] for r in by_code[slug]})
        blocks.append(f'<section><h2>{core.e(name)} <span class="n">{articles}</span></h2><ol class="plain refs">{"".join(lis)}</ol></section>')
    named = Counter(re.sub(r"\s+", " ", ref["target_instrument_text"] or "") for ref in refs if ref["target_instrument_text"])
    how = ""
    if named:
        how = '<p class="meta">Nos códigos é nomeado como: ' + ", ".join(f"«{core.e(t)}»" for t, _ in named.most_common(4)) + ".</p>"
    date = row.get("data_publicacao")
    props = [("Publicação", core.e(core.day(date)) if date else "—"), ("Estado", state_html(ix, row, base, long=True)), ("Texto", dre_link(row, "texto consolidado no DRE"))]
    eli = core.web(row.get("eli"))
    if eli:
        props.append(("ELI", f'<a class="dre" href="{core.e(eli)}" rel="noopener">{core.e(eli)}</a>'))
    rows = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in props)
    articles = len({r["source_article_id"] for r in refs})
    cited = f"Citado em {core.count(articles)} {'artigo' if articles == 1 else 'artigos'} dos códigos deste portal." if articles else "Não é citado nos códigos deste portal."
    subjects = ix.subjects.get((row["tipo"], row["key"]), [])
    subj = ""
    if subjects:
        lis = "".join(
            f'<li><a href="{base}materias/{quote(str(m["slug"]))}.html">{core.e(m["title"])}</a>'
            f' <span class="meta">{"possivelmente relacionado (por título)" if m["related"] else core.e(m["role"] or "")}</span></li>'
            for m in subjects
        )
        subj = f'<section><h2>Matérias <span class="n">{len(subjects)}</span></h2><ul class="plain">{lis}</ul><p class="meta">Listas iniciais geradas automaticamente, por rever por juristas.</p></section>'
    changed = ix.changed.get((row["tipo"], row["key"]), [])
    chg = ""
    if changed:
        seen, lis = set(), []
        for pid, a in sorted(changed, key=lambda x: (c.provisions[x[0]]["instrument_id"], c.provisions[x[0]]["ord"])):
            if pid in seen or pid not in c.provisions:
                continue
            seen.add(pid)
            effect = f' <span class="meta">efeitos a {core.e(core.day(a["effective_date"]))}</span>' if a["effective_date"] else ""
            lis.append(f'<li><a href="{c.url(pid, base)}">{core.e(c.label(pid))}</a> · {core.e(a["action"])}{effect}</li>')
        shown = "".join(lis[:40]) + (f'<li class="more"><details><summary>mais {len(lis) - 40}</summary><ul class="plain">{"".join(lis[40:])}</ul></details></li>' if len(lis) > 40 else "")
        chg = f'<section><h2>O que alterou nos códigos <span class="n">{len(lis)}</span></h2><p class="meta">Das notas de alteração do DRE aos artigos dos códigos deste portal.</p><ul class="plain">{shown}</ul></section>'
    unknown = "o artigo citado" if articles else "o que diz"
    body = f"""<article class="read act-page">
  <p class="trail"><a href="../diplomas.html">Diplomas</a></p>
  <h1>{core.e(act_title(row))}</h1>
  <p class="epi">{core.e(row.get("designacao") or "")}</p>
  <dl class="props">{rows}</dl>
  <p>{cited}</p>
  {how}
  {"".join(blocks)}
  {chg}
  {subj}
  <section class="plainbox"><h2>O que estes dados ainda não têm</h2>
  <p>O texto deste diploma ainda não está nos dados: não se vê aqui {unknown}, se foi alterado ou revogado, nem por que diploma. O estado acima vem do catálogo do DRE e do relatório sobre o texto de todos os diplomas consolidados. Quando o texto for carregado, esta página mostra os artigos do diploma e a cadeia de revogações.</p></section>
</article>"""
    return core.frame(act_title(row), body, base, here="diplomas.html", kind="act")


def revogados_page(c, ix: Index) -> str:
    report = c.full_report or {}
    repealed = report.get("repealed_acts_still_cited") or []
    pending = report.get("pending_repeals") or []

    def name_cell(entry: dict) -> str:
        tk = ix._tk(entry.get("url")) or ix.by_instrument.get(entry.get("instrument"))
        row = ix.by_tk.get(tk) if tk else None
        if row:
            sub = '<span class="sub">citado nos códigos deste portal</span>' if ix.cited_articles(row) else ""
            return f'<th scope="row">{act_link(ix, row, "")}{sub}</th>'
        return f'<th scope="row">{core.e(entry.get("name") or entry.get("instrument"))}</th>'

    def dre_cell(entry: dict) -> str:
        tk = ix._tk(entry.get("url")) or ix.by_instrument.get(entry.get("instrument"))
        row = ix.by_tk.get(tk) if tk else None
        return f"<td>{dre_link(row, 'DRE')}</td>" if row else "<td></td>"

    rep_rows = "".join(
        f'<tr>{name_cell(a)}<td class="num">{core.count(a["references"])}</td><td class="num">{core.count(a["citing_articles"])}</td><td class="num">{core.count(a["citing_instruments"])}</td>{dre_cell(a)}</tr>'
        for a in repealed
    )
    pen_rows = "".join(
        f'<tr>{name_cell(a)}<td>{core.e(core.day(a["takes_effect"]))}</td><td class="num">{core.count(a["references"])}</td><td class="num">{core.count(a["citing_articles"])}</td><td class="num">{core.count(a["other_citing_instruments"])}</td>{dre_cell(a)}</tr>'
        for a in pending
    )
    refs = sum(a["references"] for a in repealed)
    cited_here = sum(1 for a in repealed if (lambda tk: tk and ix.by_tk.get(tk) and ix.cited_articles(ix.by_tk[tk]))(ix._tk(a.get("url"))))
    if not report:
        intro = "<p>O relatório sobre todos os diplomas consolidados não está nesta construção do portal.</p>"
    else:
        intro = f"""<p class="epi">{core.count(len(repealed))} diplomas sem nenhum artigo em vigor continuam a ser citados por outros diplomas consolidados pelo DRE: {core.count(refs)} remissões ao todo.</p>
  <p>Uma remissão para um diploma revogado é o elo partido de uma cadeia: um código remete para o decreto X, que foi revogado pelo diploma Y. Muitas vezes Y substitui X e a remissão passa a valer para a norma correspondente de Y; outras vezes Y manda aplicar X a factos anteriores, ou não diz nada. É uma pergunta por diploma, não por remissão, e é para um jurista.</p>
  <p class="meta">«Revogado» quer dizer aqui que o texto consolidado do DRE não tem nenhum artigo em vigor. O relatório não diz que diploma o revogou: isso está no texto do diploma revogado, que ainda não está nos dados deste portal. {core.count(cited_here)} destes diplomas são citados nos códigos deste portal.</p>"""
    body = f"""<div class="read wide revogados">
  <h1>Revogados ainda citados</h1>
  {intro}
  {f'''<section><h2>Diplomas revogados ainda citados <span class="n">{len(repealed)}</span></h2>
  <div class="tbl"><table><thead><tr><th scope="col">Diploma</th><th scope="col" class="num">Remissões</th><th scope="col" class="num">Artigos que o citam</th><th scope="col" class="num">Diplomas que o citam</th><th scope="col"><span class="sr">Ligação</span></th></tr></thead><tbody>{rep_rows}</tbody></table></div></section>''' if repealed else ""}
  {f'''<section><h2>Revogações publicadas que ainda não produzem efeitos <span class="n">{len(pending)}</span></h2>
  <p class="meta">Artigos em vigor a {core.e(core.day(c.as_of))} cuja revogação já foi publicada. Citá-los está certo hoje e deixa de estar nessa data.</p>
  <div class="tbl"><table><thead><tr><th scope="col">Diploma</th><th scope="col">Efeitos a</th><th scope="col" class="num">Remissões</th><th scope="col" class="num">Artigos que os citam</th><th scope="col" class="num">Outros diplomas</th><th scope="col"><span class="sr">Ligação</span></th></tr></thead><tbody>{pen_rows}</tbody></table></div></section>''' if pending else ""}
</div>"""
    return core.frame("Revogados ainda citados", body, "", here="revogados.html", kind="revogados")


@F.page(order=30)
def write(c, out) -> None:
    ix = index(c)
    tipos, names = write_data(c, ix, out)
    (out / "diplomas.html").write_text(diplomas_page(c, ix, tipos, names), encoding="utf-8")
    (out / "revogados.html").write_text(revogados_page(c, ix), encoding="utf-8")
    folder = out / "diplomas"
    folder.mkdir(exist_ok=True)
    for tk in sorted(set(ix.citing) | set(ix.subjects)):
        row = ix.by_tk.get(tk)
        if row and ix.has_page(row):
            (folder / page_name(row)).write_text(act_page(c, ix, row), encoding="utf-8")
