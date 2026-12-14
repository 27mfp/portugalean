"""What a practising lawyer asks of a code besides its text: what changed and what is about to,
a way to follow it, the terms the code defines, the time limits it sets, and the articles that
sit in the same web of citations.

Everything here is read from the amendment table and the text, with fixed rules. The rules
prefer missing a definition or a time limit to showing a wrong one; each one is tested on
sentences of the codes (tests/test_portal_lawyer.py).
"""

from __future__ import annotations

import html
import math
import os
import re
import unicodedata
import uuid
from collections import Counter, defaultdict
from datetime import date, timedelta

import build as core
import features as F
from features.common import KINDS, NAMED as ACT_NAMED, acts, full_year

F.nav("alteracoes.html", "Alterações", order=40)
F.script("lawyer.js", ("changes", "definitions", "limits"))
F.tool("alteracoes.html", "Alterações", "O que mudou nos códigos no último ano e o que vai mudar; feeds para seguir", 40, group="Acompanhar")
F.tool("definicoes.html", "Definições", "Os termos que os códigos definem, com o artigo e a frase", 50, group="Ler")
F.tool("prazos.html", "Prazos", "Os prazos escritos no texto, por código e por unidade", 60, group="Ler")

MONTHS_FULL = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
# DRE's amendment notes, in the words a reader expects.
ACTION_PT = {
    "alterado": "Alterado", "revogado": "Revogado", "aditado": "Aditado", "retificado": "Retificado",
    "suspenso": "Suspenso", "reposto": "Reposto", "republicado": "Republicado",
    "inconstitucional": "Declarado inconstitucional", "renumerado": "Renumerado", "other": "Outra alteração",
}
# The plural, for lists of articles one act touched ("Alterados: 549.º, 812.º").
ACTION_MANY = {
    "alterado": "Alterados", "revogado": "Revogados", "aditado": "Aditados", "retificado": "Retificados",
    "suspenso": "Suspensos", "reposto": "Repostos", "republicado": "Republicados",
    "inconstitucional": "Declarados inconstitucionais", "renumerado": "Renumerados", "other": "Outras alterações",
}
# Feed links are absolute only when the site's address is known; otherwise they are relative
# to the feed file, which Atom readers resolve against the feed's own address.
SITE_URL = os.environ.get("PORTAL_SITE_URL", "").strip()
FEED_NS = uuid.uuid5(uuid.NAMESPACE_URL, core.REPO + "/lei/feeds")
FEED_ENTRIES = 100


def fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch)).lower()


def iso_date(text: str | None) -> str | None:
    return text if text and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else None


# ---- the text, cut into lines with their offsets ---------------------------------------------

# A unit of DRE's text ends at a line break, written as a newline, a carriage return or <br/>.
BREAK = re.compile(r"<br\s*/?>|\r\n|\r|\n", re.I)


def lines(text: str) -> list[tuple[int, int]]:
    """(start, end) of every line, offsets into the unchanged text."""
    out, pos = [], 0
    for m in BREAK.finditer(text):
        out.append((pos, m.start()))
        pos = m.end()
    out.append((pos, len(text)))
    return [(a, b) for a, b in out if text[a:b].strip()]


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", core.plain(text)).strip()


def marked(text: str, a: int, b: int, start: int, end: int) -> str:
    """text[a:b] as HTML, with text[start:end] marked. Each part is cleaned and escaped on its own,
    so the mark never moves."""
    head, mid, tail = (re.sub(r"\s+", " ", core.plain(s)) for s in (text[a:start], text[start:end], text[end:b]))
    return f"{core.e(head.lstrip())}<mark>{core.e(mid)}</mark>{core.e(tail.rstrip())}"


def sentence(text: str, a: int, b: int, start: int, end: int, limit: int = 420) -> tuple[int, int]:
    """The sentence of line [a, b) holding [start, end): the whole line when it is short, else
    cut at the full stops around the match."""
    if b - a <= limit:
        return a, b
    stops = [m.end() for m in re.finditer(r"[.;]\s+(?=[A-ZÁÉÍÓÚÂÊÔÀÇ«])", text[a:b])]
    lo = max((a + s for s in stops if a + s <= start), default=a)
    hi = min((a + s for s in stops if a + s >= end), default=b)
    return lo, hi


def unit_at(c, article: dict, offset: int) -> str:
    """The deepest unit (número, alínea) holding this offset, for the link; else the article."""
    best, level = article["id"], -1
    for u in c.units.get(article["id"], []):
        if u["text_start"] is not None and u["text_start"] <= offset < (u["text_end"] or 0) and u["level"] > level:
            best, level = u["id"], u["level"]
    return best


# ---- definitions -------------------------------------------------------------------------------

# Words that open the definition after the defined term: "entende-se por dolo qualquer sugestão",
# "por horário de trabalho a determinação". After a preposition the same word belongs to the
# term ("valor normal de um bem"), so it does not end it.
OPENERS = {"o", "a", "os", "as", "um", "uma", "uns", "umas", "qualquer", "quaisquer", "todo", "toda", "todos", "todas",
           "aquele", "aquela", "aqueles", "aquelas", "cada"}
PREPS = {"de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas", "por", "pelo", "pela", "para", "com", "sem",
         "sob", "entre", "ao", "à", "aos", "às", "e", "ou"}
# The alíneas of a list of defined terms: «Território nacional» o território…, 'Vítima':,
# Trabalhadora grávida, a trabalhadora…, Crime: o conjunto…, Documento - a declaração….
QUOTED = re.compile(r"[«'‘\"“]([^«»'‘’\"“”]{2,90})[»'’\"”]")
NAMED = re.compile(r"([A-ZÁÉÍÓÚÂÊÔÀÇ][^,:;()«»\d]{1,80}?)\s*(?:,|:|\s[-–—])\s+(?=(?:" + "|".join(sorted(OPENERS)) + r"|sempre que|quando)\b)", re.I)
TRIGGER = re.compile(r"\b(?:entende-se|entendem-se)\s+por\b|\b(?:considera-se|consideram-se)\s*:|\bdenomina-se\s+|\bdiz(?:-se|em-se)\s+", re.I)
# After "diz-se" the term also ends at "quando", "quem", "tudo", "tanto": "A obrigação diz-se
# natural, quando…" (CC 402.º), "Diz-se coisa tudo aquilo…" (CC 202.º), "Diz-se litigante de
# má-fé quem…" (CPC 542.º).
SAYS = OPENERS | {"quando", "quem", "tudo", "tanto"}
# "Locação é o contrato pelo qual…" (CC 1022.º), "Contrato de trabalho é aquele pelo qual…"
# (CT 11.º), "A citação é o ato pelo qual…" (CPC 219.º): a whole number or article opening so.
IS_A = re.compile(r"(?:\d+\s*(?:-|\.)\s*)?(?:(?:A|O|As|Os)\s+)?(?P<t>[A-ZÁÉÍÓÚÂÊÔÀÇa-záéíóúâêôãõç][^,.;:()\d]{1,60}?)\s+é\s+"
                  r"(?:o\s+(?:contrato|negócio(?:\s+jurídico)?|acto|ato)\b|aquel[ea]\s+(?:pel[oa]\s+qual|em\s+que)\b)")
