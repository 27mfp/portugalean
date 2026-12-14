"""Subject pages (matérias): the law of one subject gathered in one place, across the codes
and the acts outside them. A lawyer's first need: not one article, but the regime.

Each page reads a committed file, datasets/subjects/<slug>.json (schemas/subject.schema.json),
made by portal/subjects_seed.py from a definition a person wrote and corrected by lawyers. The
file names sections, ranges and articles of the codes and acts of DRE's catalog; everything
else on the page (the articles of a section, the state of an act, how many articles it cites
or amended, the citations between them, what changed) is read from the database and the
committed reports at build time, so the page follows the data and holds no stale number.

The page leads with the core the definition proposes, then the code sections, then what rules
found automatically; acts found only by words in their summaries are listed apart, folded.
Every entry says where it came from: the definition, a rule, or a lawyer's name and date."""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

import build as core
import features as F
import subjects_seed as seeding
from features.common import Acts

# Optional neighbours: without the contributions module the pages have no forms; without the
# acts module the state of an act comes from the whole-corpus report directly.
try:
    from features import contribute
except ImportError:
    contribute = None
try:
    from features import acts as acts_feature
except ImportError:
    acts_feature = None

SUBJECTS: Path = seeding.SUBJECTS  # tests point this elsewhere
MAX_NODES = 80  # a subject's graph stays readable at about this size
EDGE = {"resolved": "ok", "resolved_suspended": "ok", "resolved_revoked": "revoked", "target_missing": "missing"}
CORE_ROLES = ["regime geral", "procedimento", "regulamentação", "regime conexo", "regime transitório", "outro"]
PT_ROLE = {"citado": "citado nos artigos", "alteração": "alterou artigos"}
OUTSIDE = "Fora desta matéria"

F.nav("materias/index.html", "Matérias", order=10)
F.tool("materias/index.html", "Matérias", "O regime de um assunto: os artigos dos códigos e os diplomas avulsos, num só sítio", 10, group="Ler")


def load_subjects(folder: Path | None = None) -> list[dict]:
    folder = folder or SUBJECTS
    if not folder.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def plural(n: int, one: str, many: str) -> str:
    return f"{core.count(n)} {one if n == 1 else many}"


# ---- what an entry means in the database ---------------------------------------------------

class Regime:
    """One subject, resolved against the corpus."""

    def __init__(self, c, subject: dict):
        self.c, self.s = c, subject
        self.groups: list[dict] = []  # {"entry", "title", "articles", "found"}
        self.members: dict[str, str] = {}  # article id -> group title
        for entry in subject["code_sections"]:
            section = self._section(entry)
            arts = seeding.section_articles(c, section["id"]) if section else []
            self._group(entry, f"{self._code(entry)} · {entry['label']} · {entry['epigrafe']}", arts, bool(section))
        for entry in subject["code_ranges"]:
            arts = seeding.range_articles(c, entry["code"], entry["from"], entry["to"]) or []
            first = core.fix_label("Artigo " + entry["from"])
            where = first if entry["from"] == entry["to"] else first.replace("Artigo", "Artigos") + " a " + core.fix_label("Artigo " + entry["to"]).replace("Artigo ", "")
            self._group(entry, f"{self._code(entry)} · {where}", arts, bool(arts))
        self.singles: list[tuple[dict, dict | None]] = []
        for entry in subject["code_articles"]:
            a = self._article(entry)
            self.singles.append((entry, a))
            if a:
                self.members.setdefault(a["id"], "Outros artigos")
        self.evidence = seeding.evidence(c, list(self.members))

    def _code(self, entry: dict) -> str:
        inst = self.c.by_slug.get(entry["code"])
        return core.code_name(inst) if inst else entry["code"].upper()

    def _group(self, entry: dict, title: str, arts: list[dict], found: bool) -> None:
        self.groups.append({"entry": entry, "title": title, "articles": arts, "found": found})
        for a in arts:
            self.members.setdefault(a["id"], title)

    def _section(self, entry: dict) -> dict | None:
        p = self.c.provisions.get(entry["section"])
        if p:
            return p
        # The id changes only if DRE renumbers its fragments; the heading finds it again.
        try:
            return seeding.find_section(self.c, entry["code"], entry["epigrafe"])
        except SystemExit:
            return None

    def _article(self, entry: dict) -> dict | None:
        inst = self.c.by_slug.get(entry["code"])
        if not inst:
            return None
        p = self.c.provisions.get(f"{inst['id']}#b{inst['principal_body']}/art-{entry['article']}")
        return p if p and p["kind"] == "artigo" else None

    def core_acts(self) -> list[dict]:
        """The definition's acts and acts lawyers added, by role; the file's order within a role."""
        mine = [a for a in self.s["acts"] if a["provenance"]["source"] in ("definicao", "jurista") and a["role"] not in ("citado", "alteração", "norma do OE")]
        return sorted(mine, key=lambda a: CORE_ROLES.index(a["role"]) if a["role"] in CORE_ROLES else len(CORE_ROLES))

    def found_acts(self) -> list[dict]:
        core_ids = {a["id"] for a in self.core_acts()}
        return [a for a in self.s["acts"] if a["id"] not in core_ids]

    def entries(self) -> list[dict]:
        return [*self.s["code_sections"], *self.s["code_ranges"], *self.s["code_articles"], *self.s["acts"]]

    def by_source(self, source: str) -> int:
        return sum(1 for x in self.entries() if x["provenance"]["source"] == source)


