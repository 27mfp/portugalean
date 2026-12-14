"""The citation graph: a map of the nine codes (`ligacoes.html`), a compact neighbourhood on
every article page, and the data the shared `PortalGraph` component (assets/graph.js) draws.

Only the articles of the codes themselves (their principal body) are nodes: the approving
decrees' "revoga…" articles would otherwise be the biggest hubs and say nothing about the law.
An edge is one or more citations from one article to another, in the direction of the citation.

The map's layout is computed here, at build time, so that it is the same for every visitor and
costs the browser nothing. It is deterministic (no randomness at all): each code is a disk;
inside it, articles start where their order in the code puts them along a Hilbert curve, so a
book or a chapter of the code is a patch of the disk; then a few rounds of forces pull articles
that cite each other closer and push apart the ones that overlap, while a spring keeps each one
near its place in the code. Repulsion only looks at neighbouring cells of a grid, so a round
costs about the number of nodes, not its square.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

import build as core
import features as F

F.nav("ligacoes.html", "Ligações", order=20)
F.tool("ligacoes.html", "Ligações", "O mapa das remissões entre os artigos dos códigos", 20, group="Ler")
# Only on the pages that draw a graph: articles, the map, and the subject pages (kinds of materias.py).
F.script("graph.js", ("article", "graph", "materia", "materias"))
F.script("ligacoes.js", ("graph",))

# Contract statuses (see the spec of PortalGraph in assets/graph.js).
EDGE_STATUS = {"resolved": "ok", "resolved_revoked": "revoked", "resolved_suspended": "revoked", "target_missing": "missing"}
WORST = {"ok": 0, "revoked": 1, "missing": 2}
# A suspended article cannot be applied today either: drawn like a repealed one.
NODE_STATUS = {"in_force": "in_force", "revoked": "revoked", "suspended": "revoked"}
STATUS_CODE = {"in_force": 0, "ok": 0, "revoked": 1, "missing": 2}

SPACING = 10.0     # world units between neighbouring articles in a code's disk
ROUNDS = 120       # force rounds inside each code
GAP = 120.0        # world units between two codes' disks


# ---- the graph ------------------------------------------------------------------------------

class Graph:
    """Articles of the codes' principal bodies that cite or are cited by another, and the edges."""

    def __init__(self, c):
        self.c = c
        self.edges: dict[tuple[str, str], list] = {}  # (source id, target id) -> [status, n]
        for ref in c.refs:
            status = EDGE_STATUS.get(ref["status"])
            if not status:
                continue
            source, target = ref["source_article_id"], c.article_of(ref["target_id"])
            if not target or target == source or not (self.principal(source) and self.principal(target)):
                continue
            edge = self.edges.setdefault((source, target), [status, 0])
            edge[1] += 1
            if WORST[status] > WORST[edge[0]]:
                edge[0] = status
        self.out: dict[str, list[str]] = defaultdict(list)
        self.inc: dict[str, list[str]] = defaultdict(list)
        for s, t in self.edges:
            self.out[s].append(t)
            self.inc[t].append(s)
        linked = set(self.out) | set(self.inc)
        # In code order, code by code: the layout and the data files follow it.
        self.nodes = [a["id"] for slug in c.slugs for a in c.articles[c.by_slug[slug]["id"]] if a["id"] in linked]

    def principal(self, article_id: str) -> bool:
        p = self.c.provisions.get(article_id)
        return bool(p) and p["kind"] == "artigo" and p["body"] == self.c.inst(article_id)["principal_body"]

    def slug(self, article_id: str) -> str:
        return self.c.inst(article_id)["slug"]

    def key(self, article_id: str) -> str:
        return core.article_key(self.c.inst(article_id), article_id)

    def gid(self, article_id: str) -> str:
        """The id pages and data use: 'cc/1083', 'cirs/78-C'."""
        return f"{self.slug(article_id)}/{self.key(article_id)}"

    def short(self, article_id: str) -> str:
        """'1083.º', '144.º-B'."""
        return core.fix_label(self.c.provisions[article_id]["label"] or "").removeprefix("Artigo ").strip()

    def label(self, article_id: str) -> str:
        return f"{self.slug(article_id).upper()} {self.short(article_id)}"

    def epigrafe(self, article_id: str) -> str:
        return core.clean_epigrafe(self.c.provisions[article_id]["epigrafe"])

    def status(self, article_id: str) -> str:
        return NODE_STATUS.get(self.c.provisions[article_id]["status"], "in_force")

    def degree(self, article_id: str) -> int:
        return len(self.out.get(article_id, ())) + len(self.inc.get(article_id, ()))

    def radius(self, article_id: str) -> float:
        """Hubs are bigger: by how many articles cite it, then by how many it cites."""
        weight = len(self.inc.get(article_id, ())) + 0.4 * len(self.out.get(article_id, ()))
        return round(min(1.6 + 0.95 * math.sqrt(weight), 10.0), 2)