MARK = re.compile(r"\s*([a-z]{1,2}|[ivxl]+|\d{1,2})\)\s*")
WORD = re.compile(r"[^\s,;:.]+")


def _inline_term(rest: str, openers: set = OPENERS, at_stop: bool = False, most: int = 6) -> tuple[int, int] | None:
    """(start, end) inside `rest` of the term that `rest` begins with, or None when its end is not
    plain: the term runs to the first opener word not after a preposition, or to a comma; with
    at_stop, a short term may also end the sentence ("o negócio diz-se simulado.")."""
    words = list(WORD.finditer(rest))
    for i, w in enumerate(words):
        if i == 0:
            if w.group(0).lower() in openers:
                return None
            continue
        between = rest[words[i - 1].end():w.start()]
        if "," in between:
            # "por uso diário, o de vinte e quatro horas" ends the term; "motivos de mercado,
            # estruturais ou tecnológicos" goes on, and where it ends is not plain.
            if w.group(0).lower() not in openers:
                return None
            end = i
            break
        if re.search(r"[;:.]", between):
            if at_stop and re.match(r"\s*\.", between) and i <= 3:
                end = i
                break
            return None
        if w.group(0).lower() in openers and words[i - 1].group(0).lower() not in PREPS:
            end = i
            break
    else:
        if not (at_stop and words and len(words) <= 3 and re.match(r"\s*\.", rest[words[-1].end():])):
            return None
        end = len(words)
    if not 1 <= end <= most:
        return None
    return words[0].start(), words[end - 1].end()


def _list_items(text: str, rows: list[tuple[int, int]], first: int):
    """The alíneas after an introducing line: (term start, term end, item start, item end). A
    sub-item (i), 1)) belongs to the alínea above; the list ends at anything else."""
    expected, current = "a", None
    for a, b in rows[first:]:
        m = MARK.match(text, a, b)
        marker = m.group(1) if m else None
        if marker == expected:
            if current:
                yield current
            current = None
            expected = chr(ord(expected) + 1)
            body = m.end()
            q = QUOTED.match(text, body, b)
            if q and q.start() == body:
                current = [q.start(1), q.end(1), a, b]
            else:
                n = NAMED.match(text, body, b)
                if n and len(n.group(1).split()) <= 8 and not re.search(r"\(Revogad", text[a:b]):
                    current = [n.start(1), n.start(1) + len(n.group(1).rstrip()), a, b]
                else:
                    current = [None, None, a, b]
        elif marker and current is not None:
            current[3] = b  # i), ii), 1), 2) under the alínea
        else:
            break
    if current:
        yield current


def says(text: str, at: int, a: int, b: int, out: list[dict]) -> None:
    """The term after "diz-se" at `at`, and those the same sentence adds: ", aluguer quando incide
    sobre coisa móvel" (CC 1023.º), ", e civis as rendas" (CC 212.º)."""
    stop = re.search(r"\.(?:\s|$)|;", text[at:b])
    limit = at + stop.end() if stop else b
    q = QUOTED.match(text, at, b)
    if q:
        out.append({"term": q.group(1), "start": q.start(1), "end": q.end(1), "a": a, "b": b, "head": None})
        return
    found = _inline_term(text[at:limit], SAYS, at_stop=True, most=5)
    if not found:
        return
    te = at + found[1]
    out.append({"term": text[at + found[0]:te], "start": at + found[0], "end": te, "a": a, "b": b, "head": None})
    for more in re.finditer(r",\s+(?:e\s+)?(?=[a-záéíóúâêôãõç]+(?:\s+[a-záéíóúâêôãõç]+){0,2}\s+(?:quando|as?|os?)\s)", text[te:limit]):
        start = te + more.end()
        again = _inline_term(text[start:limit], SAYS, most=2)
        if again and (more.group(0).strip(", ") or re.match(r"[a-záéíóúâêôãõç]+(?:\s+[a-záéíóúâêôãõç]+)?\s+quando\b", text[start:limit])):
            out.append({"term": text[start + again[0]:start + again[1]], "start": start + again[0], "end": start + again[1], "a": a, "b": b, "head": None})


def definitions(text: str) -> list[dict]:
    """Terms the text defines: {term, start, end, a, b, head} where [start, end) is the term,
    [a, b) the defining sentence, and head, for a list, the line that introduces it."""
    text = text or ""
    rows = lines(text)
    out: list[dict] = []
    for i, (a, b) in enumerate(rows):
        if re.search(r"<t[dhr]\b", text[a:b], re.I):
            continue
        g = IS_A.match(text, a, b)
        if g and len(g.group("t").split()) <= 5:
            out.append({"term": g.group("t"), "start": g.start("t"), "end": g.end("t"), "a": a, "b": b, "head": None})
        for m in TRIGGER.finditer(text, a, b):
            word = m.group(0).lower()
            rest = text[m.end():b]
            if word.startswith("denomina"):
                # "O período de funcionamento de estabelecimento industrial denomina-se período de laboração."
                t = re.match(r"([^\s,;.][^,;.]*?)\s*(?:[.;]|$|\s+e\s+\w+-se\b)", rest)
                if t and len(t.group(1).split()) <= 5:
                    out.append({"term": t.group(1), "start": m.end() + t.start(1), "end": m.end() + t.end(1), "a": a, "b": b, "head": None})
                continue
            if word.startswith("diz"):
                says(text, m.end(), a, b, out)
                continue
            if word.startswith("consider") or re.match(r"\s*:", rest):
                for ts, te, ia, ib in _list_items(text, rows, i + 1):
                    if ts is not None:
                        out.append({"term": text[ts:te], "start": ts, "end": te, "a": ia, "b": ib, "head": (a, b)})
                continue
            colon = re.match(r"\s*([^:;.]{2,80}?)\s*:\s*$", rest)
            if colon and len(colon.group(1).split()) <= 8:
                # "entende-se por bens de abastecimento:" — the list that follows is the definition.
                ts, te = m.end() + colon.start(1), m.end() + colon.end(1)
                end = b
                for _, _, _, ib in _list_items(text, rows, i + 1):
                    end = ib
                out.append({"term": text[ts:te], "start": ts, "end": te, "a": a, "b": end, "head": None})
                continue
            found = _inline_term(rest)
            if not found:
                continue
            ts, te = m.end() + found[0], m.end() + found[1]
            out.append({"term": text[ts:te], "start": ts, "end": te, "a": a, "b": b, "head": None})
            # More terms in the same sentence: "; por uso diário, o de vinte e quatro horas",
            # "e por prédio urbano qualquer edifício".
            stop = re.search(r"\.(?:\s|$)", text[te:b])
            limit = te + stop.start() if stop else b
            for more in re.finditer(r"(?:;|,)\s+(?:e\s+)?por\s+", text[te:limit]):
                at = te + more.end()
                again = _inline_term(text[at:limit])
                if again:
                    out.append({"term": text[at + again[0]:at + again[1]], "start": at + again[0], "end": at + again[1], "a": a, "b": b, "head": None})
    seen, unique = set(), []
    for d in out:
        if d["start"] not in seen:
            seen.add(d["start"])
            unique.append(d)
    return unique