def act_index(c):
    return acts_feature.index(c) if acts_feature else None


def act_state(c, row: dict | None) -> str:
    """Chips for an act's state: the acts feature's words when it is there, else the report's."""
    if not row:
        return '<span class="chip warn">não consolidado no DRE — confirme se está em vigor</span>'
    ix = act_index(c)
    if ix:
        return acts_feature.state_html(ix, row, "../")
    gone = {r["url"].rstrip("/").rsplit("/", 1)[-1] for r in (c.full_report or {}).get("repealed_acts_still_cited", []) if r.get("url")}
    if row["key"] in gone:
        return '<span class="chip bad">revogado, ainda citado</span>'
    return '<span class="chip ok">no catálogo consolidado do DRE</span>'


def act_href(c, row: dict) -> str:
    ix = act_index(c)
    return acts_feature.act_href(ix, row, "../") if ix else Acts.url(row)


# ---- pieces of the page --------------------------------------------------------------------

def rule_text(c, r: Regime, entry: dict) -> str:
    """The reason an entry is here, in words, with any count computed now from the database."""
    p = entry["provenance"]
    if p["source"] == "jurista":
        note = f" — {core.e(p['note'])}" if p.get("note") else ""
        return f'<span class="by-jurist">Confirmado por {core.e(p["by"])}, {core.e(core.day(p["date"]))}</span>{note}'
    if p["source"] == "definicao":
        return '<span class="by-def">Proposta na definição da matéria</span> — por confirmar por juristas'
    rule = p["rule"]
    ev = r.evidence.get(entry["id"], {})
    if rule == "epigrafe":
        words = next((x["words"] for x in r.s["seed"]["epigrafes"] if x["code"] == entry["code"]), [])
        why = f"artigo do {entry['code'].upper()} com {seeding.quoted(words)} na epígrafe"
    elif rule == "cited":
        n = len(ev.get("cited", []))
        why = f"citado por {plural(n, 'artigo', 'artigos')} desta matéria" if n else "já não citado pelos artigos desta matéria nestes dados"
    elif rule in ("amended", "budget"):
        n = len(ev.get("amended", []))
        head = "lei do Orçamento do Estado que alterou" if rule == "budget" else "alterou"
        why = f"{head} {plural(n, 'artigo', 'artigos')} desta matéria (notas de alteração do DRE)" if n else "nenhuma alteração sua a estes artigos nestes dados"
    else:
        why = f"o sumário no catálogo do DRE contém {seeding.quoted(entry.get('matched', []))}"
    return f'<span class="by-seed">Automático:</span> {core.e(why)}'


def entry_name(entry: dict) -> str:
    if entry["id"].startswith("sec:"):
        return f"{entry['label']} · {entry['epigrafe']} ({entry['code'].upper()})"
    if entry["id"].startswith("rng:"):
        return f"{entry['code'].upper()} {entry['from']}" + (f"–{entry['to']}" if entry["to"] != entry["from"] else "")
    if entry["id"].startswith("art:"):
        return f"{core.fix_label('Artigo ' + entry['article'])} · {entry['code'].upper()}"
    return entry.get("name") or entry["id"]