# ---- layout ---------------------------------------------------------------------------------

def hilbert(order: int, d: int) -> tuple[int, int]:
    """The d-th cell of a Hilbert curve over a 2**order square: consecutive cells touch, and any
    run of cells is a compact patch."""
    x = y = 0
    s, t = 1, d
    while s < (1 << order):
        rx = 1 & (t // 2)
        ry = 1 & (t ^ rx)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        x += s * rx
        y += s * ry
        t //= 4
        s *= 2
    return x, y


def square_to_disk(u: float, v: float) -> tuple[float, float]:
    """[-1, 1]² onto the unit disk without folding (elliptical grid mapping)."""
    return u * math.sqrt(max(0.0, 1 - v * v / 2)), v * math.sqrt(max(0.0, 1 - u * u / 2))


def code_layout(ids: list[str], radii: dict[str, float], links: list[tuple[str, str]]) -> tuple[dict[str, list[float]], float]:
    """Positions of one code's articles around (0, 0), and the disk's radius."""
    n = len(ids)
    R = SPACING * math.sqrt(n / math.pi) * 1.15 + 6
    order = max(1, math.ceil(math.log2(math.sqrt(max(n, 1)))))
    cells = 4 ** order
    pos: dict[str, list[float]] = {}
    for i, a in enumerate(ids):
        # Spread the n articles evenly along the whole curve, centred in their cell.
        x, y = hilbert(order, int((i + 0.5) * cells / n))
        side = 1 << order
        u, v = (2 * (x + 0.5) / side - 1), (2 * (y + 0.5) / side - 1)
        dx, dy = square_to_disk(u, v)
        pos[a] = [dx * R, dy * R]
    anchor = {a: tuple(p) for a, p in pos.items()}
    if n < 2:
        return pos, R

    reach = SPACING * 1.15
    index = {a: i for i, a in enumerate(ids)}
    springs = [(index[s], index[t]) for s, t in links]
    P = [pos[a] for a in ids]
    A = [anchor[a] for a in ids]
    rad = [radii[a] for a in ids]
    for it in range(ROUNDS):
        heat = 1 - it / ROUNDS
        fx = [0.0] * n
        fy = [0.0] * n
        # Short-range repulsion through a grid of cells as wide as its reach.
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, (x, y) in enumerate(P):
            grid[(int(math.floor(x / reach)), int(math.floor(y / reach)))].append(i)
        for (cx, cy), members in grid.items():
            for ox, oy in ((0, 0), (1, 0), (0, 1), (1, 1), (1, -1)):
                other = members if (ox, oy) == (0, 0) else grid.get((cx + ox, cy + oy))
                if not other:
                    continue
                for ii, i in enumerate(members):
                    xi, yi = P[i]
                    for j in (other[ii + 1:] if other is members else other):
                        dx, dy = xi - P[j][0], yi - P[j][1]
                        d2 = dx * dx + dy * dy
                        want = max(reach, rad[i] + rad[j] + 2.5)
                        if d2 >= want * want:
                            continue
                        d = math.sqrt(d2) or 0.01
                        if d2 == 0:
                            dx, dy = (i - j) * 0.01, 0.01
                        push = (want - d) / d * 0.5
                        fx[i] += dx * push
                        fy[i] += dy * push
                        fx[j] -= dx * push
                        fy[j] -= dy * push
        # Citations pull; long ones pull less than in proportion, so a hub cited from all over
        # the code stays in its own chapter instead of collapsing into the middle.
        for i, j in springs:
            dx, dy = P[j][0] - P[i][0], P[j][1] - P[i][1]
            d = math.sqrt(dx * dx + dy * dy) or 0.01
            if d <= SPACING:
                continue
            pull = 0.07 * (d - SPACING) ** 0.75 / d
            fx[i] += dx * pull
            fy[i] += dy * pull
            fx[j] -= dx * pull
            fy[j] -= dy * pull
        cap = 0.6 + 5 * heat
        for i in range(n):
            x, y = P[i]
            fx[i] += (A[i][0] - x) * 0.009
            fy[i] += (A[i][1] - y) * 0.009
            step = math.hypot(fx[i], fy[i])
            if step > cap:
                fx[i] *= cap / step
                fy[i] *= cap / step
            x, y = x + fx[i], y + fy[i]
            r = math.hypot(x, y)
            if r > R - rad[i]:
                x, y = x * (R - rad[i]) / r, y * (R - rad[i]) / r
            P[i] = [x, y]
    return {a: P[i] for i, a in enumerate(ids)}, R


def place_codes(sizes: dict[str, float], cross: Counter) -> dict[str, tuple[float, float]]:
    """Centres for the codes' disks: codes that cite each other more sit closer; none overlap.
    Slightly wider than tall, like the screen most will read it on."""
    slugs = list(sizes)
    k = len(slugs)
    if k == 1:
        return {slugs[0]: (0.0, 0.0)}
    total = sum(sizes.values())
    P = {s: [math.cos(2 * math.pi * i / k) * total / 2, math.sin(2 * math.pi * i / k) * total / 2] for i, s in enumerate(slugs)}
    strongest = max(cross.values() or [1])
    for it in range(600):
        heat = 1 - it / 600
        F_ = {s: [-P[s][0] * 0.006, -P[s][1] * 0.07] for s in slugs}
        for a_i, a in enumerate(slugs):
            for b in slugs[a_i + 1:]:
                dx, dy = P[b][0] - P[a][0], P[b][1] - P[a][1]
                d = math.hypot(dx, dy) or 0.01
                w = math.sqrt((cross[(a, b)] + cross[(b, a)]) / strongest)
                need = sizes[a] + sizes[b] + GAP
                f = 0.12 * w * (d - need) / d if d > need else 0.0
                if d < need:
                    f = -0.5 * (need - d) / d
                F_[a][0] += dx * f
                F_[a][1] += dy * f
                F_[b][0] -= dx * f
                F_[b][1] -= dy * f
        for s in slugs:
            cap = 4 + 60 * heat
            m = math.hypot(*F_[s])
            if m > cap:
                F_[s] = [F_[s][0] * cap / m, F_[s][1] * cap / m]
            P[s][0] += F_[s][0]
            P[s][1] += F_[s][1]
    # A last pass with repulsion only, so that no two disks overlap whatever the pulls did.
    for _ in range(200):
        moved = False
        for a_i, a in enumerate(slugs):
            for b in slugs[a_i + 1:]:
                dx, dy = P[b][0] - P[a][0], P[b][1] - P[a][1]
                d = math.hypot(dx, dy) or 0.01
                # A code's name sits above its disk: more room when one is above the other.
                need = sizes[a] + sizes[b] + GAP * 0.9 + 45 * abs(dy) / d
                if d < need:
                    push = (need - d) / d / 2
                    P[a][0] -= dx * push
                    P[a][1] -= dy * push
                    P[b][0] += dx * push
                    P[b][1] += dy * push
                    moved = True
        if not moved:
            break
    return {s: (p[0], p[1]) for s, p in P.items()}


def regions(c, g: Graph, ids: list[str], pos: dict[str, list[float]]) -> list[tuple[str, float, float, int]]:
    """The code's first level of division that splits it in three or more parts (books of the
    Civil Code, chapters of the CIRS), each labelled where its articles sit."""
    chains = {a: core.breadcrumb(c, c.provisions[a]) for a in ids}
    for depth in range(4):
        groups: dict[str, list[str]] = defaultdict(list)
        for a, chain in chains.items():
            if len(chain) > depth:
                groups[chain[depth]["id"]].append(a)
        big = {pid: arts for pid, arts in groups.items() if len(arts) >= 12}
        if len(big) >= 3:
            out = []
            for pid, arts in big.items():
                p = c.provisions[pid]
                name = core.clean_epigrafe(p["epigrafe"]) or p["label"]
                x = sum(pos[a][0] for a in arts) / len(arts)
                y = sum(pos[a][1] for a in arts) / len(arts)
                out.append((name, x, y, len(arts)))
            return out
    return []


def layout(c, g: Graph) -> dict:
    """Every position the map needs, in world units."""
    by_code: dict[str, list[str]] = defaultdict(list)
    for a in g.nodes:
        by_code[g.slug(a)].append(a)
    radii = {a: g.radius(a) for a in g.nodes}
    pos: dict[str, list[float]] = {}
    disks: dict[str, float] = {}
    local: dict[str, dict] = {}
    for slug, ids in by_code.items():
        links = [(s, t) for (s, t) in g.edges if g.slug(s) == slug and g.slug(t) == slug]
        local[slug], disks[slug] = code_layout(ids, radii, links)
    cross = Counter((g.slug(s), g.slug(t)) for s, t in g.edges if g.slug(s) != g.slug(t))
    centres = place_codes(disks, cross)
    for slug, ids in by_code.items():
        cx, cy = centres[slug]
        for a in ids:
            pos[a] = [local[slug][a][0] + cx, local[slug][a][1] + cy]
    return {"pos": pos, "centres": centres, "disks": disks, "by_code": by_code, "cross": cross}


# ---- data files -----------------------------------------------------------------------------

def map_data(c, g: Graph, lay: dict) -> dict:
    """data/graph/map.json: compact arrays, read by assets/ligacoes.js.
    codes:   [slug, name, x, y, r, articles linked]
    nodes:   [code index, key, x, y, r, status (0 in force, 1 revoked), epígrafe]
    edges:   [source index, target index, status (0 ok, 1 revoked, 2 missing), citations]
    regions: [code index, name, x, y, articles]"""
    slugs = [s for s in c.slugs if s in lay["by_code"]]
    ci = {s: i for i, s in enumerate(slugs)}
    ni = {a: i for i, a in enumerate(g.nodes)}
    r1 = lambda v: round(v, 1)  # noqa: E731
    codes = [[s, core.code_name(c.by_slug[s]), r1(lay["centres"][s][0]), r1(lay["centres"][s][1]), r1(lay["disks"][s]), len(lay["by_code"][s])] for s in slugs]
    nodes = [[ci[g.slug(a)], g.key(a), r1(lay["pos"][a][0]), r1(lay["pos"][a][1]), g.radius(a), STATUS_CODE[g.status(a)], g.epigrafe(a)] for a in g.nodes]
    edges = [[ni[s], ni[t], STATUS_CODE[st], n] for (s, t), (st, n) in g.edges.items()]
    regs = []
    for s in slugs:
        ids = lay["by_code"][s]
        for name, x, y, n in regions(c, g, ids, lay["pos"]):
            regs.append([ci[s], name, r1(x), r1(y), n])
    return {"as_of": c.as_of, "codes": codes, "nodes": nodes, "edges": edges, "regions": regs}


def code_data(g: Graph, slug: str) -> dict:
    """data/graph/<code>.json: every edge with an end in this code and both ends' names, so an
    article page draws its neighbourhood from one small file.
    nodes: id -> [short label, epígrafe, status]; edges: [source id, target id, status, citations]"""
    edges, nodes = [], {}
    for (s, t), (st, n) in g.edges.items():
        if g.slug(s) == slug or g.slug(t) == slug:
            edges.append([g.gid(s), g.gid(t), st, n])
            for a in (s, t):
                nodes.setdefault(g.gid(a), [g.short(a), g.epigrafe(a), g.status(a)])
    return {"nodes": nodes, "edges": edges}


# ---- pages ----------------------------------------------------------------------------------

def graph(c) -> Graph:
    """One graph per corpus, kept on the corpus: article pages and the map page share it, and
    it goes when the corpus goes."""
    g = getattr(c, "_portal_graph", None)
    if g is None:
        g = c._portal_graph = Graph(c)
    return g


@F.article("sections", order=10)
def neighbourhood(c, article, base) -> str:
    g = graph(c)
    aid = article["id"]
    if aid not in g.out and aid not in g.inc:
        return ""
    gid = g.gid(aid)
    cites, cited = len(g.out.get(aid, ())), len(g.inc.get(aid, ()))
    words = []
    if cited:
        words.append(f"citado por {cited} {'artigo' if cited == 1 else 'artigos'}")
    if cites:
        words.append(f"remete para {cites} {'artigo' if cites == 1 else 'artigos'}")
    summary = ", ".join(words)
    return f"""<section class="gmini">
  <h2>Ligações</h2>
  <div class="pgraph-article" data-code="{core.e(g.slug(aid))}" data-id="{core.e(gid)}" role="group" aria-label="Grafo das ligações: {core.e(summary)}"><p class="meta">{core.e(summary[:1].upper() + summary[1:])}.</p></div>
  <p class="meta gmini-foot"><span>À esquerda, o que o cita; à direita, aquilo para que remete.</span> <a href="{base}ligacoes.html#{core.e(quote(gid, safe='/'))}">Ver no mapa</a></p>
</section>"""


@F.page(order=20)
def write(c, out: Path) -> None:
    g = graph(c)
    lay = layout(c, g)
    folder = out / "data" / "graph"
    folder.mkdir(parents=True, exist_ok=True)
    data = map_data(c, g, lay)
    (folder / "map.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for slug in lay["by_code"]:
        (folder / f"{slug}.json").write_text(json.dumps(code_data(g, slug), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "ligacoes.html").write_text(page(c, g, lay), encoding="utf-8")


def page(c, g: Graph, lay: dict) -> str:
    slugs = [s for s in c.slugs if s in lay["by_code"]]
    edges = len(g.edges)
    citations = sum(n for _, n in g.edges.values())
    across = sum(1 for s, t in g.edges if g.slug(s) != g.slug(t))
    revoked = sum(1 for st, _ in g.edges.values() if st == "revoked")
    missing = sum(1 for st, _ in g.edges.values() if st == "missing")
    options = "".join(f'<option value="{core.e(s)}">{core.e(core.code_name(c.by_slug[s]))}</option>' for s in slugs)

    # The same numbers as a table: what the picture says, for screen readers and for the record.
    cross = lay["cross"]
    rows = []
    for s in slugs:
        inner = sum(1 for a, b in g.edges if g.slug(a) == s and g.slug(b) == s)
        to = sorted(((n, t) for (f, t), n in cross.items() if f == s), reverse=True)
        outside = ", ".join(f"{core.e(t.upper())} {n}" for n, t in to) or "—"
        rows.append(f'<tr><th scope="row">{core.e(core.code_name(c.by_slug[s]))}</th><td class="num">{core.count(len(lay["by_code"][s]))}</td><td class="num">{core.count(inner)}</td><td>{outside}</td></tr>')
    table = f"""<details class="gtable">
  <summary>Os números do mapa, por código</summary>
  <div class="tbl"><table>
    <thead><tr><th>Código</th><th class="num">Artigos ligados</th><th class="num">Remissões internas</th><th>Para outros códigos</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table></div>
</details>"""

    body = f"""<div class="gpage">
  <div class="ghead">
    <h1>Ligações</h1>
    <p class="epi">Cada ponto é um artigo; cada linha, uma remissão de um artigo para outro. {core.count(len(g.nodes))} artigos ligados por {core.count(edges)} remissões ({core.count(citations)} citações), {core.count(across)} entre códigos diferentes, {core.count(revoked)} para normas revogadas e {core.count(missing)} para divisões que não existem.</p>
  </div>
  <form class="gbar" id="gbar" role="search" autocomplete="off">
    <div class="gfind">
      <label class="sr" for="gq">Ir para um artigo</label>
      <input id="gq" type="search" placeholder="Ir para: 1083 cc" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="gq-hits">
      <ol class="hits" id="gq-hits" role="listbox" hidden></ol>
    </div>
    <label class="sr" for="gcode">Código</label>
    <select id="gcode"><option value="">Todos os códigos</option>{options}</select>
    <label class="gtoggle"><input type="checkbox" id="gcross"> Só entre códigos</label>
    <label class="gtoggle"><input type="checkbox" id="gbad"> Só revogadas ou inexistentes</label>
  </form>
  <p class="meta" id="gmsg" aria-live="polite"></p>
  <div class="gstage" id="gstage">
    <canvas id="gmap" tabindex="0" role="img" aria-label="Mapa das remissões entre os artigos dos {len(slugs)} códigos. Use a caixa «Ir para» para abrir um artigo; com o mapa em foco, + e − aproximam, as setas deslocam."></canvas>
    <div class="gzoom" role="group" aria-label="Zoom">
      <button type="button" data-z="in" aria-label="Aproximar">+</button>
      <button type="button" data-z="out" aria-label="Afastar">−</button>
      <button type="button" data-z="fit" aria-label="Ver tudo">⤢</button>
    </div>
    <div class="gcard" id="gcard" hidden></div>
    <div class="gfocus" id="gfocus" hidden></div>
    <p class="gwait" id="gwait">A carregar o mapa…</p>
  </div>
  <div class="gside" id="gside" hidden></div>
  <p class="glegend">
    <span><i class="dot"></i>artigo: quanto maior, mais citado</span>
    <span><i class="ln"></i>remissão</span>
    <span><i class="ln x"></i>entre códigos</span>
    <span><i class="ln revoked"></i>remissão para norma revogada</span>
    <span><i class="ln missing"></i>para divisão que não existe</span>
    <span><i class="dot revoked"></i>artigo revogado</span>
  </p>
  <p class="meta gnote">Um clique num artigo mostra as suas ligações, com setas no sentido da remissão. Só entram os artigos dos códigos, não os dos diplomas que os aprovam, e só as remissões que o programa resolveu. Remissões para leis fora dos {len(c.slugs)} códigos ainda não estão aqui: o texto dessas leis ainda não está nos dados.</p>
  {table}
</div>"""
    return core.frame("Ligações", body, "", here="ligacoes.html", kind="graph")
