"""Acts outside the codes, on the portal built from the fixture: which act a citation names,
the state the data gives it, the chain from a repealed provision to the act that repealed it,
the act pages, the list of diplomas and the list of repealed acts still cited."""

import gzip
import html
import json
import re
import shutil
import sqlite3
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

portal.features.load()
from features import acts as A  # noqa: E402

# The fixture has no catalog; these rows are DRE's, except where a test needs a case the
# real catalog does not have (two acts with one name, markup in a designation).
CATALOG = [
    ("decreto-lei", "1986-34443975", "262/86", 1986, "Código das Sociedades Comerciais - CSC", "Decreto-Lei n.º 262/86", "1986-09-02"),
    ("lei", "1986-34443575", "31/86", 1986, "Arbitragem voluntária", "Lei n.º 31/86", "1986-08-29"),
    ("decreto-lei", "1966-34509075", "47344", 1966, "Código Civil - CC", "Decreto-Lei n.º 47344", "1966-11-25"),
    ("decreto-lei", "1991-34472875", "442/91", 1991, "Código do Procedimento Administrativo - CPA", "Decreto-Lei n.º 442/91", "1991-11-15"),
    ("decreto-lei", "2015-105602322", "4/2015", 2015, "Código do Procedimento Administrativo - CPA", "Decreto-Lei n.º 4/2015", "2015-01-07"),
    ("decreto-lei", "1976-900000001", "195-A/76", 1976, 'Regime <b>"teste"</b> & outro', "Decreto-Lei n.º 195-A/76", "1976-03-16"),
    # DRE's catalog lists Decreto Regulamentar n.º 31/83 twice.
    ("decreto-regulamentar", "1983-202345754", "31/83", 1983, "Estatuto do Técnico Responsável por Instalações Eléctricas de Serviço Particular", "Decreto Regulamentar n.º 31/83", "1983-04-18"),
    ("decreto-regulamentar", "1983-202402835", "31/83", 1983, "Aprova o Estatuto do Técnico Responsável por Instalações Eléctricas de Serviço Particular", "Decreto Regulamentar n.º 31/83", "1983-04-18"),
    # The NRAU, which datasets/subjects/arrendamento-urbano.json names; the codes in the fixture do not cite it.
    ("lei", "2006-34578375", "6/2006", 2006, "Novo Regime do Arrendamento Urbano - NRAU", "Lei n.º 6/2006", "2006-02-27"),
    ("lei", "2018-115932900", "49/2018", 2018, "Regime jurídico do maior acompanhado", "Lei n.º 49/2018", "2018-08-14"),
]
LINK = re.compile(r'href="([^"#]+)(?:#([^"]+))?"')


