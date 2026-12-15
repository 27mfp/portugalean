"""What an amending act did to a code, one page per act: the citations it left behind, then the
redline of each changed article with moved units marked.

Each page reads a file written by `ptlaw left-behind`, datasets/amendments/<act>.json
(schemas/amendment_check.schema.json). Every number and every word of law on the page is in
that file or in the database; nothing is typed here. A suggested new number is the pipeline's
guess from where the old text went, and the page says so.

The feature adds a section to alteracoes.html (written by the lawyer feature) by editing the
file after it is written, so it touches no other module; delete this file and the build is
what it was."""

from __future__ import annotations

import json
from pathlib import Path

import build as core
import features as F

AMENDMENTS: Path = Path(__file__).resolve().parents[2] / "datasets" / "amendments"  # tests point this elsewhere
FOLDER = "alteracoes"
LINK_MARK = '<p class="meta lw-feeds">'
WHAT = {"moved": "texto deslocado", "revoked": "norma revogada", "missing": "já não existe"}
REASON = {
    "relative_reference": "remissão relativa («número anterior»): acompanha a sua norma",
    "citing_written_after_act": "o texto que cita foi publicado no próprio dia do diploma ou depois",
    "citing_changed_later": "o artigo que cita foi alterado depois do diploma",
    "cited_changed_later": "o artigo citado foi alterado depois do diploma",
}
SCOPE = {"nine codes": "nos nove códigos", "whole corpus": "em todo o corpus consolidado"}

F.script("amendments.js", ("amendments",))


