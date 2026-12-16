"""The citation graph built from the fixture: the map's data points at real articles, the layout
is deterministic and keeps each code in its disk, article pages carry their neighbourhood only
when they have one, and the browser component lays out a focus the way the page says (what
cites it on the left, what it cites on the right). Browser code is tested with node when it is
installed."""

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ptlaw import paths
from ptlaw.analysis.pipeline import extract_and_resolve
from tests.support import AS_OF, Workspace, quiet

PORTAL = Path(__file__).resolve().parent.parent / "portal"
sys.path.insert(0, str(PORTAL))
import build as portal  # noqa: E402
import features  # noqa: E402

features.load()
from features import graph  # noqa: E402


class PortalGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace().__enter__()
        cls.addClassCleanup(cls.ws.__exit__)
        extract_and_resolve(log=quiet)
        cls.out = Path(tempfile.mkdtemp(prefix="portal-graph-test-")) / "lei"
        cls.addClassCleanup(shutil.rmtree, cls.out.parent, True)
        cls.corpus = portal.build(paths.DB_PATH, AS_OF, cls.out)
        cls.map = json.loads((cls.out / "data/graph/map.json").read_text(encoding="utf-8"))

    def page(self, slug: str, key: str) -> str:
        return (self.out / slug / f"{key}.html").read_text(encoding="utf-8")

    def test_every_node_is_an_article_page_and_every_edge_joins_two_nodes(self):
        codes = [c[0] for c in self.map["codes"]]
        ids = set()
        for ci, key, x, y, r, status, _epi in self.map["nodes"]:
            self.assertTrue((self.out / codes[ci] / f"{key}.html").exists(), key)
            self.assertIn(status, (0, 1))
            self.assertTrue(all(math.isfinite(v) for v in (x, y, r)))
            ids.add((codes[ci], key))
        self.assertEqual(len(ids), len(self.map["nodes"]))
        for s, t, status, n in self.map["edges"]:
            self.assertNotEqual(s, t)
            self.assertLess(max(s, t), len(self.map["nodes"]))
            self.assertIn(status, (0, 1, 2))
            self.assertGreaterEqual(n, 1)

    def test_a_citation_of_a_repealed_unit_is_a_revoked_edge_in_its_direction(self):
        # Código Civil, art. 1937.º d): "... no n.º 3 do artigo 2192.º", repealed by Lei n.º 49/2018.
        data = json.loads((self.out / "data/graph/cc.json").read_text(encoding="utf-8"))
        self.assertIn(["cc/1937", "cc/2192", "revoked", 1], data["edges"])
        self.assertEqual(data["nodes"]["cc/2192"][0], "2192.º")

    def test_only_articles_of_the_codes_themselves_are_nodes(self):
        g = graph.graph(self.corpus)
        for a in g.nodes:
            self.assertTrue(g.principal(a), a)
        for s, t in g.edges:
            self.assertNotEqual(s, t)

    def test_the_layout_is_deterministic_and_keeps_codes_apart(self):
        g = graph.Graph(self.corpus)
        first, second = graph.layout(self.corpus, g), graph.layout(self.corpus, g)
        self.assertEqual(first["pos"], second["pos"])
        for slug, ids in first["by_code"].items():
            cx, cy = first["centres"][slug]
            for a in ids:
                x, y = first["pos"][a]
                self.assertLessEqual(math.hypot(x - cx, y - cy), first["disks"][slug] + 1e-6, a)
        slugs = list(first["centres"])
        for i, a in enumerate(slugs):
            for b in slugs[i + 1:]:
                d = math.dist(first["centres"][a], first["centres"][b])
                self.assertGreater(d, first["disks"][a] + first["disks"][b], (a, b))

    def test_the_hilbert_curve_moves_one_cell_at_a_time(self):
        cells = [graph.hilbert(3, d) for d in range(64)]
        self.assertEqual(len(set(cells)), 64)
        for (x1, y1), (x2, y2) in zip(cells, cells[1:]):
            self.assertEqual(abs(x1 - x2) + abs(y1 - y2), 1)
        for u, v in ((-1, -1), (1, 1), (1, -1), (0.3, -0.9)):
            x, y = graph.square_to_disk(u, v)
            self.assertLessEqual(math.hypot(x, y), 1 + 1e-9)

    def test_labels_keep_the_letter_of_an_added_article(self):
        self.assertEqual(portal.fix_label("Artigo 144-B").removeprefix("Artigo "), "144.º-B")

    def test_an_article_with_links_has_its_block_and_one_without_has_none(self):
        text = self.page("cc", "2192")
        block = text[text.index('<section class="gmini">'):]
        block = block[:block.index("</section>")]
        self.assertIn('data-id="cc/2192"', block)
        self.assertIn('href="../ligacoes.html#cc/2192"', block)
        self.assertIn("citado por 2 artigos", block)
        g = graph.graph(self.corpus)
        lonely = next(a for a in self.corpus.articles[self.corpus.by_slug["cc"]["id"]] if a["id"] not in g.out and a["id"] not in g.inc)
        inst = self.corpus.inst(lonely["id"])
        self.assertNotIn('class="gmini"', self.page("cc", portal.article_key(inst, lonely["id"])))

    def test_the_map_page_counts_what_the_data_holds(self):
        text = (self.out / "ligacoes.html").read_text(encoding="utf-8")
        self.assertIn(f"{len(self.map['nodes'])} artigos ligados por {len(self.map['edges'])} remissões", text)
        revoked = sum(1 for e in self.map["edges"] if e[2] == 1)
        missing = sum(1 for e in self.map["edges"] if e[2] == 2)
        self.assertIn(f"{revoked} para normas revogadas e {missing} para divisões que não existem", text)
        self.assertIn(f"fora dos {len(self.corpus.slugs)} códigos", text)
        self.assertIn('src="assets/ligacoes.js"', text)
        self.assertIn('href="ligacoes.html" aria-current="page"', text)
        # The component only where a graph is drawn: articles, the map, the subject pages.
        self.assertNotIn("graph.js", (self.out / "index.html").read_text(encoding="utf-8"))
        self.assertIn('src="../assets/graph.js"', self.page("cc", "2192"))
        self.assertIn("graph.js", features.scripts_for("materia"))
        self.assertTrue((self.out / "assets/graph.js").exists())
        self.assertIn(".pg-n", (self.out / "assets/style.css").read_text(encoding="utf-8"))

    def test_data_from_the_text_is_escaped_on_the_page(self):
        g = graph.graph(self.corpus)
        aid = g.nodes[0]
        article = dict(self.corpus.provisions[aid])
        html = graph.neighbourhood(self.corpus, article, "../")
        self.assertNotRegex(html, r"<(?!/?(section|h2|div|p|span|a)\b)")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_component_puts_citers_left_and_cited_right(self):
        data = {
            "nodes": [
                {"id": "cc/1083", "label": "CC 1083.º", "kind": "article", "code": "cc"},
                {"id": "cc/1084", "label": "CC 1084.º", "kind": "article", "code": "cc"},
                {"id": "cc/1085", "label": "CC 1085.º", "kind": "article", "code": "cc"},
                {"id": "cc/1072", "label": "CC 1072.º", "kind": "article", "code": "cc"},
                {"id": "cirs/144-B", "label": "CIRS 144.º-B", "kind": "article", "code": "cirs"},
                {"id": "act/x", "label": "Lei n.º 6/2006", "kind": "act", "href": "https://diariodarepublica.pt/x"},
            ],
            "edges": [
                {"source": "cc/1085", "target": "cc/1083", "status": "ok"},
                {"source": "cirs/144-B", "target": "cc/1083", "status": "revoked"},
                {"source": "cc/1083", "target": "cc/1072", "status": "ok"},
                {"source": "cc/1083", "target": "act/x", "status": "ok"},
                {"source": "cc/1083", "target": "cc/1084", "status": "ok"},
                {"source": "cc/1084", "target": "cc/1083", "status": "ok"},
            ],
        }
        file = {"nodes": {"cc/1": ["1.º", "", "in_force"], "cc/144-B": ["144.º-B", "Epígrafe", "revoked"]}, "edges": [["cc/1", "cc/144-B", "ok", 2]]}
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        globalThis.window = globalThis;
        (0, eval)(readFileSync({json.dumps(str(PORTAL / 'assets/graph.js'))}, 'utf8'));
        const data = {json.dumps(data, ensure_ascii=False)};
        const a = PortalGraph.layout(data, {{ width: 640, height: 360, focus: 'cc/1083' }});
        const b = PortalGraph.layout(data, {{ width: 640, height: 360, focus: 'cc/1083' }});
        const at = Object.fromEntries(a.nodes.map((n) => [n.id, n]));
        const hood = PortalGraph.neighbourhood({json.dumps(file, ensure_ascii=False)}, 'cc/144-B', 'cc');
        console.log(JSON.stringify({{
          same: JSON.stringify(a.nodes.map((n) => [n.x, n.y])) === JSON.stringify(b.nodes.map((n) => [n.x, n.y])),
          focus: [at['cc/1083'].x, at['cc/1083'].y],
          x: Object.fromEntries(a.nodes.map((n) => [n.id, n.x])),
          inside: a.nodes.every((n) => n.x >= 0 && n.x <= a.width && n.y >= 0 && n.y <= a.height),
          middle: [a.width / 2, a.height / 2],
          zoom: a.z, pixels: a.pixelHeight, view: a.view,
          labels: a.nodes.filter((n) => n.box).length,
          hood: hood.data.nodes.map((n) => [n.id, n.href, n.label]).sort(),
          edges: hood.data.edges,
        }}));
        """
        out = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        self.assertTrue(out["same"])
        self.assertTrue(out["inside"])
        self.assertEqual(out["focus"], out["middle"])
        middle = out["middle"][0]
        for citer in ("cc/1085", "cirs/144-B"):
            self.assertLess(out["x"][citer], middle, citer)
        for cited in ("cc/1072", "act/x"):
            self.assertGreater(out["x"][cited], middle, cited)
        # Six nodes are drawn larger, and the frame is cut to them.
        self.assertGreater(out["zoom"], 1)
        self.assertLessEqual(out["pixels"], 360)
        self.assertAlmostEqual(out["pixels"], out["view"]["h"] * out["zoom"], delta=1)
        self.assertEqual(out["labels"], 6)
        self.assertEqual(out["hood"], [["cc/1", "cc/1.html", "CC 1.º"], ["cc/144-B", "cc/144-B.html", "CC 144.º-B"]])
        self.assertEqual(out["edges"], [{"source": "cc/1", "target": "cc/144-B", "status": "ok", "n": 2}])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_large_subject_graph_is_clustered_and_its_labels_do_not_collide(self):
        # The shape of a Matérias graph: two groups of articles, neighbours outside the subject,
        # acts outside the codes; 150 articles, more than can all carry a label.
        nodes, edges = [], []
        for i in range(150):
            group = "Do processo de execução" if i < 90 else "Disposições gerais" if i < 120 else "Fora desta matéria"
            nodes.append({"id": f"cpc/{700 + i}", "label": f"CPC {700 + i}.º", "kind": "article", "code": "cpc", "group": group, "status": "in_force"})
            if i:
                edges.append({"source": f"cpc/{700 + i}", "target": f"cpc/{700 + (i * 7) % i}", "status": "ok"})
        for j in range(4):
            nodes.append({"id": f"act/{j}", "label": f"Lei n.º {j + 1}/2006", "kind": "act", "href": "https://diariodarepublica.pt/x", "status": "outside", "group": "Diplomas"})
            edges.append({"source": f"cpc/{710 + j}", "target": f"act/{j}", "status": "ok"})
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        globalThis.window = globalThis;
        (0, eval)(readFileSync({json.dumps(str(PORTAL / 'assets/graph.js'))}, 'utf8'));
        const L = PortalGraph.layout({json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False)}, {{ width: 680, height: 440 }});
        const boxes = L.nodes.filter((n) => n.box).map((n) => n.box).concat(L.groups);
        let overlaps = 0;
        for (let a = 0; a < boxes.length; a++) for (let b = a + 1; b < boxes.length; b++) {{
          const p = boxes[a], q = boxes[b];
          if (p.x < q.x + q.w - 0.5 && p.x + p.w > q.x + 0.5 && p.y < q.y + q.h - 0.5 && p.y + p.h > q.y + 0.5) overlaps++;
        }}
        const inner = L.nodes.filter((n) => n.group !== 'Fora desta matéria' && n.kind !== 'act');
        const cx = inner.reduce((s, n) => s + n.x, 0) / inner.length, cy = inner.reduce((s, n) => s + n.y, 0) / inner.length;
        const dist = (n) => Math.hypot(n.x - cx, n.y - cy);
        const outside = L.nodes.filter((n) => n.group === 'Fora desta matéria');
        console.log(JSON.stringify({{
          overlaps,
          labelled: L.nodes.filter((n) => n.box).length, unlabeled: L.unlabeled, total: L.nodes.length,
          groups: L.groups.map((g) => g.text).sort(),
          ring: Math.min(...outside.map(dist)) > inner.map(dist).sort((a, b) => a - b)[Math.floor(inner.length * 0.8)],
          actsRight: Math.min(...L.nodes.filter((n) => n.kind === 'act').map((n) => n.x)) > Math.max(...L.nodes.filter((n) => n.kind !== 'act').map((n) => n.x)),
          inside: L.nodes.every((n) => n.x >= 0 && n.x <= L.width && n.y >= 0 && n.y <= L.height),
        }}));
        """
        out = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        self.assertEqual(out["overlaps"], 0)
        self.assertLess(out["labelled"], out["total"])
        self.assertEqual(out["labelled"] + out["unlabeled"], out["total"])
        self.assertEqual(out["groups"], ["Diplomas", "Disposições gerais", "Do processo de execução"])
        self.assertTrue(out["ring"])
        self.assertTrue(out["actsRight"])
        self.assertTrue(out["inside"])

    def test_the_component_script_names_no_other_host(self):
        for name in ("graph.js", "ligacoes.js"):
            text = (PORTAL / "assets" / name).read_text(encoding="utf-8")
            hosts = set(re.findall(r"https?://([^/'\"` ]+)", text))
            self.assertLessEqual(hosts, {"www.w3.org"}, name)


if __name__ == "__main__":
    unittest.main()