def entry_actions(c, subject: dict, entry: dict, confirm: bool = True) -> str:
    if not contribute:
        return ""
    links = []
    if confirm and entry["provenance"]["source"] != "jurista":
        links.append(f'<a href="{core.e(contribute.subject_link(c, subject, "subject_confirm", entry, entry_name(entry)))}" target="_blank" rel="noopener">confirmar</a>')
    links.append(f'<a href="{core.e(contribute.subject_link(c, subject, "subject_withdraw", entry, entry_name(entry)))}" target="_blank" rel="noopener">retirar</a>')
    return f'<span class="do">{" · ".join(links)}</span>'


def article_item(c, a: dict, base: str, extra: str = "") -> str:
    gone = " gone" if a["status"] != "in_force" else ""
    return f'<li class="art{gone}"><a href="{c.url(a["id"], base)}">{core.e(core.fix_label(a["label"]))}</a> <span>{core.e(core.clean_epigrafe(a["epigrafe"]))}</span>{extra}</li>'


def span_of(arts: list[dict]) -> str:
    """'52 artigos, 1064.º a 1113.º'."""
    if not arts:
        return "nenhum artigo"
    first, last = (core.fix_label(a["label"]).replace("Artigo ", "") for a in (arts[0], arts[-1]))
    return plural(len(arts), "artigo", "artigos") + (f", {first} a {last}" if len(arts) > 1 else f", {first}")


def act_row(c, r: Regime, entry: dict, base: str) -> str:
    row = c.catalog.get(entry.get("key") or "")
    name = core.e(entry["name"])
    link = f'<a class="act-name" href="{core.e(act_href(c, row))}">{name}</a>' if row else name
    summary_ = (row or {}).get("designacao") or ""
    role = PT_ROLE.get(entry["role"], entry["role"])
    ev = r.evidence.get(entry["id"], {})
    facts = []
    for key, one, many in (("cited", "Citado no artigo", "Citado nos artigos"), ("amended", "Alterou o artigo", "Alterou os artigos")):
        arts = [i for i in ev.get(key, []) if i in c.provisions]
        if arts:
            shown = ", ".join(f'<a href="{c.url(i, base)}">{core.e(short_label(c, i))}</a>' for i in arts[:8])
            more = f" e mais {len(arts) - 8}" if len(arts) > 8 else ""
            facts.append(f"{one if len(arts) == 1 else many} {shown}{more}")
    where = f'<p class="prov">{"; ".join(facts)}</p>' if facts else ""
    return f"""<li>
  <div class="act-line">{link} {act_state(c, row)} <span class="role">{core.e(role)}</span></div>
  {f'<p class="sum">{core.e(summary_)}</p>' if summary_ else ""}
  {where}
  <p class="prov">{rule_text(c, r, entry)} {entry_actions(c, r.s, entry)}</p>
</li>"""


def core_block(c, r: Regime, base: str) -> str:
    items = r.core_acts()
    body = f'<ul class="plain acts-list">{"".join(act_row(c, r, a, base) for a in items)}</ul>' if items else '<p class="meta empty">A definição desta matéria ainda não propõe diplomas.</p>'
    return f"""<section aria-labelledby="m-core"><h2 id="m-core">Núcleo <span class="n">{core.count(len(items))}</span></h2>
  <p class="meta">Os diplomas centrais do regime, propostos na definição da matéria e verificados no catálogo do DRE pelo número e pelo sumário.</p>
  {body}
</section>"""


def codes_block(c, r: Regime, base: str) -> str:
    parts = []
    for g in r.groups:
        entry = g["entry"]
        note = f'<p class="meta">{core.e(entry["note"])}</p>' if entry.get("note") else ""
        head = f"""<div class="ent-head"><h3>{core.e(g['title'])}</h3>{note}
  <p class="prov">{rule_text(c, r, entry)} {entry_actions(c, r.s, entry)}</p></div>"""
        if not g["found"]:
            parts.append(f'<div class="group">{head}<p class="meta">Não está nesta base de dados.</p></div>')
            continue
        items = "".join(article_item(c, a, base) for a in g["articles"])
        revoked = sum(1 for a in g["articles"] if a["status"] != "in_force")
        label = span_of(g["articles"]) + (f" · {core.count(revoked)} revogados" if revoked else "")
        # Long groups fold, so the rest of the page stays within reach.
        is_open = " open" if len(g["articles"]) <= 12 else ""
        parts.append(f'<div class="group">{head}<details class="arts"{is_open}><summary>{core.e(label)}</summary><ol class="toc">{items}</ol></details></div>')
    return f'<section aria-labelledby="m-codes"><h2 id="m-codes">Nos códigos <span class="n">{core.count(len(r.members))}</span></h2>{"".join(parts)}</section>'