# ---- time limits --------------------------------------------------------------------------------

NUMBERS = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8,
    "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14, "quatorze": 14, "quinze": 15,
    "dezasseis": 16, "dezassete": 17, "dezoito": 18, "dezanove": 19, "vinte": 20, "trinta": 30, "quarenta": 40,
    "cinquenta": 50, "sessenta": 60, "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100, "cento": 100,
    "duzentos": 200, "trezentos": 300, "quatrocentos": 400, "quinhentos": 500,
}
_W = "|".join(sorted(NUMBERS, key=len, reverse=True))
NUM = rf"(?:\d{{1,4}}|(?:{_W})(?:\s+e\s+(?:{_W}))*)"
QTY = rf"{NUM}(?:\s+(?:ou|a)\s+{NUM})?"
UNIT = r"(?P<unit>horas?|dias?|semanas?|m[eê]s(?:es)?|anos?)(?P<kind>\s+(?:úteis|útil|seguidos|consecutivos|de calendário))?"
MONTH_NAMES = "|".join(MONTHS_FULL)
PERIOD = re.compile(
    r"\b(?:"
    rf"dentro\s+d(?:e|o|os|a|as)\s+(?:prazo\s+(?:máximo\s+)?de\s+)?(?P<q1>{QTY})\s+{UNIT.replace('unit>', 'u1>').replace('kind>', 'k1>')}"
    rf"|prazo(?:\s+(?!de\b|a\b|até\b)[a-záéíóúâêôãõç]+){{0,3}}\s+(?:de|a|até)\s+(?P<q2>{QTY})\s+{UNIT.replace('unit>', 'u2>').replace('kind>', 'k2>')}"
    rf"|anteced[eê]ncia(?:\s+(?:mínima|máxima))?(?:\s+de|,\s+pelo\s+menos,\s+de)\s+(?P<q3>{QTY})\s+{UNIT.replace('unit>', 'u3>').replace('kind>', 'k3>')}"
    rf"|(?:n[oa]s|durante\s+os)\s+(?P<q4>{QTY})\s+{UNIT.replace('unit>', 'u4>').replace('kind>', 'k4>')}\s+(?:seguintes|subsequentes|posteriores|imediatos)"
    rf"|decorrid[oa]s\s+(?:pelo\s+menos\s+|mais\s+de\s+)?(?P<q5>{QTY})\s+{UNIT.replace('unit>', 'u5>').replace('kind>', 'k5>')}"
    # "O prazo ordinário da prescrição é de vinte anos" (CC 309.º).
    rf"|prazo(?:\s+[a-záéíóúâêôãõç]+){{1,6}}?\s+é\s+de\s+(?P<q6>{QTY})\s+{UNIT.replace('unit>', 'u6>').replace('kind>', 'k6>')}"
    # "mora igual ou superior a três meses", "mora superior a oito dias" (CC 1083.º).
    rf"|mora\s+(?:igual\s+ou\s+)?(?:superior|inferior)\s+a\s+(?P<q7>{QTY})\s+{UNIT.replace('unit>', 'u7>').replace('kind>', 'k7>')}"
    rf"|(?P<cal>até\s+(?:ao\s+(?:final|fim|termo|último\s+dia(?:\s+útil)?)\s+do\s+(?:mês|ano|trimestre)(?:\s+(?:de\s+(?:{MONTH_NAMES})|seguinte|subsequente|imediato|civil))?"
    rf"|ao\s+dia\s+\d{{1,2}}\s+(?:de\s+(?:{MONTH_NAMES})|do\s+(?:mês|\d+\.º\s+mês)(?:\s+(?:seguinte|subsequente|imediato))?)"
    rf"|\d{{1,2}}\s+de\s+(?:{MONTH_NAMES})\b))"
    r")",
    re.I,
)
UNITS = {"hora": "horas", "dia": "dias", "semana": "semanas", "mes": "meses", "ano": "anos"}
UNIT_ORDER = ["horas", "dias", "semanas", "meses", "anos", "data"]
UNIT_PT = {"horas": "horas", "dias": "dias", "semanas": "semanas", "meses": "meses", "anos": "anos", "data": "data do calendário"}


def number(words: str) -> int | None:
    """'30' -> 30, 'cento e oitenta' -> 180, 'vinte e quatro' -> 24; the first of '30 ou 15'."""
    first = re.split(r"\s+(?:ou|a)\s+(?=\S)", words.strip(), maxsplit=1)[0] if not words.strip().isdigit() else words.strip()
    if first.isdigit():
        return int(first)
    total = 0
    for w in re.split(r"\s+e\s+|\s+", first.lower()):
        if w not in NUMBERS:
            return None
        total += NUMBERS[w]
    return total or None


def time_limits(text: str) -> list[dict]:
    """Periods the text sets: {start, end, unit, value, qualifier}. unit is horas, dias, semanas,
    meses, anos, or data for a calendar day ("até ao final do mês de fevereiro")."""
    text = text or ""
    out = []
    for a, b in lines(text):
        if re.search(r"<t[dhr]\b", text[a:b], re.I):
            continue
        for m in PERIOD.finditer(text, a, b):
            if m.group("cal"):
                out.append({"start": m.start(), "end": m.end(), "unit": "data", "value": None, "qualifier": ""})
                continue
            k = next(i for i in range(1, 8) if m.group(f"q{i}"))
            unit = UNITS[re.sub(r"(es|s)$", "", fold(m.group(f"u{k}"))) if not fold(m.group(f"u{k}")) == "mes" else "mes"]
            out.append({
                "start": m.start(), "end": m.end(), "unit": unit,
                "value": number(m.group(f"q{k}")), "qualifier": (m.group(f"k{k}") or "").strip(),
                "amount": m.group(f"q{k}"),
            })
    return out


def period_label(hit: dict, text: str) -> str:
    """'30 dias', '8 dias úteis', '30 ou 15 dias'; a calendar limit in its own words."""
    if hit["unit"] == "data":
        return flat(text[hit["start"]:hit["end"]])
    shown = re.sub(NUM, lambda m: str(number(m.group(0)) or m.group(0)), hit["amount"], flags=re.I)
    unit = hit["unit"]
    if hit["value"] == 1 and shown == "1":
        unit = {"horas": "hora", "dias": "dia", "semanas": "semana", "meses": "mês", "anos": "ano"}[unit]
    return f"{shown} {unit}{' ' + hit['qualifier'] if hit['qualifier'] else ''}"