class Acts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace().__enter__()
        cls.addClassCleanup(cls.ws.__exit__)
        extract_and_resolve(log=quiet)
        conn = sqlite3.connect(paths.DB_PATH)
        conn.executemany(
            "INSERT INTO catalog (tipo, key, numero, ano, designacao, titulo, data_publicacao, eli) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)", CATALOG
        )
        conn.commit()
        conn.close()
        cls.out = Path(tempfile.mkdtemp(prefix="portal-acts-")) / "lei"
        cls.addClassCleanup(shutil.rmtree, cls.out.parent, True)
        cls.corpus = portal.build(paths.DB_PATH, AS_OF, cls.out)
        cls.ix = A.index(cls.corpus)

    def page(self, path: str) -> str:
        return (self.out / path).read_text(encoding="utf-8")

    def section(self, path: str, cls: str) -> str:
        text = self.page(path)
        start = text.find(f'<section class="{cls}">')
        self.assertNotEqual(start, -1, f"{path} has no {cls}")
        return text[start:text.index("</section>", start)]

    def test_names_compare_without_accents_old_spelling_or_function_words(self):
        same = [
            ("Código de Procedimento e de Processo Tributário", "Código de Procedimento e Processo Tributário"),
            ("Regime do IVA nas Transacções Intracomunitárias", "Regime do IVA nas Transações Intracomunitárias"),
            ("regime geral das contra-ordenações", "Regime Geral das Contraordenações"),
        ]
        for a, b in same:
            self.assertEqual(A.name_key(a), A.name_key(b), a)
        self.assertNotEqual(A.name_key("Lei da Arbitragem Voluntária"), A.name_key("Arbitragem voluntária"))
        self.assertNotEqual(A.name_key("Código do Imposto sobre Veículos"), A.name_key("Código do Imposto sobre Veículos e Código do Imposto Único de Circulação"))
        self.assertEqual(A.catalog_names({"designacao": "Código das Sociedades Comerciais - CSC"}), (["Código das Sociedades Comerciais - CSC", "Código das Sociedades Comerciais", "Código das Sociedades Comerciais"], "CSC"))

    def test_an_act_named_by_title_is_found_in_the_catalog(self):
        # Código do Trabalho, art. 334.º: "artigos 481.º e seguintes do Código das Sociedades Comerciais".
        block = self.section("ct/334.html", "acts-cited")
        self.assertIn('href="../diplomas/decreto-lei-1986-34443975.html"', block)
        self.assertIn("https://diariodarepublica.pt/dr/legislacao-consolidada/decreto-lei/1986-34443975", block)
        self.assertIn("«artigos 481.º e seguintes do Código das Sociedades Comerciais»", block)
        self.assertIn("Identificado pelo nome", block)

    def test_a_name_no_act_carries_exactly_is_not_linked(self):
        # CPC art. 730.º: "Lei da Arbitragem Voluntária"; the catalog has only "Arbitragem voluntária" (Lei n.º 31/86).
        block = self.section("cpc/730.html", "acts-cited")
        self.assertIn("não encontrado no catálogo", block)
        self.assertNotIn("1986-34443575", block)

    def test_a_number_dre_does_not_consolidate_says_so(self):
        # CC art. 1775.º: "artigos 272.º-A a 272.º-C do Decreto-Lei n.º 324/2007, de 28 de Setembro".
        block = self.section("cc/1775.html", "acts-cited")
        self.assertIn("Decreto-Lei n.º 324/2007", block)
        self.assertIn("não consolidado no DRE", block)
        self.assertIn("confirme se está em vigor", block)

    def test_a_name_several_acts_carry_lists_them_all(self):
        ref = {"target_instrument_text": "Código do Procedimento Administrativo", "note": "named instrument not in the corpus"}
        found = self.ix.resolve(ref)
        self.assertEqual(found["kind"], "several")
        self.assertEqual([r["numero"] for r in found["rows"]], ["442/91", "4/2015"])

    def test_a_number_several_catalog_rows_carry_is_not_picked(self):
        ref = {"target_instrument_text": "Decreto Regulamentar n.º 31/83, de 18 de abril", "note": "act not in the corpus; DRE consolidates it as decreto-regulamentar/1983-202345754"}
        found = self.ix.resolve(ref)
        self.assertEqual((found["kind"], found["how"]), ("several", "number"))
        self.assertEqual(sorted(r["key"] for r in found["rows"]), ["1983-202345754", "1983-202402835"])
        self.assertEqual(len(self.ix.find_all("Decreto Regulamentar n.º 31/83")), 2)

    def test_an_act_a_subject_names_gets_a_page(self):
        subjects = [s for s in A.subject_files() if any(a.get("key") == "2006-34578375" for a in s.get("acts", []))]
        if not subjects:
            self.skipTest("no subject file names the NRAU")
        text = self.page("diplomas/lei-2006-34578375.html")
        self.assertIn("Lei n.º 6/2006", text)
        self.assertIn("Não é citado nos códigos deste portal.", text)
        self.assertIn(f'href="../materias/{subjects[0]["slug"]}.html"', text)
        self.assertIn("https://diariodarepublica.pt/dr/legislacao-consolidada/lei/2006-34578375", text)
        rows = {r[1]: r for r in json.loads(gzip.decompress((self.out / "data/diplomas.json.gz").read_bytes()))["rows"]}
        self.assertEqual(rows["2006-34578375"][6] & A.HAS_PAGE, A.HAS_PAGE)
        self.assertEqual(rows["1966-34509075"][6] & A.HAS_PAGE, 0)  # the Código Civil has its own pages

    def test_an_act_page_lists_what_the_act_changed_in_the_codes(self):
        # The fixture's notes: Lei n.º 49/2018 amended CC art. 2192.º.
        changed = [pid for pid, _ in self.ix.changed[("lei", "2018-115932900")]]
        self.assertIn("pt/dec-lei/47344/1966#b1/art-2192", changed)

    def test_a_wording_older_than_the_act_found_by_name_cannot_mean_it(self):
        found = {"how": "name", "rows": [{"data_publicacao": "2013-09-03"}]}
        self.assertTrue(A.Index.predates(found, {"version_date": "1987-02-17"}))
        self.assertFalse(A.Index.predates(found, {"version_date": "2020-01-01"}))
        self.assertFalse(A.Index.predates(dict(found, how="number"), {"version_date": "1987-02-17"}))

    def test_the_chain_names_the_repealing_act_and_its_date_of_effect(self):
        # CC art. 1531.º cites "artigos 1505.º e 1506.º", repealed by DL 195-A/76 (effect 16 Mar 1976)
        # and DL 233/76, whose note gives no date of effect.
        block = self.section("cc/1531.html", "acts-chain")
        self.assertIn('href="../cc/1505.html"', block)
        self.assertIn("com efeitos a 16 mar 1976", block)
        self.assertIn("Decreto-Lei n.º 233/76", block)
        self.assertIn("o DRE não indica a data de efeitos", block)
        self.assertNotIn("com efeitos a 2 abr 1976", block)
        # DL 195-A/76 is in this catalog: linked to DRE's consolidated text, its designation escaped.
        self.assertIn("legislacao-consolidada/decreto-lei/1976-900000001", block)
        self.assertIn("Regime &lt;b&gt;&quot;teste&quot;&lt;/b&gt; &amp; outro", block)
        self.assertNotIn("<b>\"teste\"", block)

    def test_a_unit_repealed_on_its_own_does_not_guess_the_act(self):
        # CC art. 1937.º d) cites "n.º 3 do artigo 2192.º"; DRE notes amendments per article only.
        block = self.section("cc/1937.html", "acts-chain")
        self.assertIn('href="../cc/2192.html#n-3"', block)
        self.assertIn("não diz que diploma a revogou", block)
        self.assertIn("Lei n.º 49/2018", block)
        self.assertNotIn("Revogado por", block)

    def test_act_page_lists_every_citing_article(self):
        text = self.page("diplomas/decreto-lei-1986-34443975.html")
        self.assertIn("Decreto-Lei n.º 262/86", text)
        self.assertIn('href="../ct/334.html"', text)
        self.assertIn("<mark>", text)
        self.assertIn("O que estes dados ainda não têm", text)
        # One of the nine codes gets no act page: it has its own.
        self.assertFalse((self.out / "diplomas/decreto-lei-1966-34509075.html").exists())

    def test_every_link_of_the_new_pages_and_panels_exists(self):
        pages = [*self.out.glob("diplomas/*.html"), self.out / "diplomas.html", self.out / "revogados.html"]
        for path in ("ct/334.html", "cc/1531.html", "cc/1937.html", "cc/1775.html"):
            pages.append(self.out / path)
        for page in pages:
            text = page.read_text(encoding="utf-8")
            for href, anchor in LINK.findall(text):
                if href.startswith(("http", "data:", "mailto:")) or href.endswith(".css") or href.endswith(".js"):
                    continue
                target = (page.parent / html.unescape(href)).resolve()
                self.assertTrue(target.exists(), f"{page.name}: {href}")
                # ligacoes.html reads its hash as a route ("#ct/334"), not as an element id.
                if anchor and target.suffix == ".html" and target.name != "ligacoes.html":
                    self.assertIn(f'id="{anchor}"', target.read_text(encoding="utf-8"), f"{page.name}: {href}#{anchor}")

    def test_the_list_of_diplomas_is_compact_and_complete(self):
        path = self.out / "data/diplomas.json.gz"
        data = json.loads(gzip.decompress(path.read_bytes()))
        self.assertEqual(len(data["rows"]), len(self.corpus.catalog))
        kinds = dict(data["kinds"])
        by_key = {r[1]: r for r in data["rows"]}
        csc = by_key["1986-34443975"]
        self.assertEqual(f"{data['kinds'][csc[0]][1]} n.º {csc[2]}", "Decreto-Lei n.º 262/86")
        self.assertEqual(csc[5], 1)  # cited by one article of the codes
        self.assertEqual(by_key["1966-34509075"][6] & A.IN_PORTAL, A.IN_PORTAL)
        self.assertEqual(by_key["1966-34509075"][7], "cc")
        self.assertIn("decreto-lei", kinds)
        page = self.page("diplomas.html")
        self.assertIn('src="assets/acts.js"', page)
        self.assertIn('content="data/diplomas.json.gz"', page)
        self.assertNotIn("acts.js", self.page("ct/463.html"))

    def test_repealed_acts_page_comes_from_the_full_report(self):
        report = self.corpus.full_report
        if not report:
            self.skipTest("no whole-corpus report committed")
        text = self.page("revogados.html")
        rows = text.count("<tr>") - 2  # two header rows
        self.assertEqual(rows, len(report["repealed_acts_still_cited"]) + len(report["pending_repeals"]))
        self.assertIn(portal.count(len(report["repealed_acts_still_cited"])), text)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_browser_reads_act_numbers_as_the_catalog_writes_them(self):
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        const el = () => ({{ value: '', checked: false, innerHTML: '', textContent: '', hidden: true, addEventListener() {{}} }});
        const els = {{}};
        globalThis.document = {{ getElementById: (id) => (els[id] ||= el()), querySelector: () => ({{ content: 'x' }}) }};
        globalThis.window = globalThis;
        globalThis.location = {{ search: '' }};
        (0, eval)(readFileSync({json.dumps(str(PORTAL / 'assets/acts.js'))}, 'utf8'));
        const {{ parse, fullNumber }} = window.portalActs;
        console.log(JSON.stringify([parse('DL 262/86'), parse('lei n.º 7/2009'), parse('sociedades comerciais'), parse('nome do regime'), fullNumber('16/2012/a'), fullNumber('47344'), parse('art. 9 NRAU'), parse('artigo 1083.º, n.º 2, do DL 160/2006')]));
        """
        out = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        self.assertEqual(out[0], {"num": "262/1986", "kind": "decreto-lei", "words": []})
        self.assertEqual(out[1], {"num": "7/2009", "kind": "lei", "words": []})
        self.assertEqual(out[2], {"num": None, "kind": None, "words": ["sociedades", "comerciais"]})
        self.assertEqual(out[3]["words"], ["nome", "regime"])
        self.assertEqual(out[4:6], ["16/2012/a", "47344"])
        # What the top bar and the palette send: the article is set aside.
        self.assertEqual(out[6], {"num": None, "kind": None, "words": ["nrau"]})
        self.assertEqual(out[7], {"num": "160/2006", "kind": "decreto-lei", "words": []})


if __name__ == "__main__":
    unittest.main()