def auto_block(c, r: Regime, base: str) -> str:
    out = []
    if r.singles:
        by_reason: dict[str, list] = defaultdict(list)
        for entry, a in r.singles:
            by_reason[rule_text(c, r, entry)].append((entry, a))
        blocks = []
        for reason, pairs in by_reason.items():
            rows = []
            for entry, a in pairs:
                acts_ = entry_actions(c, r.s, entry)
                rows.append(article_item(c, a, base, acts_) if a else f'<li class="art gone"><span>{core.e(entry_name(entry))}: não está nesta base de dados</span>{acts_}</li>')
            blocks.append(f'<p class="prov">{reason}</p><ol class="toc singles">{"".join(rows)}</ol>')
        out.append(f'<h3>Outros artigos</h3>{"".join(blocks)}')
    found = r.found_acts()
    cited = [a for a in found if a["role"] == "citado"]
    budget = [a for a in found if a["role"] == "norma do OE"]
    amending = [a for a in found if a["role"] == "alteração"]
    others = [a for a in found if a not in cited + budget + amending]

    def listing(items: list[dict]) -> str:
        return f'<ul class="plain acts-list">{"".join(act_row(c, r, a, base) for a in items)}</ul>'

    out.append("<h3>Diplomas citados por estes artigos</h3>")
    out.append(listing(cited) if cited else '<p class="meta empty">Nenhum: os artigos acima não citam outros diplomas pelo número ou pelo nome.</p>')
    out.append("<h3>Normas do Orçamento do Estado</h3>")
    out.append(listing(budget) if budget else '<p class="meta empty">Nenhuma encontrada: uma lei do Orçamento só aparece aqui quando alterou estes artigos. As suas normas avulsas aparecerão quando o texto dessas leis estiver carregado.</p>')
    if amending:
        out.append('<h3>Diplomas que alteraram estes artigos</h3><p class="meta">Contêm muitas vezes normas transitórias e normas avulsas do regime. Só os que o DRE consolida; os outros estão no histórico de cada artigo.</p>')
        out.append(listing(amending))
    if others:
        out.append("<h3>Outros</h3>" + listing(others))
    return f"""<section aria-labelledby="m-auto"><h2 id="m-auto">Encontrados automaticamente</h2>
  <p class="meta">Por regras que qualquer pessoa pode voltar a correr; cada entrada diz qual.</p>
  {"".join(out)}
</section>"""


def related_block(c, r: Regime) -> str:
    rel = r.s["related_by_title"]
    if not rel:
        return ""
    words, exclude = r.s["seed"]["keywords"], r.s["seed"]["exclude"]
    rows = []
    for entry in rel:
        row = c.catalog.get(entry["key"])
        link = f'<a class="act-name" href="{core.e(act_href(c, row))}">{core.e(entry["name"])}</a>' if row else core.e(entry["name"])
        summary_ = (row or {}).get("designacao") or ""
        confirm = f'<span class="do"><a href="{core.e(contribute.subject_link(c, r.s, "subject_confirm", entry, entry["name"]))}" target="_blank" rel="noopener">é desta matéria</a></span>' if contribute else ""
        rows.append(f"""<li><div class="act-line">{link} {act_state(c, row) if row else ""} <span class="role">{core.e(", ".join(entry["matched"]))}</span></div>
  {f'<p class="sum">{core.e(summary_)}</p>' if summary_ else ""}<p class="prov">{confirm}</p></li>""")
    left_out = f" Ficam de fora os que falam de {seeding.quoted(exclude).replace(' ou ', ' e ')}." if exclude else ""
    n = len(rel)
    return f"""<section aria-labelledby="m-rel"><h2 id="m-rel">Possivelmente relacionados (por título) <span class="n">{core.count(n)}</span></h2>
  <p class="meta">Diplomas cujo sumário no catálogo do DRE contém {core.e(seeding.quoted(words))}.{core.e(left_out)} A palavra não basta: podem não ser desta matéria, e não fazem parte do regime acima até um jurista os confirmar.</p>
  <details class="rel"><summary>Ver {"o" if n == 1 else "os"} {core.count(n)}</summary><ul class="plain acts-list">{"".join(rows)}</ul></details>
</section>"""


