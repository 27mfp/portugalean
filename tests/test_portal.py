"""The portal built from the fixture: links land where the citation points, the source text
is shown unchanged, and the local MCP server answers. Browser code is tested with node when
it is installed."""

import html
import json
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
import mcp_server  # noqa: E402

LINK = re.compile(r'<a class="ref( bad)?" href="([^"]+)"')


class Portal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace().__enter__()
        cls.addClassCleanup(cls.ws.__exit__)
        extract_and_resolve(log=quiet)
        cls.out = Path(tempfile.mkdtemp(prefix="portal-test-")) / "lei"
        cls.addClassCleanup(shutil.rmtree, cls.out.parent, True)
        cls.corpus = portal.build(paths.DB_PATH, AS_OF, cls.out)

    def page(self, slug: str, key: str) -> str:
        return (self.out / slug / f"{key}.html").read_text(encoding="utf-8")

    def test_a_citation_links_to_the_unit_it_names(self):
        # Código do Trabalho, art. 463.º, n.º 2: "Para efeito da alínea e) do número anterior".
        text = self.page("ct", "463")
        self.assertIn('href="../ct/463.html#n-1-al-e"', text)

    def test_a_repealed_target_is_linked_and_marked(self):
        # Código Civil, art. 1937.º d): "... no n.º 3 do artigo 2192.º", repealed by Lei n.º 49/2018.
        links = LINK.findall(self.page("cc", "1937"))
        self.assertIn((" bad", "../cc/2192.html#n-3"), links)

    def test_a_missing_target_is_marked_without_a_link(self):
        # Art. 463.º, n.º 3 cites "alínea e) do número anterior"; n.º 2 has no alíneas.
        text = self.page("ct", "463")
        n3 = text[text.index('id="n-3"'):]
        self.assertIn('<span class="ref bad" tabindex="0"', n3[: n3.index("</p>")])

    def test_cited_by_lists_the_citing_units(self):
        text = self.page("cc", "2192")
        cited = text[text.index("Citado por"):]
        for source in ("1937.html#al-d", "2195.html#al-b"):
            self.assertIn(source, cited)

    def test_every_internal_link_and_anchor_exists(self):
        for page in self.out.glob("*/*.html"):
            for _bad, href in LINK.findall(page.read_text(encoding="utf-8")):
                target, _, anchor = (page.parent / href).resolve().as_posix().partition("#")
                self.assertTrue(Path(target).exists(), f"{page.name}: {href}")
                if anchor:
                    self.assertIn(f'id="{anchor}"', Path(target).read_text(encoding="utf-8"), f"{page.name}: {href}")

    def test_every_page_says_which_day_its_text_is_from_and_is_not_indexed(self):
        pages = list(self.out.rglob("*.html"))
        self.assertTrue(pages)
        for page in pages:
            text = page.read_text(encoding="utf-8")
            self.assertIn(f'<time datetime="{AS_OF}">{portal.day(AS_OF)}</time>', text, page.name)
            self.assertIn('<meta name="robots" content="noindex">', text, page.name)

    def test_the_source_text_is_shown_unchanged(self):
        for article in self.corpus.articles[f"{'pt/lei/7/2009'}"]:
            inst = self.corpus.instruments[article["instrument_id"]]
            text = self.page("ct", portal.article_key(inst, article["id"]))
            law = text[text.index('<div class="law">'):text.index("</div>", text.index('<div class="law">'))]
            shown = html.unescape(re.sub(r"<[^>]+>", "", law))
            self.assertEqual(re.sub(r"\s+", "", shown), re.sub(r"\s+", "", portal.plain(article["text"] or "")))

    def test_dre_markup_becomes_line_breaks_and_keeps_offsets(self):
        # Código do IVA, art. 2.º, n.º 1, as DRE serves it: units separated by <br/>.
        text = "1 - São sujeitos passivos do imposto:<br/>a) As pessoas singulares ou colectivas"
        kinds = [k for k, _, _ in portal.segments(text)]
        self.assertEqual(kinds, ["text", "break", "text"])
        start = portal.segments(text)[2][1]
        self.assertTrue(text[start:].startswith("a) As pessoas"))
        self.assertEqual(portal.plain(text), "1 - São sujeitos passivos do imposto:\na) As pessoas singulares ou colectivas")
        # CPC and CIRC separate units with a bare carriage return.
        self.assertEqual([k for k, _, _ in portal.segments("1 - Às partes\r2 - Além")], ["text", "break", "text"])

    def test_labels(self):
        self.assertEqual(portal.fix_label("Artigo 552"), "Artigo 552.º")
        self.assertEqual(portal.fix_label("Artigo 112-A, n.º 2"), "Artigo 112.º-A, n.º 2")
        self.assertEqual(portal.fix_label("Artigo 5.º"), "Artigo 5.º")
        self.assertEqual(portal.published("Lei n.º 13/2019 - Diário da República n.º 30/2019, Série I de 2019-02-12"), "2019-02-12")

    def test_damaged_eurlex_links_keep_the_printed_number_and_later_text(self):
        # CIRC 95.º, n.º 3, and DL 152/2009, art. 4.º. The number is between
        # two damaged tags. It has to remain at its original source offsets.
        first = ('<a href="eurlex.asp?ano=2011&id=311L0096" '
                 'title="Link para Directiva da Comunidade Europeia!\ufffd2011/96/CE</a>')
        second = ('<a href="eurlex.asp?ano=2004&id=304R0853" '
                  'title="Link para Regulamento da Comunidade Europeia!\ufffd853/2004</`\ufffd')
        text = f'Diretiva n.º {first} e Regulamento (CE) n.º {second}, artigos 5.º e 6.º e <a href="x">882/2004</a>.'
        expected = "Diretiva n.º 2011/96/CE e Regulamento (CE) n.º 853/2004, artigos 5.º e 6.º e 882/2004."
        self.assertEqual(portal.plain(text), expected)
        runs = [(a, b) for kind, a, b in portal.segments(text) if kind == "text"]
        for label in ("2011/96/CE", "853/2004", "882/2004"):
            self.assertIn((text.index(label), text.index(label) + len(label)), runs)
        self.assertEqual("".join(text[a:b] for a, b in runs), expected)
        rendered = portal.render_text(self.corpus, {"id": "example", "text": text}, "../")
        self.assertEqual(rendered, f'<p class="">{expected}</p>')
        self.assertEqual(portal.plain(first.replace("eurlex.asp", "other.asp")), "")
        # DL 36-A/2011, art. 1.º, has a complete opening tag and a broken close.
        anchor = ('<a href="eurlex.asp?ano=2009&id=309L0049" '
                  'title="Link para Directiva da Comunidade Europeia">2009/49/CE</`\ufffd')
        self.assertEqual(portal.plain(anchor + " e " + first), "2009/49/CE e 2011/96/CE")
        rendered = portal.render_text(self.corpus, {"id": "example", "text": anchor + " <exemplo>"}, "../")
        self.assertEqual(rendered, '<p class="">2009/49/CE &lt;exemplo&gt;</p>')

    def test_each_article_of_a_list_gets_its_own_link(self):
        # "artigos 1776.º e 1777.º do Código Civil": two numbers, two places in the words.
        pattern = portal.article_number("1777")
        self.assertEqual(pattern.search("artigos 1776.º e 1777.º do Código Civil").group(0), "1777.º")
        self.assertIsNone(portal.article_number("77").search("artigos 1776.º e 1777.º"))
        self.assertEqual(portal.article_number("10-A").search("artigo 10.º-A do CIRS").group(0), "10.º-A")

    def test_data_for_the_document_check(self):
        units = json.loads((self.out / "data/units/cc.json").read_text(encoding="utf-8"))
        status, _version, _epigrafe, _act, parts = units["2192"]
        self.assertEqual(status, "in_force")
        self.assertEqual(parts["n-3"], "revoked")

    def test_review_form_values_match_the_issue_form(self):
        self.assertEqual(len(portal.issue_options("verdict")), 3)
        self.assertTrue(portal.issue_options("verdict")[0].startswith("Confirmed"))

    def test_local_mcp_server(self):
        law = mcp_server.Law(paths.DB_PATH, AS_OF)
        tools = mcp_server.handle(law, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual([t["name"] for t in tools["result"]["tools"]], ["search_law", "get_article", "check_citation"])
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "check_citation", "arguments": {"code": "Código Civil", "article": "2192.º", "numero": "3"}}}
        result = json.loads(mcp_server.handle(law, call)["result"]["content"][0]["text"])
        self.assertEqual((result["exists"], result["status"]), (True, "revoked"))
        hits = law.search_law("art. 463 do código do trabalho")
        self.assertEqual((hits[0]["code"], hits[0]["article"]), ("ct", "463"))
        self.assertIsNone(mcp_server.handle(law, {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_personal_data_is_replaced_and_restored(self):
        script = f"""
        await import({json.dumps((PORTAL / 'assets/privacy.js').as_uri())});
        const {{ mask, unmask }} = globalThis.portalPrivacy;
        const m = mask('A minha cliente Maria João Ferreira (NIF 245678901, maria@exemplo.pt) mora na Rua Augusta, 120. Aplica-se o artigo 1097.º do Código Civil?');
        console.log(JSON.stringify({{ text: m.text, back: unmask(m.text, m.table) }}));
        """
        out = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        for private in ("Maria João Ferreira", "245678901", "maria@exemplo.pt", "Rua Augusta"):
            self.assertNotIn(private, out["text"])
            self.assertIn(private, out["back"])
        self.assertIn("artigo 1097.º do Código Civil", out["text"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_masking_cases_from_testing(self):
        cases = [
            # (text, must disappear, must stay)
            ("Se Maria Silva não pagar a renda ao Sr. Fernando Coimbra (tel. 21 345 6789)", ["Maria Silva", "Fernando Coimbra", "21 345 6789"], ["renda"]),
            ("JOÃO MANUEL SILVA, NIF 245 678 901, morador na Rua 25 de Abril, n.º 10, NIB 0035 0123 00012345678 12, BI n.º 12345678.",
             ["JOÃO", "245 678 901", "25 de Abril", "00012345678", "12345678"], []),
            ("Provedor de Justiça, Imposto do Selo, Banco Central Europeu, Caixa Geral de Depósitos (CGD), CNPD, Cartão de Cidadão, Instituto dos Registos e do Notariado.",
             [], ["Provedor de Justiça", "Imposto do Selo", "Banco Central Europeu", "Caixa Geral de Depósitos", "Cartão de Cidadão", "Instituto dos Registos"]),
            ("Quando o Rui Coimbra chegou, a Dra. Ana Braga já tinha saído.", ["Rui Coimbra", "Ana Braga"], []),
            ("O Supremo Tribunal de Justiça e o Tribunal da Relação de Coimbra aplicaram o Código Civil.", [], ["Supremo Tribunal de Justiça", "Relação de Coimbra", "Código Civil"]),
        ]
        script = f"""
        await import({json.dumps((PORTAL / 'assets/privacy.js').as_uri())});
        const {{ mask }} = globalThis.portalPrivacy;
        const cases = {json.dumps([c[0] for c in cases])};
        console.log(JSON.stringify(cases.map((t) => mask(t).text).concat([mask('Já escrevi [PESSOA_1]; agora o João Santos.').text])));
        """
        out = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        for (text, gone, kept), masked in zip(cases, out):
            for value in gone:
                self.assertNotIn(value, masked, text)
            for value in kept:
                self.assertIn(value, masked, text)
        self.assertEqual(out[-1], "Já escrevi [PESSOA_1]; agora o [PESSOA_2].")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_document_check_finds_the_right_provisions(self):
        cases = {
            "nos termos do artigo 1083.º do Código Civil": "cc:1083",
            "o artigo 5.º do CSC, o artigo 7.º do NRAU e o artigo 3.º do presente contrato": "",
            "artigo 10.º da Lei n.º 6/2006": "",
            "Artigo 5.º (Renda)\nA renda é de 500 euros.": "",
            "conforme o artigo 552.º do Cód. Proc. Civil. Mais se diz": "cpc:552",
            "ao abrigo do artigo\n1083.º do Código\nCivil": "cc:1083",
            "nos termos do artigo 1083.º, a lei permite": "?:1083",
            "artigo 1041.º, 20% da renda": "?:1041",
            "artigos 1095.º a 1098.º e 1100.º do Código Civil": "cc:1095 cc:1096 cc:1097 cc:1098 cc:1100",
            "n.ºs 1 e 4 do artigo 1083.º do Código Civil": "cc:1083/n1 cc:1083/n4",
            "alíneas a) e b) do n.º 2 do artigo 1083.º do Código Civil": "cc:1083/n2/a cc:1083/n2/b",
            "o artigo 1083.º do Código Civil e o artigo 1084.º do mesmo código": "cc:1083 cc:1084",
            "acresce IVA à taxa legal; artigo 1022.º": "?:1022",
        }
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        const el = () => ({{ value: '', dataset: {{}}, addEventListener() {{}}, classList: {{ add() {{}}, remove() {{}} }} }});
        const els = {{}};
        globalThis.document = {{ querySelector: () => ({{ content: '/lei/' }}), getElementById: (id) => (els[id] ||= el()) }};
        globalThis.window = globalThis;
        (0, eval)(readFileSync({json.dumps(str(PORTAL / 'assets/check.js'))}, 'utf8'));
        const {{ find, aliasTable }} = window.portalCheck;
        const A = aliasTable(JSON.parse(readFileSync({json.dumps(str(self.out / 'data/codes.json'))}, 'utf8')));
        const texts = {json.dumps(list(cases))};
        console.log(JSON.stringify(texts.map((t) => find(t, A, null).map((c) => `${{c.slug || '?'}}:${{c.key}}${{c.numero ? '/n' + c.numero : ''}}${{c.alinea ? '/' + c.alinea : ''}}`).join(' '))));
        """
        out = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        for (text, want), got in zip(cases.items(), out):
            self.assertEqual(got, want, text)


if __name__ == "__main__":
    unittest.main()