# ---- the corpus, read once -----------------------------------------------------------------------

def memo(c, name: str, fn):
    """Computed once per corpus and kept on it, so it goes when the corpus goes."""
    store = c.__dict__.setdefault("_lawyer", {})
    if name not in store:
        store[name] = fn(c)
    return store[name]


def in_force(c):
    """(code, article) for every article in force, in code order then document order."""
    for slug in c.slugs:
        for a in c.articles[c.by_slug[slug]["id"]]:
            if a["status"] == "in_force":
                yield slug, a


def short(c, pid: str) -> str:
    """'1083.º' for an article of the code itself, '2.º (diploma de aprovação)' otherwise."""
    p = c.provisions[pid]
    if p["kind"] != "artigo":
        return core.e(p["label"] or pid)
    note = c.body_note(pid)
    return core.e(core.fix_label(p["label"] or "").replace("Artigo ", "") + (f" ({note})" if note else ""))


def link(c, pid: str, base: str) -> str:
    """A link to the provision's page; a container (a section added by a law) links to its code's contents."""
    if c.article_of(pid):
        return c.url(pid, base)
    return f"{base}{c.inst(pid)['slug']}/index.html"


# ---- words ----------------------------------------------------------------------------------------

# Names of acts and codes that take the feminine article: "da Lei", "à Constituição".
FEMININE = re.compile(r"^(?:Lei|Portaria|Declaração|Resolução|Retificação|Rectificação|Deliberação|Constituição)\b", re.I)
CONTRACT = {"de": ("do", "da"), "por": ("pelo", "pela"), "a": ("ao", "à")}


def contract(prep: str, name: str) -> str:
    """'de' + 'Lei n.º 13/2019' -> 'da Lei n.º 13/2019'; 'a' + 'Código Civil' -> 'ao Código Civil'."""
    return f"{CONTRACT[prep][1 if FEMININE.match(name) else 0]} {name}"


# ---- amendments -----------------------------------------------------------------------------------

# Lei n.º 74/98, art. 2.º, n.º 2: an act that fixes no day takes effect on the 5th day after its
# publication. DRE records no effective date for some amendments; the presumed one is shown as
# presumed, with the rule, and never as DRE's. Only for acts published under that law and of
# the kinds it covers: a rectification or a court ruling has rules of its own.
LEI_74_98 = "1998-11-11"
PRESUMED_RULE = "5.º dia após a publicação, Lei n.º 74/98, art. 2.º, n.º 2"
PRESUMABLE = re.compile(r"^(?:Lei|Lei Orgânica|Decreto-Lei|Decreto|Decreto Regulamentar|Portaria)\s+n\.º")


def effect(a: dict) -> tuple[str | None, bool]:
    """(day the amendment takes effect, whether that day is presumed rather than DRE's)."""
    eff = iso_date(a["effective_date"])
    if eff:
        return eff, False
    pub = core.published(a["amending_title"])
    if pub and pub >= LEI_74_98 and PRESUMABLE.match(core.act_name(a["amending_title"])) \
            and a["action"] in ("alterado", "aditado", "revogado", "republicado", "renumerado"):
        return (date.fromisoformat(pub) + timedelta(days=5)).isoformat(), True
    return None, False


def dates_text(pub: str | None, eff: str | None, presumed: bool) -> list[str]:
    out = [f"publicado a {core.day(pub)}"] if pub else []
    if eff and presumed:
        out.append(f"efeitos presumidos a {core.day(eff)} ({PRESUMED_RULE}; o DRE não indica a data)")
    elif eff:
        out.append(f"efeitos a {core.day(eff)}")
    else:
        out.append("data de efeitos não indicada no DRE")
    return out


def timeline(c, article: dict, history: list[dict]) -> str:
    """The article's amendments, newest first, as items of the "Linha do tempo" list. The act that
    gave the wording shown (published on the "Redação" day) is marked; one that takes effect after
    the data's date says so, since DRE may already show its wording (CPC 549.º, Decreto-Lei
    n.º 222/2026, in effect on 10 Jun 2027)."""
    def newest(a: dict) -> tuple:
        eff, _ = effect(a)
        return (core.published(a["amending_title"]) or eff or "", eff or "", -a["seq"])

    items = []
    for a in sorted(history, key=newest, reverse=True):
        pub = core.published(a["amending_title"])
        eff, presumed = effect(a)
        name = core.act_name(a["amending_title"]) or "ato sem título no DRE"
        url = core.web(a["amending_url"])
        act = f'<a href="{core.e(url)}">{core.e(name)}</a>' if url else core.e(name)
        head = FEMININE.match(name)
        art = (a["amending_article"] or "").strip()
        if art:
            art = art[:1].lower() + art[1:]
            by = f'{core.e(contract("por", art))} {"da" if head else "do"} {act}'
        else:
            by = f'{"pela" if head else "pelo"} {act}'
        now = bool(pub and pub == article["version_date"])
        later = bool(eff and eff > c.as_of)
        when = f"{'presumidos ' if presumed else ''}a {core.day(eff)}" if eff else ""
        if now and later:
            flag = core.chip(f"redação mostrada · só produz efeitos {when}", "warn")
        elif now:
            flag = core.chip("redação atual", "ok")
        elif later:
            flag = core.chip(f"produz efeitos {when}", "warn")
        else:
            flag = ""
        cls = " later" if later else " now" if now else ""
        items.append(f'<li class="tl-i{cls}"><p class="tl-h"><b>{core.e(ACTION_PT.get(a["action"], a["action"].capitalize()))}</b> {by}{" " + flag if flag else ""}</p>'
                     f'<p class="tl-d">{core.e(" · ".join(dates_text(pub, eff, presumed)))}</p></li>')
    return "".join(items)



def events(c) -> list[dict]:
    """The amendment table grouped by (code, act, day of effect): what one act did to one code."""
    groups: dict[tuple, dict] = {}
    for pid, rows in c.amendments.items():
        if pid not in c.provisions:
            continue
        slug = c.inst(pid)["slug"]
        for r in rows:
            pub = core.published(r["amending_title"])
            eff, presumed = effect(r)
            when = eff or pub
            if not when:
                continue
            act = core.act_name(r["amending_title"]) or "Ato sem título no DRE"
            key = (slug, act, when)
            g = groups.setdefault(key, {"code": slug, "act": act, "published": pub, "effective": eff, "presumed": presumed, "when": when,
                                        "url": core.web(r["amending_url"]), "items": []})
            g["items"].append((pid, r["action"]))
    for g in groups.values():
        g["items"].sort(key=lambda x: (c.provisions[x[0]]["ord"], x[1]))
    return sorted(groups.values(), key=lambda g: (g["when"], g["published"] or "", g["act"], c.slugs.index(g["code"])), reverse=True)