def node_id(c, article_id: str) -> str:
    inst = c.inst(article_id)
    return f"{inst['slug']}/{core.article_key(inst, article_id)}"


def short_label(c, article_id: str) -> str:
    inst = c.inst(article_id)
    label = core.fix_label(c.provisions[article_id]["label"] or "").replace("Artigo ", "")
    note = c.body_note(article_id)
    return f"{inst['slug'].upper()} {label}" + (" (aprov.)" if note else "")


def graph_data(c, r: Regime) -> tuple[dict, list[tuple[str, str, str]]]:
    """The subject's citations in the graph contract, trimmed to what reads: the subject's own
    articles that have a citation, the articles they link to directly, and the core acts; at
    most MAX_NODES, the most connected first. Also every citation crossing the subject's border,
    for the list beside it (the list is complete; the drawing is not)."""
    edges: dict[tuple[str, str], dict] = {}

    def add(src: str, dst: str, status: str):
        e = edges.setdefault((src, dst), {"source": src, "target": dst, "status": status, "n": 0})
        e["n"] += 1
        if status != "ok":
            e["status"] = status

    for aid in r.members:
        for ref in c.outgoing.get(aid, []):
            target = c.article_of(ref["target_id"])
            if ref["status"] in EDGE and target and target != aid:
                add(aid, target, EDGE[ref["status"]])
        for ref in c.citations_of(aid):
            src = ref["source_article_id"]
            if src not in r.members and src != aid:
                add(src, aid, EDGE[ref["status"]])

    degree: dict[str, int] = defaultdict(int)
    for (s, t), e in edges.items():
        degree[s] += e["n"]
        degree[t] += e["n"]

    # Core acts, and the subject's articles that cite them.
    ix = act_index(c)
    act_nodes, act_edges = [], []
    for entry in r.core_acts():
        row = c.catalog.get(entry.get("key") or "")
        ident = "act/" + entry["id"].split(":", 1)[1]
        state = ix.state(row) if (ix and row) else {}
        bad = bool(state.get("repealed")) or state.get("in_force") == 0
        act_nodes.append({"id": ident, "label": entry["name"], "sub": (row or {}).get("designacao") or "", "href": Acts.url(row) if row else "",
                          "kind": "act", "code": "", "status": "revoked" if bad else "outside", "group": "Núcleo"})
        for aid in r.evidence.get(entry["id"], {}).get("cited", []):
            act_edges.append({"source": aid, "target": ident, "status": "revoked" if bad else "ok", "n": 1})
            degree[aid] += 1

    # The subject's own linked articles first, up to two thirds of the room (all of it if the
    # outside has less), then the outside articles linked to them, most connected first.
    room = MAX_NODES - len(act_nodes)
    order = lambda a: (-degree[a], c.provisions[a]["instrument_id"], c.provisions[a]["ord"])  # noqa: E731
    linked = sorted((a for a in r.members if degree[a]), key=order)
    outside_all = {x for (s, t) in edges for x in (s, t) if x not in r.members}
    inner = linked[: max(room * 2 // 3, room - len(outside_all))]
    keep = set(inner)
    outside = sorted({x for (s, t) in edges for x in (s, t) if x not in r.members and (s in keep or t in keep)}, key=order)
    keep |= set(outside[: max(0, room - len(inner))])
    # An article whose every link was trimmed away would float alone: it goes too.
    touched = {x for (s, t) in edges if s in keep and t in keep for x in (s, t)} | {e["source"] for e in act_edges}
    keep &= touched

    def node(aid: str) -> dict:
        p = c.provisions[aid]
        return {"id": node_id(c, aid), "label": short_label(c, aid), "sub": core.clean_epigrafe(p["epigrafe"]),
                "href": c.url(aid, ""), "kind": "article", "code": c.inst(aid)["slug"],
                "status": "revoked" if p["status"] == "revoked" else "in_force", "group": r.members.get(aid, OUTSIDE)}

    nodes = [node(a) for a in sorted(keep, key=lambda a: (a not in r.members, c.provisions[a]["instrument_id"], c.provisions[a]["ord"]))]
    out_edges = [dict(e, source=node_id(c, e["source"]), target=node_id(c, e["target"])) for e in edges.values() if e["source"] in keep and e["target"] in keep]
    out_edges += [dict(e, source=node_id(c, e["source"])) for e in act_edges if e["source"] in keep]
    crossing = [(s, t, e["status"]) for (s, t), e in edges.items() if (s in r.members) != (t in r.members)]
    return {"nodes": nodes + act_nodes, "edges": out_edges}, crossing


def graph_block(c, r: Regime, slug: str, crossing: list[tuple[str, str, str]], drawn: int, base: str) -> str:
    out_ = [(s, t, st) for s, t, st in crossing if s in r.members]
    in_ = [(s, t, st) for s, t, st in crossing if t in r.members]

    def rows(pairs: list[tuple[str, str, str]]) -> str:
        # One line per citing article, its targets after the arrow: the list stays short.
        by_source: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for s, t, st in pairs:
            by_source[s].append((t, st))
        place = lambda a: (c.provisions[a]["instrument_id"], c.provisions[a]["ord"])  # noqa: E731
        items = []
        for s in sorted(by_source, key=place)[:60]:
            targets = []
            for t, st in sorted(by_source[s], key=lambda x: place(x[0])):
                flag = f' <span class="chip bad">{"revogado" if st == "revoked" else "não existe"}</span>' if st != "ok" else ""
                targets.append(f'<a href="{c.url(t, base)}">{core.e(short_label(c, t))}</a>{flag}')
            items.append(f'<li><a href="{c.url(s, base)}">{core.e(short_label(c, s))}</a> → {", ".join(targets)}</li>')
        more = len(by_source) - 60
        return "".join(items) + (f'<li class="meta">e mais {more}</li>' if more > 0 else "")

    listing = ""
    if out_:
        listing += f'<h3>Remetem para fora desta matéria <span class="n">{core.count(len(out_))}</span></h3><ul class="plain pairs">{rows(out_)}</ul>'
    if in_:
        listing += f'<h3>Citados de fora desta matéria <span class="n">{core.count(len(in_))}</span></h3><ul class="plain pairs">{rows(in_)}</ul>'
    if not listing:
        listing = '<p class="meta">Nenhuma remissão atravessa os limites desta matéria.</p>'
    drawing = ""
    # The graph component belongs to another feature; without it the list stands alone.
    if drawn and "graph.js" in F.scripts_for("materia"):
        drawing = f'<div class="pgraph" data-graph="materias/{core.e(slug)}.graph.json" data-height="440" aria-label="Mapa das remissões desta matéria"></div>'
        listing = f'<details class="pairs-box"><summary>Ver em lista</summary>{listing}</details>'
    n = len(c.slugs)
    return f"""<section aria-labelledby="m-graph"><h2 id="m-graph">Ligações</h2>
  <p class="meta">As remissões destes artigos entre si e com os outros artigos dos {n} códigos, e os diplomas do núcleo; o desenho mostra no máximo {MAX_NODES}, os mais ligados, e a lista mostra todas. Quem cita estes artigos fora dos {n} códigos só se saberá quando o texto desses diplomas estiver carregado.</p>
  {drawing}{listing}
</section>"""


def recent(c, r: Regime, months: int = 12) -> tuple[list[dict], list[dict]]:
    """Amendments to the subject's articles that took effect in the last months of the data,
    and those that take effect after it; one entry per amending act."""
    as_of = dt.date.fromisoformat(c.as_of)
    since = (as_of - dt.timedelta(days=round(months * 30.44))).isoformat()
    past: dict[str, dict] = {}
    future: dict[str, dict] = {}
    for aid in r.members:
        for a in c.amendments.get(aid, []):
            when = a["effective_date"] or core.published(a["amending_title"])
            if not when or when < since:
                continue
            bucket = future if when > c.as_of else past
            entry = bucket.setdefault(a["amending_title"] or "", {"title": a["amending_title"], "url": a["amending_url"], "when": when, "published": core.published(a["amending_title"]), "actions": set(), "articles": []})
            entry["when"] = max(entry["when"], when) if bucket is past else min(entry["when"], when)
            entry["actions"].add(a["action"])
            if aid not in entry["articles"]:
                entry["articles"].append(aid)
    order = lambda d: sorted(d.values(), key=lambda x: (x["when"], x["title"] or ""), reverse=d is past)  # noqa: E731
    return order(past), order(future)


def latest(c, r: Regime) -> dict | None:
    """The last amending act, by date of effect, of any of the subject's articles."""
    best: dict | None = None
    for aid in r.members:
        for a in c.amendments.get(aid, []):
            when = a["effective_date"] or core.published(a["amending_title"])
            if when and when <= c.as_of and (best is None or (when, a["amending_title"] or "") > (best["when"], best["title"] or "")):
                best = {"title": a["amending_title"], "url": a["amending_url"], "when": when, "published": core.published(a["amending_title"]), "actions": set(), "articles": []}
    if best:
        for aid in r.members:
            for a in c.amendments.get(aid, []):
                if a["amending_title"] == best["title"]:
                    best["actions"].add(a["action"])
                    if aid not in best["articles"]:
                        best["articles"].append(aid)
    return best


def changes_block(c, r: Regime, base: str) -> str:
    past, future = recent(c, r)

    def item(x: dict) -> str:
        name = core.e(core.act_name(x["title"]))
        link = f'<a href="{core.e(core.web(x["url"]))}">{name}</a>' if core.web(x["url"]) else name
        arts = sorted(x["articles"], key=lambda i: (c.provisions[i]["instrument_id"], c.provisions[i]["ord"]))
        shown = ", ".join(f'<a href="{c.url(i, base)}">{core.e(short_label(c, i))}</a>' for i in arts[:12]) + (f" e mais {len(arts) - 12}" if len(arts) > 12 else "")
        pub = f" · publicado a {core.e(core.day(x['published']))}" if x["published"] and x["published"] != x["when"] else ""
        return f'<li><b>{core.e(core.day(x["when"]))}</b> {link} <span class="sub">{core.e(", ".join(sorted(x["actions"])))}{pub}</span><span class="where">{shown}</span></li>'

    body = ""
    if future:
        body += f'<h3>Com efeitos depois de {core.e(core.day(c.as_of))}</h3><ul class="plain hist">{"".join(item(x) for x in future)}</ul>'
    if past:
        body += f'<h3>Nos últimos 12 meses</h3><ul class="plain hist">{"".join(item(x) for x in past)}</ul>'
    if not body:
        body = f'<p class="meta">Nenhuma alteração a estes artigos com efeitos nos 12 meses até {core.e(core.day(c.as_of))}.</p>'
        last = latest(c, r)
        if last:
            body += f'<h3>A mais recente</h3><ul class="plain hist">{item(last)}</ul>'
    return f'<section aria-labelledby="m-changes"><h2 id="m-changes">O que mudou</h2>{body}</section>'


def limits_block(c, r: Regime) -> str:
    n = len(c.slugs)
    return f"""<section aria-labelledby="m-limits"><h2 id="m-limits">O que esta página não cobre</h2>
  <ul class="bul">
    <li>O texto dos diplomas fora dos {n} códigos ainda não está carregado: deles há só o catálogo do DRE (número, título, sumário, endereço). Por isso esta página não mostra os artigos desses diplomas nem quem cita os artigos acima.</li>
    <li>Diplomas que o DRE não consolida: aparecem só quando os códigos os citam, marcados «não consolidado no DRE».</li>
    <li>Regulamentos municipais, convenções coletivas, jurisprudência e doutrina.</li>
    <li>Texto consolidado do DRE de {core.e(core.day(c.as_of))}, sem valor legal.</li>
  </ul>
</section>"""


def how_block(c, r: Regime) -> str:
    button = ""
    if contribute:
        button = f'<p><a class="btn" href="{core.e(contribute.subject_link(c, r.s, "subject_add_act"))}" target="_blank" rel="noopener">Sugerir diploma para esta matéria</a></p>\n  <p class="meta">É preciso uma conta GitHub. O site não envia nada: só fica registado o que submeter lá.</p>'
    return f"""<section aria-labelledby="m-how" class="how"><h2 id="m-how">Como melhorar esta matéria</h2>
  <p>Cada entrada diz porque está aqui. <span class="by-def">Proposta na definição</span>: escrita por uma pessoa em <code>{core.e(r.s['seed']['definition'])}</code> e verificada no catálogo e na base de dados, mas não por um jurista. <span class="by-seed">Automático</span>: encontrada por uma regra que qualquer pessoa pode voltar a correr (<code>portal/subjects_seed.py</code>). Um jurista que lê uma entrada pode <b>confirmá-la</b> ou <b>retirá-la</b>: o formulário do GitHub abre já preenchido e identifica a entrada; indique o nome com que quer ficar registado e em que se baseia. O responsável do projeto junta a leitura ao ficheiro da matéria e a entrada passa a dizer «Confirmado por» esse nome, com a data. Uma entrada retirada não volta quando a lista for gerada de novo.</p>
  {button}
</section>"""


def subject_page(c, subject: dict, r: Regime, crossing: list, drawn: int) -> str:
    base = "../"
    proposed, auto, jur = r.by_source("definicao"), r.by_source("seed"), r.by_source("jurista")
    status = f"{plural(proposed, 'entrada proposta', 'entradas propostas')} na definição da matéria e {plural(auto, 'encontrada', 'encontradas')} automaticamente, por confirmar por juristas"
    status += f"; {plural(jur, 'confirmada', 'confirmadas')} por juristas." if jur else "."
    body = f"""<article class="read materia">
  <p class="trail"><a href="index.html">Matérias</a></p>
  <h1>{core.e(subject['title'])}</h1>
  <p class="epi">{core.e(subject['scope'])}</p>
  <p class="note seedline">{core.e(status)} <a href="#m-how">Como funciona</a></p>
  {core_block(c, r, base)}
  {codes_block(c, r, base)}
  {auto_block(c, r, base)}
  {related_block(c, r)}
  {graph_block(c, r, subject['slug'], crossing, drawn, base)}
  {changes_block(c, r, base)}
  {limits_block(c, r)}
  {how_block(c, r)}
</article>"""
    desc = f'<meta name="description" content="{core.e(subject["title"])}: {core.e(subject["scope"])}">\n'
    return core.frame(f"{subject['title']} — Matérias", body, base, here="materias/index.html", meta=desc, kind="materia")


def index_page(c, items: list[tuple[dict, Regime]]) -> str:
    rows = []
    for s, r in items:
        stats = f"{plural(len(r.members), 'artigo', 'artigos')} · {plural(len(r.core_acts()), 'diploma', 'diplomas')} no núcleo · {plural(len(r.found_acts()), 'encontrado', 'encontrados')} automaticamente"
        jur = r.by_source("jurista")
        review = f"{jur} de {len(r.entries())} entradas confirmadas por juristas" if jur else "por confirmar por juristas"
        rows.append(f'<li><a href="{core.e(s["slug"])}.html"><b>{core.e(s["title"])}</b><span class="scope">{core.e(s["scope"])}</span><span class="meta">{core.e(stats)} · {core.e(review)}</span></a></li>')
    new = f'<p class="meta">Falta uma matéria? <a href="{core.e(contribute.subject_link(c, {}, "subject_new"))}" target="_blank" rel="noopener">Proponha-a</a>.</p>' if contribute else ""
    body = f"""<div class="read materias-index">
  <h1>Matérias</h1>
  <p class="epi">O regime de um assunto num só sítio: os diplomas centrais, os artigos dos códigos que o regulam e o que está à volta deles.</p>
  <p class="meta">Cada matéria parte de uma definição escrita por uma pessoa e verificada na base de dados, alargada por regras automáticas; tudo fica por confirmar por juristas, e cada entrada diz de onde veio.</p>
  <ul class="plain subjects">{"".join(rows) or '<li class="meta">Ainda nenhuma matéria.</li>'}</ul>
  {new}
</div>"""
    return core.frame("Matérias", body, "../", here="materias/index.html", kind="materias")


@F.page(order=40)
def write(c, out: Path) -> None:
    subjects = load_subjects()
    folder = out / "materias"
    data = out / "data" / "materias"
    folder.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    items = []
    for s in subjects:
        r = Regime(c, s)
        graph, crossing = graph_data(c, r)
        (data / f"{s['slug']}.graph.json").write_text(json.dumps(graph, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        (folder / f"{s['slug']}.html").write_text(subject_page(c, s, r, crossing, len(graph["nodes"])), encoding="utf-8")
        items.append((s, r))
    (folder / "index.html").write_text(index_page(c, items), encoding="utf-8")
