"""Tools a lawyer uses every day, all in the browser: full-text search of the codes, a
citation in Portuguese legal style for every article and unit, a working folder kept in the
visitor's own browser, and a command palette (Ctrl-K / ⌘K) on every page.

Everything here is computed from the database. The citation of an article or unit is built
from the labels the parser stored ("Artigo 72.º-A", "n.º 2", "alínea a)"), the code's name
and, for the approving decree and other annexes, the act itself; the search index is the
article text as the pages show it (`core.plain`), tokenised the same way the browser does.
Nothing a visitor types, saves or copies leaves the browser.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import build as core
import features as F

F.nav("pesquisa.html", "Pesquisar", order=5)
F.tool("pesquisa.html", "Pesquisar no texto", "Palavras ou «expressão exata» em todos os artigos dos códigos", 5, group="Ler")
F.tool("pasta.html", "Pasta", "Os artigos que guardou, com as suas notas, prontos a copiar para um parecer", 6, group="Ler")
# The folder store first: the citation buttons on article pages add to it.
F.script("dossier.js", ("article", "dossier"))
F.script("cite.js", ("article",))
F.script("search-text.js", ("search",))
F.script("palette.js", ("all",))

MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
# Acts named with a feminine noun take "da"/"pela"; the rest ("Decreto-Lei", "Código") "do"/"pelo".
FEMININE = ("Lei", "Constituição", "Portaria", "Resolução", "Declaração", "Deliberação")


# ---- citation in Portuguese legal style ----------------------------------------------------

def long_date(iso: str, with_year: bool = True) -> str:
    """'2019-02-12' -> '12 de fevereiro de 2019' (months in lower case, as the Diário writes since 2009)."""
    y, m, d = iso[:10].split("-")
    return f"{int(d)} de {MONTHS[int(m) - 1]}" + (f" de {y}" if with_year else "")


def act_designation(name: str, published_on: str | None) -> str:
    """'Lei n.º 13/2019' + '2019-02-12' -> 'Lei n.º 13/2019, de 12 de fevereiro'. When the number
    carries the year ('48/95') the date omits it; 'Decreto-Lei n.º 47344' needs it."""
    name = name.strip()
    if not published_on or not re.match(r"\d{4}-\d{2}-\d{2}", published_on):
        return name
    return f"{name}, de {long_date(published_on, with_year='/' not in name)}"


def of(name: str) -> str:
    """'Código Civil' -> 'do Código Civil'; 'Constituição da República Portuguesa' -> 'da …'."""
    return ("da " if name.split(" ")[0].split("-")[0] in FEMININE else "do ") + name


def by(name: str) -> str:
    return ("pela " if name.split(" ")[0].split("-")[0] in FEMININE else "pelo ") + name


def code_title(inst: dict) -> str:
    """The code as a lawyer names it in a citation."""
    return core.code_name(inst)


def instrument_act(inst: dict) -> str:
    """The act that holds the code: 'Decreto-Lei n.º 47344, de 25 de novembro de 1966'."""
    if not inst.get("numero"):
        return ""
    return act_designation(f"{inst['tipo_diploma']} n.º {inst['numero']}", inst.get("publication_date"))


def where_of(c, article_id: str) -> str:
    """'do Código Civil'; for an article of the approving decree, the decree itself ('do
    Decreto-Lei n.º 47344, de 25 de novembro de 1966'); for another annex, 'do anexo V do …'.
    The approving decree and the annexes number their articles from 1 too, so a citation that
    named only the code would point at the wrong article."""
    inst = c.inst(article_id)
    note = c.body_note(article_id)
    if not note:
        return of(code_title(inst))
    act = instrument_act(inst)
    if not act:
        return f"do {note} {of(code_title(inst))}"
    if note == "diploma de aprovação":
        return of(act)
    return f"do {note[:1].lower() + note[1:]} {of(act)}"


def article_words(c, article_id: str) -> str:
    """'artigo 1083.º', 'artigo 72.º-A' (DRE's label, with the ordinal sign it sometimes lacks)."""
    label = core.fix_label(c.provisions[article_id]["label"] or "")
    return label[:1].lower() + label[1:]


def unit_label(p: dict) -> str:
    """A unit's own label. A numbered item inside an alínea ('1)') is cited 'n.º 1)', the way
    the codes themselves cite it ('n.º 3) da alínea b) do n.º 1 do artigo …')."""
    label = p["label"] or ""
    if p["kind"] == "item" and not label.startswith("n.º"):
        label = f"n.º {label}"
    return label


def unit_words(c, unit_id: str) -> str:
    """'n.º 2, alínea a)' for a unit, from its label and the labels of the units above it."""
    chain = []
    p = c.provisions[unit_id]
    while p and p["kind"] != "artigo":
        chain.append(unit_label(p))
        p = c.provisions.get(p["parent_id"])
    return ", ".join(reversed(chain))


def wording(c, article_id: str) -> str:
    """'na redação dada pela Lei n.º 13/2019, de 12 de fevereiro' when the act that gave the
    article its present wording is known (the amendment published on the wording's date)."""
    article = c.provisions[article_id]
    if article["status"] != "in_force" or not article["version_date"]:
        return ""
    maker = next((a for a in c.amendments.get(article_id, []) if core.published(a["amending_title"]) == article["version_date"]), None)
    if not maker or (maker["effective_date"] or "") > c.as_of:
        return ""  # a wording that takes effect later is not "the wording" of today
    name = core.act_name(maker["amending_title"]).strip()
    if not re.match(r"^[A-ZÀ-Ý][\w\s-]* n\.º \S+$", name):
        return ""
    return "na redação dada " + by(act_designation(name, core.published(maker["amending_title"])))


def unit_wording(red: str) -> str:
    """The article's wording said of a unit: the act that last changed the article may not have
    touched this número, so the citation says whose wording it is ('dada ao artigo pela …')."""
    return red.replace("na redação dada ", "na redação dada ao artigo ", 1) if red else ""


def citation(c, provision_id: str, with_wording: bool = False) -> str:
    """'artigo 1083.º, n.º 2, alínea a), do Código Civil', optionally with the article's present
    wording ('…, na redação dada pela Lei n.º 13/2019, de 12 de fevereiro'; for a unit, '…, na
    redação dada ao artigo pela …')."""
    article = c.article_of(provision_id)
    head = article_words(c, article)
    tail = where_of(c, article)
    unit = provision_id != article
    text = f"{head}, {unit_words(c, provision_id)}, {tail}" if unit else f"{head} {tail}"
    red = wording(c, article) if with_wording else ""
    if red:
        text += ", " + (unit_wording(red) if unit else red)
    return text


def cite_data(c, article: dict) -> dict:
    """What the page's citation buttons need; the browser joins the parts as citation() does.
    Each unit carries only its own label: the units above it are the prefixes of its anchor
    ('n-2' for 'n-2-al-a'), which keeps the pages light."""
    aid = article["id"]
    inst = c.inst(aid)
    return {
        "id": aid,
        "code": inst["slug"],
        "key": core.article_key(inst, aid),
        "art": article_words(c, aid),
        "of": where_of(c, aid),
        "red": wording(c, aid),
        "epi": core.clean_epigrafe(article["epigrafe"]),
        "asOf": c.as_of,
        "units": {core.unit_anchor(u["id"], aid): unit_label(u) for u in c.units.get(aid, [])},
    }


@F.article("head", order=10)
def toolbar(c, article, base):
    data = cite_data(c, article)
    red = data["red"]
    wording_row = ""
    if red:
        wording_row = f'<label class="cite-red"><input type="checkbox" data-red> {core.e(red)}</label>'
    # Single quotes around the JSON: it is full of double quotes, which would each become &quot;.
    blob = html.escape(json.dumps(data, ensure_ascii=False, separators=(",", ":")), quote=False).replace("'", "&#39;")
    return f"""<dl class="props cite-props" data-cite='{blob}'>
  <dt>Citar</dt><dd><span class="cite-text">{core.e(citation(c, article["id"]))}</span> <button type="button" class="tbtn" data-copy="cite">Copiar</button>{wording_row}</dd>
  <dt>Endereço</dt><dd><code class="cite-id" title="Identificador estável do artigo">{core.e(article["id"])}</code> <button type="button" class="tbtn" data-copy="link">Copiar ligação</button></dd>
  <dt>Pasta</dt><dd><button type="button" class="tbtn" data-save aria-pressed="false">Guardar na pasta</button> <a class="tlink" href="{base}pasta.html">ver pasta</a></dd>
</dl>"""


# ---- full-text index -----------------------------------------------------------------------

# Accents, case and the spelling before the 1990 agreement are folded away on both sides, so
# "acção" finds "ação" and "efectivo" finds "efetivo": the nine codes mix both spellings (the
# Código Civil has "actos" 281 times and "atos" 224). The consonant goes only after a vowel
# and before the letter that made it silent; "pt" only in the stems where it was dropped,
# because "apto" and "rapto" keep it and would otherwise meet "ato" and "rato".
# search-text.js applies the same rules; tests compare the two.
SILENT = [
    (re.compile(r"([aeiou])c([ct])"), r"\1\2"),
    (re.compile(r"([aeiou])pc"), r"\1c"),
    (re.compile(r"(ado|exce|susce|rece|interce|perce)pt"), r"\1t"),
]
TOKEN = re.compile(r"[a-z0-9]+")


def norm(text: str) -> str:
    text = "".join(ch for ch in unicodedata.normalize("NFD", text) if not 0x300 <= ord(ch) <= 0x36F).lower()
    for pattern, repl in SILENT:
        text = pattern.sub(repl, text)
    return text


def tokens(text: str) -> set[str]:
    """Words of two letters or more: one-letter words and numbers are in nearly every article
    and phrases are checked against the text itself."""
    return {t for t in TOKEN.findall(norm(text)) if len(t) > 1}


def doc_text(c, article: dict) -> tuple[str, list]:
    """The article's words as the page shows them, and where each unit starts in them:
    [offset, anchor] each time the deepest unit around the text changes ('' between units).
    The text is cut at unit boundaries before the markup is taken out, so the offsets hold."""
    raw = article["text"] or ""
    units = [u for u in c.units.get(article["id"], []) if u["text_start"] is not None and u["text_end"] is not None]
    cuts = sorted({0, len(raw)} | {u["text_start"] for u in units} | {u["text_end"] for u in units})
    text, marks, current = "", [], ""
    for a, b in zip(cuts, cuts[1:]):
        around = [u for u in units if u["text_start"] <= a < u["text_end"]]
        deepest = max(around, key=lambda u: (u["level"], u["text_start"]), default=None)
        anchor = core.unit_anchor(deepest["id"], article["id"]) if deepest else ""
        if anchor != current:
            marks.append([len(text), anchor])
            current = anchor
        text += core.plain(raw[a:b])
    return text, marks


def write_text_index(c, out: Path) -> dict[str, int]:
    """data/text/<code>.json: every article (key, label, heading, status, principal body or
    not, text, unit marks) and an inverted index, word -> article positions as gaps. Loaded by
    the search page only for the codes searched."""
    folder = out / "data" / "text"
    folder.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for slug in c.slugs:
        inst = c.by_slug[slug]
        docs, postings = [], defaultdict(list)
        for i, a in enumerate(c.articles[inst["id"]]):
            text, marks = doc_text(c, a)
            note = c.body_note(a["id"])
            label = core.fix_label(a["label"] or "") + (f" ({note})" if note else "")
            epi = core.clean_epigrafe(a["epigrafe"])
            docs.append([core.article_key(inst, a["id"]), label, epi, a["status"], 1 if a["body"] == inst["principal_body"] else 0, text, marks])
            for t in tokens(epi + " " + text):
                postings[t].append(i)
        index = {}
        for t in sorted(postings):
            gaps, last = [], 0
            for i in postings[t]:
                gaps.append(i - last)
                last = i
            index[t] = gaps
        blob = json.dumps({"code": slug, "docs": docs, "index": index}, ensure_ascii=False, separators=(",", ":"))
        (folder / f"{slug}.json").write_text(blob, encoding="utf-8")
        sizes[slug] = len(blob.encode("utf-8"))
    return sizes


# ---- pages ---------------------------------------------------------------------------------

def search_page(c) -> str:
    options = '<option value="">Todos os códigos</option>' + "".join(f'<option value="{s}">{core.e(core.code_name(c.by_slug[s]))}</option>' for s in c.slugs)
    articles = sum(len(v) for v in c.articles.values())
    body = f"""<div class="read wide ft">
  <h1>Pesquisar no texto</h1>
  <p class="epi">Em {core.count(articles)} artigos de {len(c.slugs)} códigos. Palavras soltas encontram artigos com todas elas; entre aspas, a expressão exata.</p>
  <form id="ft" class="ft-form" role="search" action="pesquisa.html">
    <label class="sr" for="ft-q">Palavras a procurar</label>
    <input id="ft-q" name="q" type="search" autocomplete="off" spellcheck="false" placeholder='resolução "falta de pagamento da renda"'>
    <div class="ft-opts">
      <label class="sr" for="ft-code">Código</label>
      <select id="ft-code" name="c">{options}</select>
      <label class="ft-check"><input id="ft-vigor" name="v" type="checkbox" value="1"> Só em vigor</label>
    </div>
  </form>
  <p class="ft-help meta">Acentos e grafia antiga não contam: <i>acção</i> encontra <i>ação</i>. Plurais contam como o singular. Com asterisco, todas as palavras começadas assim: <code>arrend*</code>.</p>
  <p id="ft-status" class="ft-status meta" role="status" aria-live="polite"></p>
  <ol id="ft-results" class="ft-results"></ol>
  <p class="ft-morebox"><button id="ft-more" class="btn" type="button" hidden>Mostrar mais</button></p>
</div>"""
    return core.frame("Pesquisar no texto", body, "", here="pesquisa.html", kind="search")


def dossier_page(c) -> str:
    body = f"""<div class="read pasta" data-as-of="{core.e(c.as_of)}" data-as-of-text="{core.e(long_date(c.as_of))}">
  <h1>Pasta</h1>
  <p class="epi">Artigos, números e alíneas que guardou, com as suas notas. Ficam só neste navegador: nada é enviado.</p>
  <div class="pasta-acts" id="pasta-acts" hidden>
    <button type="button" class="btn dark" id="pasta-copy">Copiar tudo</button>
    <button type="button" class="btn" id="pasta-download">Descarregar .txt</button>
    <button type="button" class="btn" id="pasta-clear">Esvaziar</button>
  </div>
  <p id="pasta-status" class="meta" role="status" aria-live="polite"></p>
  <ol id="pasta-list" class="pasta-list"></ol>
  <div id="pasta-empty" class="pasta-empty" hidden>
    <p>A pasta está vazia.</p>
    <p class="meta">Num artigo, use <b>Guardar na pasta</b>; num número ou alínea, o sinal <b>§</b> à esquerda do texto.</p>
  </div>
</div>"""
    return core.frame("Pasta", body, "", here="pasta.html", kind="dossier")


def palette_data(c) -> dict:
    """The pages the palette can open: the top bar's, the home page's tools, and the fixed ones."""
    pages = [["index.html", "Início", "A página de entrada"]]
    for _, (href, label) in F.NAV:
        pages.append([href, re.sub(r"<[^>]+>", "", label), ""])
    pages += [["verificar.html", "Verificar documento", "As citações de um contrato ou parecer"], ["rever.html", "Rever remissões", "Remissões para normas inexistentes ou revogadas"]]
    if core.SITE["ask"]:
        pages.append(["perguntar.html", "Perguntar", ""])
    for _, (href, title, line) in F.TOOLS:
        pages.append([href, re.sub(r"<[^>]+>", "", title), re.sub(r"<[^>]+>", "", line)])
    seen, out = {}, []
    for href, title, line in pages:
        if href in seen:
            if line and not out[seen[href]][2]:
                out[seen[href]][2] = line
            continue
        seen[href] = len(out)
        out.append([href, title, line])
    return {"pages": out}


# Acts outside the nine codes that readers name by acronym or short name, which DRE's catalog
# does not spell that way (checked in the catalog: LGT is Decreto-Lei n.º 398/98, EBF Decreto-Lei
# n.º 215/89, RGIT approved by Lei n.º 15/2001). The rest come from the catalog's designations
# ("Novo Regime do Arrendamento Urbano - NRAU").
OUTSIDE_EXTRA = [
    ("LGT", "decreto-lei", "398/98", ["Lei Geral Tributária"]),
    ("EBF", "decreto-lei", "215/89", ["Estatuto dos Benefícios Fiscais"]),
    ("RGIT", "lei", "15/2001", ["Regime Geral das Infrações Tributárias", "Regime Geral das Infracções Tributárias"]),
    # One designation names both: "Códigos do Imposto Municipal sobre Imóveis - CIMI - e do …".
    ("CIMI", "decreto-lei", "287/2003", ["Código do Imposto Municipal sobre Imóveis"]),
    ("CIMT", "decreto-lei", "287/2003", ["Código do Imposto Municipal sobre as Transmissões Onerosas de Imóveis"]),
]
# A designation is a name readers type only when it is one: "Código dos Contratos Públicos",
# not "Aprova o Código das Associações Mutualistas".
NAME = re.compile(r"^(Código|Estatuto|Regime|Regulamento|Lei|Novo Regime) ")
OUTSIDE_TIPOS = {"lei": "Lei", "decreto-lei": "Decreto-Lei", "lei-organica": "Lei Orgânica", "decreto-regulamentar": "Decreto Regulamentar"}
ACRONYM = re.compile(r"(?:^| - )([A-Z][A-Z0-9]{2,7})(?= - |$)")


def outside_acts(c) -> list[list[str]]:
    """[label, query for Diplomas, names…] for acts outside the codes that a query may name by
    acronym or name. An acronym or name a code answers to (CC, CPC, "Código Civil") is left
    out, and so is an acronym that names several acts (CRC: Registo Civil and Comercial), whose
    query is then the acronym itself."""
    taken = {tools_fold(a) for s in c.slugs for a in [*core.ALIASES.get(s, [s]), core.code_name(c.by_slug[s])]}
    found: dict[str, dict] = {}
    for row in c.catalog.values():
        if row.get("tipo") not in OUTSIDE_TIPOS or not row.get("numero") or not row.get("designacao"):
            continue
        for i, acr in enumerate(ACRONYM.findall(row["designacao"])):
            entry = found.setdefault(acr, {"acts": set(), "names": set()})
            entry["acts"].add(f"{OUTSIDE_TIPOS[row['tipo']]} n.º {row['numero']}")
            name = row["designacao"].split(" - ")[0].strip()
            if i == 0 and NAME.match(name):
                entry["names"].add(name)
    for acr, tipo, numero, names in OUTSIDE_EXTRA:
        entry = found.setdefault(acr, {"acts": set(), "names": set()})
        entry["acts"].add(f"{OUTSIDE_TIPOS[tipo]} n.º {numero}")
        entry["names"].update(names)
    out = []
    for acr in sorted(found):
        entry = found[acr]
        if tools_fold(acr) in taken:
            continue
        names = sorted(n for n in entry["names"] if tools_fold(n) not in taken)
        query = next(iter(entry["acts"])) if len(entry["acts"]) == 1 else acr
        out.append([acr, query, acr, *names])
    return out


def tools_fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not 0x300 <= ord(ch) <= 0x36F).lower().strip()


@F.page(order=40)
def write(c, out: Path) -> None:
    (out / "pesquisa.html").write_text(search_page(c), encoding="utf-8")
    (out / "pasta.html").write_text(dossier_page(c), encoding="utf-8")
    (out / "data").mkdir(exist_ok=True)
    (out / "data" / "palette.json").write_text(json.dumps(palette_data(c), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "data" / "outside.json").write_text(json.dumps({"acts": outside_acts(c)}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    write_text_index(c, out)