def year_before(as_of: str) -> str:
    d = date.fromisoformat(as_of)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:  # 29 February
        return d.replace(year=d.year - 1, day=28).isoformat()


def items_html(c, items: list[tuple[str, str]], base: str, cap: int = 24) -> str:
    """'Alterados: 549.º, 812.º · Aditado: 837.º-A', each number a link."""
    by_action: dict[str, list[str]] = defaultdict(list)
    for pid, action in items:
        if pid not in by_action[action]:
            by_action[action].append(pid)
    parts = []
    for action, pids in by_action.items():
        name = (ACTION_MANY if len(pids) > 1 else ACTION_PT).get(action, action.capitalize())
        links = [f'<a href="{link(c, p, base)}">{short(c, p)}</a>' for p in pids]
        shown = ", ".join(links[:cap])
        if len(links) > cap:
            shown += f' <details class="lw-more"><summary>e mais {len(links) - cap}</summary>{", ".join(links[cap:])}</details>'
        parts.append(f"<div><span class=\"lw-act\">{core.e(name)}:</span> {shown}</div>")
    return "".join(parts)


def event_row(c, g: dict, base: str, as_of: str) -> str:
    act = f'<a href="{core.e(g["url"])}">{core.e(g["act"])}</a>' if g["url"] else core.e(g["act"])
    dates = dates_text(g["published"], g["effective"], g["presumed"])
    name = core.code_name(c.by_slug[g["code"]])
    return f"""<li class="lw-ev" data-row data-code="{core.e(g['code'])}">
  <p class="lw-ev-h"><span class="lw-code">{core.e(g['code'].upper())}</span> {act}</p>
  <p class="meta">{core.e(name)} · {core.e(" · ".join(dates))}</p>
  <div class="lw-items">{items_html(c, g['items'], base)}</div>
</li>"""


def by_month(c, groups: list[dict], base: str, as_of: str) -> str:
    months: dict[str, list[dict]] = defaultdict(list)
    for g in groups:
        months[g["when"][:7]].append(g)
    out = []
    for ym, gs in months.items():
        y, m = ym.split("-")
        rows = "".join(event_row(c, g, base, as_of) for g in gs)
        out.append(f'<section class="lw-month" data-group><h3>{MONTHS_FULL[int(m) - 1].capitalize()} de {y}</h3><ul class="plain lw-evs">{rows}</ul></section>')
    return "".join(out)


def plural(n: int, one: str, many: str) -> str:
    return f"{core.count(n)} {one if n == 1 else many}"


# The kinds of act in the pipeline's ids, for an act DRE does not consolidate (so not in the catalog).
ID_KINDS = {"dec-lei": "Decreto-Lei", "lei": "Lei", "lei-organica": "Lei Orgânica", "portaria": "Portaria",
            "decreto": "Decreto", "dec-reg": "Decreto Regulamentar"}


def act_from_id(instrument_id: str) -> str:
    """'pt/dec-lei/278/1987' -> 'Decreto-Lei n.º 278/1987'; anything else unchanged."""
    parts = instrument_id.split("/")
    if len(parts) == 4 and parts[1] in ID_KINDS:
        return f"{ID_KINDS[parts[1]]} n.º {parts[2].upper()}/{parts[3]}"
    return instrument_id


def catalog_act(c, instrument_id: str) -> dict | None:
    """The catalog entry of an act named by its id ('pt/dec-lei/278/1987'); the shared index reads
    the catalog's two-digit years ('278/87') too."""
    return acts(c).find(act_from_id(instrument_id))


def act_key(text: str | None) -> tuple[str, str] | None:
    """(kind, number with a four-digit year) of the first act named in `text`."""
    m = ACT_NAMED.search(text or "")
    if not m:
        return None
    kind = fold(m.group("kind"))
    tipo = next(t for k, t in KINDS if re.fullmatch(k, kind, re.I))
    return tipo, full_year(m.group("num")).lower()


def codes_acts(c) -> tuple[set, set]:
    """Acts the nine codes cite, and acts that amended them, as act_key()s."""
    cited = {act_key(r.get("target_instrument_text") or r["quote"]) for r in c.refs if r.get("ref_type") == "external"}
    amended = {act_key(core.act_name(a["amending_title"])) for rows in c.amendments.values() for a in rows}
    return cited - {None}, amended - {None}


def filter_box(c, codes: list[str], units: list[str] | None = None, search: str | None = None) -> str:
    """The filter controls; hidden until the script runs, so without it the page is the full list."""
    parts = []
    if search:
        parts.append(f'<label class="lw-q"><span class="sr">{core.e(search)}</span><input id="lw-q" type="search" placeholder="{core.e(search)}" autocomplete="off"></label>')
    if len(codes) > 1:
        opts = "".join(f'<option value="{core.e(s)}">{core.e(core.code_name(c.by_slug[s]))}</option>' for s in codes)
        parts.append(f'<label>Código <select id="lw-code"><option value="">todos</option>{opts}</select></label>')
    if units:
        opts = "".join(f'<option value="{u}">{UNIT_PT[u]}</option>' for u in units)
        parts.append(f'<label>Unidade <select id="lw-unit"><option value="">todas</option>{opts}</select></label>')
    parts.append('<span class="meta" id="lw-n" aria-live="polite"></span>')
    return f'<div class="row lw-filter" id="lw-filter" hidden>{"".join(parts)}</div>'


def feed_href(slug: str | None, base: str) -> str:
    return f"{base}feeds/{slug or 'todos'}.xml"


