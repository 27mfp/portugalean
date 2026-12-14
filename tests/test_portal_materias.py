"""Subject pages and the files behind them, on the fixture: a definition's acts and articles are
verified against the catalog and the database or the run stops; rules add entries that say
which rule; word matches stay apart; counts come from the database at build time, never from
the file; a lawyer's confirmation survives a new run; the page's links, graph and escaping hold."""

import copy
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from ptlaw import paths, schema
from ptlaw.analysis.pipeline import extract_and_resolve
from tests.support import AS_OF, Workspace, quiet

ROOT = Path(__file__).resolve().parent.parent
PORTAL = ROOT / "portal"
sys.path.insert(0, str(PORTAL))
import build as portal  # noqa: E402
import subjects_seed as seeding  # noqa: E402
from features import materias  # noqa: E402

# Código do Trabalho in the fixture: Secção I "Transmissão de empresa ou estabelecimento" holds
# art. 285.º ("Efeitos de transmissão de empresa ou estabelecimento"), amended by Leis 14/2018,
# 18/2021 and 13/2023; arts. 462.º and 463.º are headed "… delegado sindical" / "Número de
# delegados sindicais"; art. 498.º is "Aplicação de convenção em caso de transmissão…".
SPEC = {
    "slug": "transmissao-empresa",
    "title": "Transmissão de empresa <b>&</b> estabelecimento",
    "scope": "Os efeitos da transmissão nos contratos de trabalho.",
    "acts": [{"tipo": "portaria", "numero": "1/2020", "role": "regulamentação", "confirm": "transmissão de empresa"}],
    "sections": [{"code": "ct", "epigrafe": "Transmissão de empresa ou estabelecimento"}],
    "articles": [{"code": "ct", "from": "498", "to": "498", "confirm": ["transmissão"]}],
    "epigrafes": [{"code": "ct", "words": ["delegado"]}],
    "keywords": ["transmissão de empresa"],
    "exclude": ["concessão"],
}
CATALOG = [
    # Amended art. 285.º: found by the amendment rule.
    ("lei", "2023-211366691", "lei", "13/2023", 2023, "Altera o Código do Trabalho e legislação conexa, no âmbito da agenda do trabalho digno", "Lei n.º 13/2023", "2023-04-03"),
    # Amended art. 285.º and is (here) a budget law: a norma do OE.
    ("lei", "2018-114866039", "lei", "14/2018", 2018, "Orçamento do Estado para 2018", "Lei n.º 14/2018", "2018-03-19"),
    # Proposed by the definition, which its summary confirms.
    ("portaria", "2020-1", "port", "1/2020", 2020, "Regras de informação na transmissão de empresa", "Portaria n.º 1/2020", "2020-01-02"),
    # Only a keyword in the summary: possibly related, never in the regime.
    ("portaria", "2020-3", "port", "3/2020", 2020, "Modelo de comunicação da transmissão de empresa", "Portaria n.º 3/2020", "2020-01-04"),
    # The keyword, but an excluded phrase too.
    ("decreto-lei", "2020-4", "dec-lei", "4/2020", 2020, "Transmissão de empresa concessionária de concessão portuária", "Decreto-Lei n.º 4/2020", "2020-01-05"),
    # A notice with the keyword: not a normative act, left out.
    ("aviso", "2020-2", "aviso", "2/2020", 2020, "Cessação de funções após transmissão de empresa", "Aviso n.º 2/2020", "2020-01-03"),
]