def load(folder: Path | None = None) -> list[dict]:
    folder = folder or AMENDMENTS
    if not folder.exists():
        return []
    out = []
    for p in sorted(folder.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        d["_file"] = p.stem
        out.append(d)
    return out


def n(count: int, one: str, many: str) -> str:
    return f"{core.count(count)} {one if count == 1 else many}"


def href(c, pid: str, base: str) -> str | None:
    return c.url(pid, base) if pid in c.provisions else None


def link(c, pid: str, text: str, base: str) -> str:
    target = href(c, pid, base)
    return f'<a href="{core.e(target)}">{core.e(text)}</a>' if target else core.e(text)


# ---- redline ----------------------------------------------------------------------------

def red(segs, side: str | None = None) -> str:
    """A word diff as html. side None: the redline; "old" or "new": one column of the side-by-side."""
    out = []
    for kind, old, new in segs:
        if kind == "eq":
            out.append(core.e(old))
        elif kind == "sp":
            shown, other = (old, new) if side == "old" else (new, old)
            out.append(f'<span class="ort" title="só ortografia; {"agora" if side != "new" else "antes"}: {core.e(other)}">{core.e(shown)}</span>')
        elif kind == "del" and side != "new":
            out.append(f"<del>{core.e(old)}</del>")
        elif kind == "ins" and side != "old":
            out.append(f"<ins>{core.e(new)}</ins>")
    return "".join(out)


def unit_label(u: dict | None) -> str:
    return (u or {}).get("label") or "corpo do artigo"


def unit_row(entry: dict) -> str:
    kind, old, new = entry["kind"], entry["old"], entry["new"]
    unit = new or old
    label = core.e(unit["label"] or "")
    classes = "u" + (" removed" if kind == "removed" else "") + (" rev" if entry["revoked_now"] else "")
    chips = []
    if kind == "moved":
        chips.append(f'<span class="mv">antes {core.e(unit_label(old))}</span>')
    elif kind == "added":
        chips.append(core.chip("revogado" if entry["revoked_now"] else "novo", "warn" if entry["revoked_now"] else "ok"))
        if entry.get("old_moved_to"):
            chips.append(f'<span class="mv">o antigo {core.e(unit_label(entry["old_moved_from"]))} passou a {core.e(unit_label(entry["old_moved_to"]))}</span>')
    elif kind == "removed":
        chips.append(core.chip("removido", "bad"))
    elif kind == "spelling":
        chips.append(core.chip("só ortografia", "soft"))
    if entry["revoked_now"] and kind != "added":
        chips.append(core.chip("revogado", "warn"))
    lbl = f'<span class="ul">{label}{"<span class=lbl2>" + " ".join(chips) + "</span>" if chips else ""}</span>'
    if kind == "added":
        body = f"<ins>{core.e(new['text'])}</ins>"
        return f'<div class="{classes}">{lbl}<span class="ut">{body}</span></div>'
    if kind == "removed":
        return f'<div class="{classes}">{lbl}<span class="ut"><del>{core.e(old["text"])}</del></span></div>'
    segs = entry.get("segs")
    if not segs:
        return f'<div class="{classes}">{lbl}<span class="ut">{core.e(new["text"])}</span></div>'
    split = (f'<span class="ut v-split"><span class="sp"><div><span class="c">Antes</span>{red(segs, "old") or "<span class=none>sem texto</span>"}</div>'
             f'<div><span class="c">Depois</span>{red(segs, "new") or "<span class=none>sem texto</span>"}</div></span></span>')
    return f'<div class="{classes}">{lbl}<span class="ut v-red">{red(segs)}</span>{split}</div>'


def article_card(c, a: dict, base: str) -> str:
    title = link(c, a["id"], a["label"], base)
    epi = a["epigrafe"] and core.e(a["epigrafe"])
    if a.get("epigrafe_segs"):
        epi = f'<span class="v-red">{red(a["epigrafe_segs"])}</span><span class="v-split">{red(a["epigrafe_segs"], "new")}</span>'
    notes = []
    if a["added"]:
        notes.append("artigo novo")
    if a["revoked_now"]:
        notes.append("artigo revogado")
    if a["other_acts_same_day"]:
        notes.append("o mesmo dia traz também: " + ", ".join(a["other_acts_same_day"]))
    rows, quiet = [], []

    def flush():
        if quiet:
            spelled = sum(1 for e in quiet if e["kind"] == "spelling")
            text = n(len(quiet), "unidade sem alteração", "unidades sem alteração") + (f" ({n(spelled, 'só com ortografia', 'só com ortografia')})" if spelled else "")
            rows.append(f'<details class="am-same"><summary>{core.e(text)}</summary>{"".join(unit_row(e) for e in quiet)}</details>')
            quiet.clear()

    for e in a["entries"]:
        if e["kind"] in ("same", "spelling"):
            quiet.append(e)
        else:
            flush()
            rows.append(unit_row(e))
    flush()
    cm = f'<p class="cm">{core.e("; ".join(notes))}</p>' if notes else ""
    return f'<div class="card"><h4>{title}</h4>{f"<p class=epi>{epi}</p>" if epi else ""}{cm}{"".join(rows)}</div>'


# ---- citations left behind --------------------------------------------------------------

def citation(c, x: dict, base: str) -> str:
    who, t, sug = x["citing"], x["target"], x["suggestion"]
    where = f'{link(c, who["article_id"], who["article"], base)}{", " + core.e(who["unit"]) if who["unit"] else ""} · {core.e(who["instrument"])}'
    quote = f'{core.e(who["before"])} <mark>{core.e(who["quote"])}</mark>{core.e(who["after"])}'
    target = link(c, t["article_id"], f'{t["unit"] or "artigo"} do {t["article"]}', base)
    rows = [f"<dt>Aponta para</dt><dd>{target}</dd>", f'<dt>O que aconteceu</dt><dd>{core.chip(WHAT[x["what_happened"]], "bad")}</dd>']
    if sug:
        rows.append(f'<dt>Sugestão</dt><dd class="sug">{core.e(sug["unit"])} do {core.e(sug["article"])} <small>sugestão automática — por verificar</small></dd>')
        rows.append(f'<dt>Texto agora</dt><dd>{core.e(sug["text"])}</dd>')
    elif t["text_before"]:
        rows.append(f'<dt>Texto antes</dt><dd>{core.e(t["text_before"])}</dd>')
    if who["version_qualifiers"]:
        words = ", ".join(f"«{core.e(w)}»" for w in dict.fromkeys(q.lower() for q in who["version_qualifiers"]))
        rows.append(f'<dt>Atenção</dt><dd>{core.chip("pode ser intencional", "warn")} a frase fala de uma versão do texto ({words}); a palavra é só um sinal, não uma leitura.</dd>')
    return f'<div class="cite"><p class="where">{where}</p><blockquote>{quote}</blockquote><dl>{"".join(rows)}</dl></div>'


def code_section(c, d: dict, code: dict, base: str) -> str:
    s = code["summary"]
    inst = next((i for i in c.instruments.values() if i["slug"] == code["slug"]), None)
    name = core.code_name(inst) if inst else code["name"]
    parts = [n(s[k], one, many) for k, one, many in (
        ("units_moved", "unidade deslocada", "unidades deslocadas"), ("units_added", "nova", "novas"),
        ("units_rewritten", "reescrita", "reescritas"), ("units_removed", "removida", "removidas"),
        ("units_revoked_now", "revogada", "revogadas")) if s[k]]
    spell = f' {n(s["units_spelling_only"], "unidade muda só de ortografia", "unidades mudam só de ortografia")}.' if s["units_spelling_only"] else ""
    head = (f'<h2 id="{core.e(code["slug"])}">{core.e(name)}</h2>'
            f'<p class="summary">{core.e(d["act"] or "O diploma")} alterou {n(s["articles_changed"] + s["articles_added"], "artigo", "artigos")}: '
            f'{core.e(", ".join(parts))}.{core.e(spell)}</p>')
    reasons = ", ".join(f"{core.count(v)} ({core.e(REASON[k])})" for k, v in s["citations_not_checked_by_reason"].items() if k in REASON)
    sub = (f'<p class="sub-summary">{n(s["citations_into_changed"], "remissão", "remissões")} aos artigos alterados, procuradas {core.e(SCOPE[d["database"]["scope"]])}: '
           f'{n(s["citations_updated_by_act"], "escrita ou reescrita", "escritas ou reescritas")} pelo diploma, {core.count(s["citations_fine"])} sem problema, '
           f'<b>{n(s["citations_left_behind"], "deixada", "deixadas")} para trás</b>, {n(s["citations_not_checked"], "não verificada", "não verificadas")}'
           f'{": " + reasons if reasons else ""}.</p>')
    behind = [x for x in code["citations"] if x["class"] == "left_behind"]
    imp = ""
    if behind:
        imp = (f'<div class="imp"><h2>Importante</h2><p class="intro">{n(len(behind), "remissão que o diploma não alterou e que aponta", "remissões que o diploma não alterou e que apontam")} para texto que mudou de número ou deixou de existir. '
               f'A sugestão é automática — por verificar.</p>{"".join(citation(c, x, base) for x in behind)}</div>')
    cards = "".join(article_card(c, a, base) for a in code["articles"] + code["articles_added"])
    other = ""
    if code["not_attributed"]:
        items = "".join(f"<li>{core.e(a['label'])}</li>" for a in code["not_attributed"])
        other = (f'<div class="other"><h2>Outras alterações nos mesmos dias</h2><p>Os dados do DRE entre {core.e(core.day(code["before"]))} e {core.e(core.day(code["after"]))} '
                 f'mostram também estes artigos alterados, sem nota que nomeie este diploma; não lhe foram atribuídos.</p><ul>{items}</ul></div>')
    return f'<section class="am-code">{head}{sub}{imp}<h3>Artigo a artigo</h3>{cards}{other}</section>'


def page(c, d: dict) -> str:
    base = "../"
    title = d["act"] or f'{d["codes"][0]["name"]}: {d["codes"][0]["before"]} a {d["codes"][0]["after"]}'
    act = f'<a href="{core.e(d["act_url"])}">{core.e(title)}</a>' if d["act_url"] else core.e(title)
    when = f" Publicado em {core.e(core.day(d['published']))}." if d["published"] else ""
    sections = "".join(code_section(c, d, code, base) for code in d["codes"])
    bar = ('<div class="bar" id="am-bar" hidden><span>Ver</span><span class="seg"><button type="button" data-set-view="red" aria-pressed="true">Alterações no texto</button>'
           '<button type="button" data-set-view="split" aria-pressed="false">Antes e depois</button></span>'
           '<button type="button" id="am-open-all" class="seg">Mostrar o que não mudou</button></div>')
    body = f"""<div class="read wide am">
  <p class="meta"><a href="../alteracoes.html">Alterações</a></p>
  <h1>{act}: o que mudou</h1>
  <p class="epi">O que este diploma fez ao texto dos códigos, e as remissões que ficaram a apontar para onde o texto já não está.{when}</p>
  <p class="meta">Texto consolidado do DRE no dia anterior e no dia da publicação, comparado por esta ferramenta sem intervenção humana; as remissões são as da base de dados de {core.e(core.day(d["database"]["as_of"]))}. Os limites estão em <a href="https://github.com/microchipgnu/portugalean/blob/main/docs/limitations.md">docs/limitations.md</a>.</p>
  {bar}
  {sections}
</div>"""
    return core.frame(f"{title}: o que mudou", body, base, here="alteracoes.html", kind="amendments")


def index_section(c, acts: list[dict]) -> str:
    items = []
    for d in sorted(acts, key=lambda d: (d["published"] or "", d["act"] or ""), reverse=True):
        behind = sum(code["summary"]["citations_left_behind"] for code in d["codes"])
        names = ", ".join(code["slug"].upper() for code in d["codes"])
        items.append(f'<li><a href="{FOLDER}/{core.e(d["_file"])}.html">{core.e(d["act"] or d["_file"])}</a> · {core.e(names)} · '
                     f'{n(behind, "remissão deixada para trás", "remissões deixadas para trás")}</li>')
    return (f'<section class="lw-sec"><h2>Remissões deixadas para trás</h2><p class="meta">Quando um diploma insere um número e o antigo passa a ter o seguinte, '
            f'as remissões que ele não reescreveu continuam a apontar para o número antigo. Uma página por diploma analisado, com o antes e o depois de cada artigo.</p>'
            f'<ul class="plain am-list">{"".join(items)}</ul></section>')


@F.page(order=45)
def write(c, out: Path) -> None:
    acts = load()
    if not acts:
        return
    folder = out / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    for d in acts:
        (folder / f"{d['_file']}.html").write_text(page(c, d), encoding="utf-8")
    changes = out / "alteracoes.html"
    html = changes.read_text(encoding="utf-8") if changes.exists() else ""
    # The acts would be unreachable from the index if the lawyer feature changed its markup: fail, do not skip.
    if html.count(LINK_MARK) != 1:
        raise RuntimeError(f"{changes} must contain {LINK_MARK!r} exactly once to link the amending acts (found {html.count(LINK_MARK)}); see lawyer.py")
    changes.write_text(html.replace(LINK_MARK, index_section(c, acts) + "\n  " + LINK_MARK, 1), encoding="utf-8")