@F.page(order=40)
def write_changes(c, out) -> None:
    base = ""
    as_of = c.as_of
    since = year_before(as_of)
    groups = memo(c, "events", events)
    recent = [g for g in groups if since < g["when"] <= as_of]
    later = sorted((g for g in groups if g["when"] > as_of), key=lambda g: (g["when"], g["act"], c.slugs.index(g["code"])))
    codes = [s for s in c.slugs if any(g["code"] == s for g in recent + later)]
    n_recent = sum(len({p for p, _ in g["items"]}) for g in recent)
    acts_recent = len({g["act"] for g in recent})

    pend_html = pending_html(c, as_of)
    later_html = by_month(c, later, base, as_of) if later else '<p class="meta">Nenhuma alteração com efeitos futuros nos dados.</p>'
    recent_html = by_month(c, recent, base, as_of) if recent else '<p class="meta">Nenhuma alteração nos últimos 12 meses dos dados.</p>'
    feeds = " · ".join(f'<a href="{feed_href(s, base)}">{core.e(s.upper())}</a>' for s in c.slugs)
    body = f"""<div class="read wide lw">
  <h1>Alterações</h1>
  <p class="epi">O que mudou nos códigos entre {core.e(core.day(since))} e {core.e(core.day(as_of))}, e o que já está publicado para mudar.</p>
  <p class="meta">{core.count(n_recent)} disposições alteradas por {core.count(acts_recent)} diplomas nos últimos 12 meses, pela data em que produzem efeitos. Quando o DRE não a indica, mostra-se a data presumida ({core.e(PRESUMED_RULE)}), assinalada como tal. Dados de {core.e(core.day(as_of))}: o que foi publicado depois ainda não está aqui.</p>
  {follow_box(c, None, base)}
  {filter_box(c, codes)}
  <section class="lw-sec" data-group><h2>Agendado</h2>
  <p class="meta">Alterações publicadas com efeitos depois de {core.e(core.day(as_of))}.</p>
  {later_html}</section>
  <section class="lw-sec" data-group><h2>Últimos 12 meses</h2>
  {recent_html}</section>
  {pend_html}
  <p class="meta lw-feeds">Feeds por código: {feeds}</p>
</div>"""
    meta = f'<link rel="alternate" type="application/atom+xml" title="Alterações aos códigos" href="{feed_href(None, base)}">\n'
    (out / "alteracoes.html").write_text(core.frame("Alterações", body, base, here="alteracoes.html", meta=meta, kind="changes"), encoding="utf-8")
    write_feeds(c, out, groups)


def pending_html(c, as_of: str) -> str:
    """The full report's pending repeals: first those the codes cite or that amended them (a code
    may then point at a repealed act, or carry its words), the rest folded away."""
    pending = (c.full_report or {}).get("pending_repeals") or []
    if not pending:
        return ""
    cited, amended = memo(c, "codes_acts", codes_acts)
    mine, others = [], []
    for p in sorted(pending, key=lambda p: (p.get("takes_effect") or "", p.get("instrument") or "")):
        name = act_from_id(p.get("instrument") or "")
        key = act_key(name)
        row = catalog_act(c, p.get("instrument") or "")
        title = core.e(row["titulo"] if row and row.get("titulo") else name)
        if row:
            title = f'<a href="{core.e(acts(c).url(row))}">{title}</a>'
        why = [w for w, on in (("citado pelos códigos", key in cited), ("alterou os códigos", key in amended)) if on]
        tag = f' {core.chip(" · ".join(why), "warn")}' if why else ""
        html_row = (f"<tr><td>{core.e(core.day(p.get('takes_effect')))}</td><td>{title}{tag}<span class=\"sub\">{core.e(p.get('name') or '')}</span></td>"
                    f"<td>{plural(int(p.get('references') or 0), 'remissão', 'remissões')} em {plural(int(p.get('citing_articles') or 0), 'artigo', 'artigos')}</td></tr>")
        (mine if why else others).append(html_row)
    head = "<thead><tr><th>Efeitos</th><th>Diploma</th><th>Ainda citado (em todo o corpus)</th></tr></thead>"
    first = (f'<div class="tbl"><table>{head}<tbody>{"".join(mine)}</tbody></table></div>' if mine
             else '<p class="meta">Nenhum destes diplomas é citado pelos {len(c.slugs)} códigos nem os alterou.</p>')
    rest = (f'<details class="lw-others"><summary>Outros diplomas ({core.count(len(others))}), citados só por atos fora dos {len(c.slugs)} códigos</summary>'
            f'<div class="tbl"><table>{head}<tbody>{"".join(others)}</tbody></table></div></details>' if others else "")
    return f"""<section class="lw-sec"><h2>Revogações que ainda não produziram efeitos</h2>
  <p class="meta">Diplomas revogados com efeitos depois de {core.e(core.day(as_of))} que outros diplomas ainda citam, segundo o relatório sobre todo o corpus consolidado do DRE. Quando a revogação produzir efeitos, essas remissões passam a apontar para normas revogadas.</p>
  {first}{rest}
</section>"""


def follow_box(c, slug: str | None, base: str) -> str:
    what = f"as alterações {core.e(contract('a', core.code_name(c.by_slug[slug])))}" if slug else "as alterações aos códigos"
    return f"""<p class="lw-follow"><a class="btn" href="{feed_href(slug, base)}" type="application/atom+xml">Seguir</a>
  <span>Feed Atom com {what}. Copie o endereço do botão para um leitor de feeds (RSS/Atom; há-os para o telemóvel, para o browser e em programas de correio): cada alteração aparece lá, sem conta nem e-mail.</span></p>"""


@F.toc(order=40)
def toc_follow(c, inst) -> str:
    slug = inst["slug"]
    links = [f'<a href="../alteracoes.html#{core.e(slug)}">Alterações</a>']
    if any(d["code"] == slug for d in memo(c, "definitions", all_definitions)):
        links.append(f'<a href="../definicoes.html#{core.e(slug)}">Definições</a>')
    if any(h["code"] == slug for h in memo(c, "time_limits", all_time_limits)):
        links.append(f'<a href="../prazos/{core.e(slug)}.html">Prazos</a>')
    return f"""<div class="lw-toc meta"><p><a href="{feed_href(slug, "../")}" type="application/atom+xml">Seguir este código</a>: um feed Atom das alterações. Copie o endereço para um leitor de feeds (RSS/Atom); sem conta nem e-mail.</p>
  <p>{" · ".join(links)}</p></div>"""


# ---- feeds ----------------------------------------------------------------------------------------

def absolute(path: str) -> str:
    """A portal path ('cc/1083.html') as written in a feed: absolute under SITE_URL, else relative to the feed."""
    if SITE_URL:
        return SITE_URL.rstrip("/") + "/" + path
    return "../" + path


def write_feeds(c, out, groups: list[dict]) -> None:
    (out / "feeds").mkdir(exist_ok=True)
    for slug in [None, *c.slugs]:
        chosen = [g for g in groups if slug is None or g["code"] == slug]
        chosen.sort(key=lambda g: (g["published"] or g["when"], g["when"], g["act"], c.slugs.index(g["code"])), reverse=True)
        (out / "feeds" / f"{slug or 'todos'}.xml").write_text(atom(c, slug, chosen[:FEED_ENTRIES]), encoding="utf-8")


def stamp(day_: str) -> str:
    return f"{day_}T00:00:00Z"