class Materias(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace().__enter__()
        cls.addClassCleanup(cls.ws.__exit__)
        extract_and_resolve(log=quiet)
        conn = sqlite3.connect(paths.DB_PATH)
        conn.executemany("INSERT INTO catalog (tipo, key, acronimo, numero, ano, designacao, titulo, data_publicacao) VALUES (?,?,?,?,?,?,?,?)", CATALOG)
        conn.commit()
        conn.close()
        tmp = Path(tempfile.mkdtemp(prefix="materias-test-"))
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        cls.subjects = tmp / "subjects"
        cls.corpus = portal.Corpus(paths.DB_PATH, AS_OF)
        seeding.write_all(cls.corpus, cls.subjects, [SPEC])
        cls.saved = materias.SUBJECTS
        materias.SUBJECTS = cls.subjects
        cls.addClassCleanup(setattr, materias, "SUBJECTS", cls.saved)
        cls.out = tmp / "lei"
        portal.build(paths.DB_PATH, AS_OF, cls.out)
        cls.subject = json.loads((cls.subjects / "transmissao-empresa.json").read_text(encoding="utf-8"))
        cls.html = (cls.out / "materias" / "transmissao-empresa.html").read_text(encoding="utf-8")

    def test_entries_follow_the_definition_and_the_rules_and_say_which(self):
        s = self.subject
        self.assertEqual([x["section"] for x in s["code_sections"]], ["pt/lei/7/2009#frag-41625675"])
        self.assertEqual([(x["from"], x["to"]) for x in s["code_ranges"]], [("498", "498")])
        self.assertEqual([x["article"] for x in s["code_articles"]], ["462", "463"])
        acts = {x["name"]: (x["role"], x["provenance"]) for x in s["acts"]}
        self.assertEqual(acts, {
            "Portaria n.º 1/2020": ("regulamentação", {"source": "definicao"}),
            "Lei n.º 14/2018": ("norma do OE", {"source": "seed", "rule": "budget"}),
            "Lei n.º 13/2023": ("alteração", {"source": "seed", "rule": "amended"}),
        })
        self.assertEqual([x["name"] for x in s["related_by_title"]], ["Portaria n.º 3/2020"])
        for x in s["code_sections"] + s["code_ranges"]:
            self.assertEqual(x["provenance"], {"source": "definicao"})
        self.assertEqual(schema.errors(s, schema.load("subject")), [])

    def test_the_file_holds_no_counts(self):
        # Rule 6: "alterou 26 artigos" would go stale with the next snapshot; the page counts.
        # Lei 14/2018 amended arts. 285.º and 498.º; Lei 13/2023 only art. 285.º.
        for name in seeding.LISTS:
            for entry in self.subject[name]:
                self.assertNotIn("detail", entry["provenance"])
                self.assertNotIn("evidence", entry)
        self.assertIn("lei do Orçamento do Estado que alterou 2 artigos desta matéria", self.html)
        self.assertIn("alterou 1 artigo desta matéria", self.html)

    def test_the_definition_is_verified_or_the_run_stops(self):
        for change, message in (
            ({"acts": [dict(SPEC["acts"][0], numero="99/2020")]}, "not in DRE's catalog"),
            ({"acts": [dict(SPEC["acts"][0], confirm="arrendamento")]}, "does not contain"),
            ({"articles": [{"code": "ct", "from": "498", "to": "498", "confirm": ["despedimento"]}]}, "contains none of"),
            ({"articles": [{"code": "ct", "from": "9999", "to": "9999"}]}, "not in the database"),
            ({"sections": [{"code": "ct", "epigrafe": "Não existe"}]}, "sections of ct headed"),
        ):
            with self.assertRaises(SystemExit) as raised:
                seeding.seed(self.corpus, dict(SPEC, **change))
            self.assertIn(message, str(raised.exception))

    def test_the_run_is_deterministic(self):
        again = seeding.dump(seeding.merge(None, seeding.seed(self.corpus, SPEC)))
        self.assertEqual(again, (self.subjects / "transmissao-empresa.json").read_text(encoding="utf-8"))
        self.assertEqual(seeding.write_all(self.corpus, self.subjects, [SPEC], check=True), [])

    def test_word_matching_is_whole_words_singular_or_plural(self):
        pattern = seeding.words_pattern(["renda"])
        self.assertTrue(pattern.search(seeding.fold("Limites de rendas aplicáveis")))
        self.assertIsNone(pattern.search(seeding.fold("rendimentos prediais")))
        self.assertIsNone(seeding.words_pattern(["delegado"]).search(seeding.fold("Delegação de poderes")))

    def test_a_lawyers_reading_survives_a_new_run(self):
        s = copy.deepcopy(self.subject)
        block = {"v": 1, "kind": "subject_confirm", "as_of": AS_OF, "page": "materias/transmissao-empresa.html", "subject": s["slug"], "entry": "act:portaria/2020-3"}
        s = seeding.apply(s, block, "Maria Silva", "2026-12-11", role="regulamentação")
        moved = next(x for x in s["acts"] if x["id"] == "act:portaria/2020-3")
        self.assertEqual((moved["role"], moved["provenance"]["source"], moved["provenance"]["by"]), ("regulamentação", "jurista", "Maria Silva"))
        self.assertEqual(moved["provenance"]["was"]["rule"], "title")
        self.assertEqual(s["related_by_title"], [])
        # A proposal confirmed by a lawyer becomes the lawyer's.
        s = seeding.apply(s, dict(block, entry="act:portaria/2020-1"), "Maria Silva", "2026-12-11")
        self.assertEqual(next(x for x in s["acts"] if x["id"] == "act:portaria/2020-1")["provenance"]["was"], {"source": "definicao"})
        s = seeding.apply(s, dict(block, kind="subject_withdraw", entry="art:ct/462"), "Maria Silva", "2026-12-11")
        self.assertEqual([w["id"] for w in s["withdrawn"]], ["art:ct/462"])
        self.assertEqual(schema.errors(s, schema.load("subject")), [])
        fresh = seeding.merge(s, seeding.seed(self.corpus, SPEC))
        jurist = [x["id"] for x in fresh["acts"] if x["provenance"]["source"] == "jurista"]
        self.assertEqual(sorted(jurist), ["act:portaria/2020-1", "act:portaria/2020-3"])
        self.assertEqual(len([x for x in fresh["acts"] if x["id"] == "act:portaria/2020-1"]), 1)
        self.assertNotIn("act:portaria/2020-3", [x["id"] for x in fresh["related_by_title"]])
        self.assertEqual([x["article"] for x in fresh["code_articles"]], ["463"])

    def test_apply_reads_the_block_of_an_issue_as_github_renders_it(self):
        body = "### Subject / Matéria\n\nX\n\n### For the project, do not edit / Para o projeto, não altere\n\n```json\n" + json.dumps({"v": 1, "kind": "subject_withdraw", "as_of": AS_OF, "page": "materias/x.html", "subject": "x", "entry": "act:lei/1"}) + "\n```\n"
        self.assertEqual(seeding.read_block(body)["entry"], "act:lei/1")
        with self.assertRaises(ValueError):
            seeding.read_block(body.replace("subject_withdraw", "anything"))

    def test_pages_exist_and_their_links_resolve(self):
        index = (self.out / "materias" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="transmissao-empresa.html"', index)
        for page in (self.out / "materias").glob("*.html"):
            for href in re.findall(r'href="(\.\./[^"#]+)', page.read_text(encoding="utf-8")):
                self.assertTrue((page.parent / href).resolve().exists(), f"{page.name}: {href}")
        for key in ("285", "463", "498"):
            self.assertIn(f'href="../ct/{key}.html"', self.html)

    def test_the_page_leads_with_the_core_and_keeps_word_matches_apart(self):
        order = [self.html.index(f'id="{h}"') for h in ("m-core", "m-codes", "m-auto", "m-rel")]
        self.assertEqual(order, sorted(order))
        core_part = self.html[order[0]:order[1]]
        self.assertIn("Portaria n.º 1/2020", core_part)
        self.assertIn("Proposta na definição da matéria", core_part)
        self.assertGreater(self.html.index("Portaria n.º 3/2020"), order[3])
        self.assertLess(self.html.index("Lei n.º 13/2023"), order[3])
        self.assertNotIn("Aviso n.º 2/2020", self.html)
        self.assertNotIn("Decreto-Lei n.º 4/2020", self.html)
        self.assertIn("Automático:", self.html)
        self.assertIn(f"dos {len(self.corpus.slugs)} códigos", self.html)

    def test_the_page_escapes_what_comes_from_data(self):
        self.assertIn("Transmissão de empresa &lt;b&gt;&amp;&lt;/b&gt; estabelecimento", self.html)
        self.assertNotIn("<b>&</b>", self.html)

    def test_graph_data_follows_the_contract_and_is_trimmed(self):
        graph = json.loads((self.out / "data" / "materias" / "transmissao-empresa.graph.json").read_text(encoding="utf-8"))
        ids = [n["id"] for n in graph["nodes"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual(len(ids), materias.MAX_NODES)
        for n in graph["nodes"]:
            self.assertIn(n["kind"], ("article", "act", "section"))
            self.assertIn(n["status"], ("in_force", "revoked", "missing", "outside"))
            if n["kind"] == "article":
                self.assertTrue((self.out / n["href"].split("#")[0]).exists(), n["href"])
        linked = {x for e in graph["edges"] for x in (e["source"], e["target"])}
        for edge in graph["edges"]:
            self.assertIn(edge["source"], ids)
            self.assertIn(edge["target"], ids)
            self.assertIn(edge["status"], ("ok", "revoked", "missing"))
        for n in graph["nodes"]:
            if n["kind"] == "article":
                self.assertIn(n["id"], linked, "an article with no link is not drawn")
        self.assertIn("act/portaria/2020-1", ids)
        # Art. 285.º, on the effects of a transfer, cites art. 498.º.
        self.assertIn(("ct/285", "ct/498"), [(e["source"], e["target"]) for e in graph["edges"]])

    def test_the_graph_is_drawn_only_where_the_component_is(self):
        if "graph.js" in materias.F.scripts_for("materia"):
            self.assertIn('data-graph="materias/transmissao-empresa.graph.json"', self.html)
        else:
            self.assertNotIn('class="pgraph"', self.html)

    def test_committed_subjects_follow_the_schemas(self):
        definitions = seeding.definitions()
        self.assertEqual({p.stem for p in seeding.SUBJECTS.glob("*.json")}, {d["slug"] for d in definitions})
        for path in sorted(seeding.SUBJECTS.glob("*.json")):
            subject = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(schema.errors(subject, schema.load("subject")), [], path.name)
            self.assertEqual(subject["slug"], path.stem)
            for name in seeding.LISTS:
                for entry in subject[name]:
                    p = entry["provenance"]
                    if p["source"] == "seed":
                        self.assertIn("rule", p, entry["id"])
                    if p["source"] == "jurista":
                        self.assertTrue(p.get("by") and p.get("date"), entry["id"])

    @unittest.skipUnless((ROOT / "build" / "ptlaw.sqlite").exists(), "build/ptlaw.sqlite not built")
    def test_committed_subjects_are_what_a_fresh_run_gives(self):
        # `subjects_seed.py --check` against the real database: a definition or a rule change
        # that is not regenerated and committed fails here.
        c = portal.Corpus(ROOT / "build" / "ptlaw.sqlite", AS_OF)
        self.assertEqual(seeding.write_all(c, seeding.SUBJECTS, check=True), [])


if __name__ == "__main__":
    unittest.main()