def atom(c, slug: str | None, groups: list[dict]) -> str:
    x = core.e  # XML escaping of text and attributes
    name = core.code_name(c.by_slug[slug]) if slug else "os códigos"
    feed_id = f"urn:uuid:{uuid.uuid5(FEED_NS, slug or 'todos')}"
    updated = max((g["published"] or g["when"] for g in groups), default=c.as_of)
    entries = []
    for g in groups:
        n = len({p for p, _ in g["items"]})
        counts = Counter(a for _, a in g["items"])
        what = ", ".join(f"{(ACTION_MANY if k > 1 else ACTION_PT).get(a, a).lower()} {k}" for a, k in counts.most_common())
        title = f"{g['code'].upper()} · {g['act']}: {n} {'disposição' if n == 1 else 'disposições'} ({what})"
        items = items_html(c, g["items"], "", cap=10_000)
        items = re.sub(r'href="([^"]+)"', lambda m: f'href="{x(absolute(html.unescape(m.group(1))))}"', items)
        dates = dates_text(g["published"], g["effective"], g["presumed"])
        act = f'<a href="{x(g["url"])}">{x(g["act"])}</a>' if g["url"] else x(g["act"])
        content = f"<p>{act} · {x(' · '.join(dates))}</p>{items}"
        entry_id = f"urn:uuid:{uuid.uuid5(FEED_NS, '|'.join([g['code'], g['act'], g['when']]))}"
        alt = g["url"] or absolute(f"{g['code']}/index.html")
        entries.append(f"""  <entry>
    <id>{entry_id}</id>
    <title>{x(title)}</title>
    <updated>{stamp(g['published'] or g['when'])}</updated>
    <link rel="alternate" type="text/html" href="{x(alt)}"/>
    <category term="{x(g['code'])}"/>
    <content type="html">{x(content)}</content>
  </entry>""")
    self_href = absolute(f"feeds/{slug or 'todos'}.xml")
    page = absolute("alteracoes.html" + (f"#{slug}" if slug else ""))
    return f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="pt-PT">
  <id>{feed_id}</id>
  <title>{x(f"Alterações {contract('a', name)}" if slug else "Alterações aos códigos")} · portugalean</title>
  <subtitle>{x(f"Alterações registadas pelo DRE, as {FEED_ENTRIES} mais recentes por data de publicação. Dados de {core.day(c.as_of)}.")}</subtitle>
  <updated>{stamp(updated)}</updated>
  <author><name>portugalean</name><uri>{x(core.REPO)}</uri></author>
  <link rel="self" type="application/atom+xml" href="{x(self_href)}"/>
  <link rel="alternate" type="text/html" href="{x(page)}"/>
  <generator uri="{x(core.REPO)}">portugalean portal</generator>
{chr(10).join(entries)}
</feed>
"""


# ---- definitions page --------------------------------------------------------------------------------

def all_definitions(c) -> list[dict]:
    out = []
    for slug, a in in_force(c):
        text = a["text"] or ""
        for d in definitions(text):
            out.append(dict(d, code=slug, article=a, unit=unit_at(c, a, d["start"]), text=text))
    return out


@F.page(order=41)
def write_definitions(c, out) -> None:
    base = ""
    found = memo(c, "definitions", all_definitions)
    by_code: dict[str, list[dict]] = defaultdict(list)
    for d in found:
        by_code[d["code"]].append(d)
    sections = []
    for slug in c.slugs:
        ds = sorted(by_code.get(slug, []), key=lambda d: (fold(flat(d["term"])), c.provisions[d["article"]["id"]]["ord"]))
        if not ds:
            continue
        rows = []
        for d in ds:
            t = d["text"]
            head = f'<span class="lw-head">{core.e(flat(t[d["head"][0]:d["head"][1]]))}</span> ' if d["head"] else ""
            a_, b_ = sentence(t, d["a"], d["b"], d["start"], d["end"], limit=700)
            rows.append(f"""<li data-row data-code="{slug}"><p class="lw-term">{core.e(flat(d['term']))}</p>
  <p class="lw-sent">{head}{marked(t, a_, b_, d['start'], d['end'])}</p>
  <p class="meta"><a href="{c.url(d['unit'], base)}">{core.e(c.label(d['unit']))}</a></p></li>""")
        sections.append(f'<section class="lw-sec" id="{slug}" data-group><h2>{core.e(core.code_name(c.by_slug[slug]))} <span class="n">{len(ds)}</span></h2><ul class="plain lw-defs">{"".join(rows)}</ul></section>')
    codes = [s for s in c.slugs if by_code.get(s)]
    body = f"""<div class="read wide lw">
  <h1>Definições</h1>
  <p class="epi">Os termos que os códigos definem, com o artigo e a frase que os define.</p>
  <p class="meta">{core.count(len(found))} definições em artigos em vigor, encontradas por regras fixas sobre o texto: «entende-se por», «considera-se:» seguido de uma lista, «diz-se», «denomina-se», «X é o contrato pelo qual». As regras preferem deixar uma definição de fora a mostrar uma que não o é, por isso a lista não é completa. O âmbito de cada definição está na frase («para efeitos do presente Código», «deste capítulo»).</p>
  {filter_box(c, codes, search="Procurar um termo")}
  {"".join(sections)}
</div>"""
    (out / "definicoes.html").write_text(core.frame("Definições", body, base, kind="definitions"), encoding="utf-8")


# ---- time limits pages -------------------------------------------------------------------------------

def all_time_limits(c) -> list[dict]:
    """The codes' own articles only: an approving decree's transitional rules are not the code's."""
    out = []
    for slug, a in in_force(c):
        if a["body"] != c.by_slug[slug]["principal_body"]:
            continue
        text = a["text"] or ""
        for h in time_limits(text):
            out.append(dict(h, code=slug, article=a, unit_id=unit_at(c, a, h["start"]), text=text))
    return out


def notice(c, base: str) -> str:
    """Where the rules for counting a period are; linked when those articles are in the data."""
    def art(pid: str, text: str) -> str:
        return f'<a href="{c.url(pid, base)}">{text}</a>' if pid in c.provisions else text
    cc = art("pt/dec-lei/47344/1966#b1/art-279", "artigo 279.º")
    cc296 = art("pt/dec-lei/47344/1966#b1/art-296", "296.º")
    cpc = art("pt/lei/41/2013#b1/art-138", "artigos 138.º e seguintes do Código de Processo Civil")
    return (f'<p class="lw-notice">A contagem de cada prazo segue as regras gerais ({cc}, aplicável por força do {cc296}, do Código Civil; '
            f"no processo, {cpc}), e muitas vezes regras próprias do regime. Esta lista não calcula prazos nem é aconselhamento jurídico.</p>")


@F.page(order=42)
def write_time_limits(c, out) -> None:
    found = memo(c, "time_limits", all_time_limits)
    by_code: dict[str, list[dict]] = defaultdict(list)
    for h in found:
        by_code[h["code"]].append(h)
    (out / "prazos").mkdir(exist_ok=True)
    head_cells = "".join(f"<th>{UNIT_PT[u].capitalize() if u != 'data' else 'Data'}</th>" for u in UNIT_ORDER)
    table_rows = []
    for slug in c.slugs:
        hits = by_code.get(slug, [])
        if not hits:
            continue
        per = Counter(h["unit"] for h in hits)
        cells = "".join(f"<td>{core.count(per[u]) if per[u] else ''}</td>" for u in UNIT_ORDER)
        table_rows.append(f'<tr><th><a href="prazos/{slug}.html">{core.e(core.code_name(c.by_slug[slug]))}</a></th><td>{core.count(len(hits))}</td>{cells}</tr>')
        write_code_limits(c, out, slug, hits)
    body = f"""<div class="read wide lw">
  <h1>Prazos</h1>
  <p class="epi">Os prazos escritos no texto dos códigos: o período, a frase e o artigo.</p>
  {notice(c, "")}
  <p class="meta">{core.count(len(found))} prazos nos artigos em vigor dos códigos (não nos diplomas que os aprovam), encontrados por regras fixas: «no prazo de 30 dias», «o prazo … é de 20 anos», «dentro de 8 dias», «com a antecedência mínima de», «nos 15 dias seguintes», «decorridos 3 anos», «mora superior a 8 dias», «até ao final do mês de fevereiro». Um prazo escrito de outra forma fica de fora. Escolha um código:</p>
  <div class="tbl"><table class="lw-count"><thead><tr><th>Código</th><th>Total</th>{head_cells}</tr></thead><tbody>{"".join(table_rows)}</tbody></table></div>
</div>"""
    (out / "prazos.html").write_text(core.frame("Prazos", body, "", kind="limits"), encoding="utf-8")


def write_code_limits(c, out, slug: str, hits: list[dict]) -> None:
    base = "../"
    units = [u for u in UNIT_ORDER if any(h["unit"] == u for h in hits)]
    rows = []
    for h in hits:
        t = h["text"]
        line = next(((a, b) for a, b in lines(t) if a <= h["start"] < b), (0, len(t)))
        a_, b_ = sentence(t, line[0], line[1], h["start"], h["end"])
        rows.append(f"""<tr data-row data-code="{slug}" data-unit="{h['unit']}">
  <td class="lw-p">{core.e(period_label(h, t))}</td>
  <td class="q">{marked(t, a_, b_, h['start'], h['end'])}<span class="sub"><a href="{c.url(h['unit_id'], base)}">{core.e(c.label(h['unit_id'], with_code=False))}</a></span></td>
</tr>""")
    others = " · ".join(f'<a href="{s}.html">{core.e(s.upper())}</a>' if s != slug else f"<b>{core.e(s.upper())}</b>" for s in c.slugs if s in {h["code"] for h in memo(c, "time_limits", all_time_limits)})
    name = core.code_name(c.by_slug[slug])
    body = f"""<div class="read wide lw">
  <p class="trail"><a href="../prazos.html">Prazos</a></p>
  <h1>Prazos · {core.e(name)}</h1>
  {notice(c, base)}
  <p class="meta">{core.count(len(hits))} prazos, pela ordem dos artigos. Outros códigos: {others}</p>
  {filter_box(c, [slug], units=units, search="Procurar nas frases")}
  <div class="tbl"><table class="lw-limits"><thead><tr><th>Período</th><th>Frase e artigo</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
</div>"""
    (out / "prazos" / f"{slug}.html").write_text(core.frame(f"Prazos · {name}", body, base, kind="limits"), encoding="utf-8")


# ---- see also --------------------------------------------------------------------------------------

def citation_graph(c) -> tuple[dict[str, set], dict[str, set]]:
    """Article -> articles it cites, and article -> articles citing it (settled citations only)."""
    cites: dict[str, set] = defaultdict(set)
    cited: dict[str, set] = defaultdict(set)
    for ref in c.refs:
        if ref["status"] not in ("resolved", "resolved_revoked", "resolved_suspended"):
            continue
        src, dst = ref["source_article_id"], c.article_of(ref["target_id"])
        if dst and src and dst != src:
            cites[src].add(dst)
            cited[dst].add(src)
    return cites, cited


# A shared article with at most this many links (citers, or articles cited) is specific enough
# to suggest a neighbour on its own.
SMALL = 6


def related(c, aid: str, limit: int = 6) -> list[tuple[str, int, list[str]]]:
    """Articles that cite the same articles as this one (bibliographic coupling) or are cited by
    the same articles (co-citation), without a direct link to it. Each shared article weighs
    1/log(its degree), so a hub that half the code cites says little (Adamic and Adar)."""
    cites, cited = memo(c, "graph", citation_graph)
    mine_out, mine_in = cites.get(aid, set()), cited.get(aid, set())
    direct = mine_out | mine_in | {aid}
    score: dict[str, float] = defaultdict(float)
    via: dict[str, list[str]] = defaultdict(list)
    for t in mine_out:
        others = cited[t]
        if len(others) < 2:
            continue
        w = 1 / math.log(len(others) + 1)
        for b in others:
            if b not in direct:
                score[b] += w
                via[b].append(t)
    for s in mine_in:
        others = cites[s]
        if len(others) < 2:
            continue
        w = 1 / math.log(len(others) + 1)
        for b in others:
            if b not in direct:
                score[b] += w
                via[b].append(s)
    # Two shared articles are a pattern. One is a coincidence when it is cited (or cites)
    # widely; when it has few links, as CC 1084.º for the articles on ending a lease, it is not.
    def kept(b: str) -> bool:
        shared = set(via[b])
        return len(shared) >= 2 or min(len(cited[v]) if v in mine_out else len(cites[v]) for v in shared) <= SMALL

    ranked = sorted((b for b in score if kept(b)), key=lambda b: (-score[b], c.provisions[b]["instrument_id"], c.provisions[b]["ord"]))
    return [(b, len(set(via[b])), sorted(set(via[b]), key=lambda p: (c.provisions[p]["instrument_id"], c.provisions[p]["ord"]))) for b in ranked[:limit]]


@F.article("sections", order=60)
def see_also(c, article, base) -> str:
    found = related(c, article["id"])
    if not found:
        return ""
    lis = []
    for b, n, via in found:
        p = c.provisions[b]
        epi = core.clean_epigrafe(p["epigrafe"])
        names = ", ".join(core.e(c.label(v)) for v in via[:2]) + (f" e mais {len(via) - 2}" if len(via) > 2 else "")
        gone = " " + core.chip(core.STATUS_PT.get(p["status"], p["status"]), "bad") if p["status"] != "in_force" else ""
        lis.append(f'<li><a href="{c.url(b, base)}">{core.e(c.label(b))}</a>{gone}{f" <span class=\"lw-epi\">{core.e(epi)}</span>" if epi else ""}'
                   f'<span class="meta lw-via">{n} em comum: {names}</span></li>')
    return f"""<section class="lw-also"><h2>Ver também</h2>
  <p class="meta">Artigos que citam e são citados pelos mesmos artigos que este, sem ligação direta a ele.</p>
  <ul class="plain">{"".join(lis)}</ul></section>"""
