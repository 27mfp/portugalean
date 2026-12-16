"""The site around the articles: the home page's tool list and code table, the line on what
Lean checked (shown only when the Lean data were made from the data on the page), the method
and API pages, the review queue, and the document check's export."""

import gzip
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ptlaw import paths
from ptlaw.analysis.pipeline import extract_and_resolve
from ptlaw.verification.leangen import generate
from tests.support import AS_OF, Workspace, quiet

PORTAL = Path(__file__).resolve().parent.parent / "portal"
sys.path.insert(0, str(PORTAL))
import build as portal  # noqa: E402
import features  # noqa: E402

features.load()
from features import site  # noqa: E402

HREF = re.compile(r'href="([^"#?]+)(?:#([^"]*))?"')


def lean_line(page: str) -> str:
    m = re.search(r'<p class="lean[^"]*">.*?</p>', page)
    return html.unescape(re.sub(r"<[^>]+>", "", m.group(0))) if m else ""


class SourceProofs(unittest.TestCase):
    def test_circ_counts_the_previous_numero_proof_only_when_present(self):
        # CIRC art. 51.º n.º 1 b) has a source theorem instead of a target in refs.
        with gzip.open(paths.SNAPSHOTS_DIR / AS_OF / "instrument.jsonl.gz") as rows:
            circ = next(inst for inst in map(json.loads, rows) if inst["slug"] == "circ")
        uid = "e8237bdedc"
        article = {"id": circ["id"] + "#b1/art-51", "instrument_id": circ["id"]}
        ref = {"uid": uid, "status": "target_missing", "target_instrument": circ["id"]}
        c = SimpleNamespace(as_of=AS_OF, by_slug={"circ": circ}, instruments={circ["id"]: circ},
                            outgoing={article["id"]: [ref]})
        with tempfile.TemporaryDirectory() as tmp, patch.object(site, "LEAN_ROOT", Path(tmp)), patch.object(site, "_lean", {}):
            for name in ("verification/manifest.json", f"reports/{AS_OF}/report.json", "verification/PtLaw/Data/Circ.lean"):
                copy = Path(tmp) / name
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(paths.ROOT / name, copy)
            self.assertEqual(site.checked_refs(c, article), [ref])
            self.assertIn(uid, site.lean(c)["exceptions"])
            badge = site.badge(c, article, "../")
            self.assertIn(f"no_previous_numero_{uid}", badge)
            self.assertNotIn("refs_resolve", badge)

            # A matching count in the manifest alone is not evidence of a proof.
            file = Path(tmp) / "verification/PtLaw/Data/Circ.lean"
            text = file.read_text(encoding="utf-8")
            for changed in (text.replace(f"no_previous_numero_{uid}", "no_previous_numero_fffffffffe"),
                            text.replace("tree.NoPreviousNumero ⟨1, 51,", "tree.NoPreviousNumero ⟨1, 52,")):
                file.write_text(changed, encoding="utf-8")
                site._lean.clear()
                self.assertIn("Sem verificação Lean", site.badge(c, article, "../"))


class Site(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace().__enter__()
        cls.addClassCleanup(cls.ws.__exit__)
        extract_and_resolve(log=quiet)
        # Lean data for the fixture, and a report saying that manifest passed its check.
        generate(log=quiet)
        manifest = paths.LEAN_DIR.parent / "manifest.json"
        report = paths.ROOT / "reports" / AS_OF / "report.json"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"lean": {"build_and_audit_passed": True, "theorems_audited": 3, "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest()}}))
        site.LEAN_ROOT = paths.ROOT
        site._lean.clear()
        cls.addClassCleanup(setattr, site, "LEAN_ROOT", None)
        cls.out = Path(tempfile.mkdtemp(prefix="portal-site-")) / "lei"
        cls.addClassCleanup(shutil.rmtree, cls.out.parent, True)
        cls.c = portal.build(paths.DB_PATH, AS_OF, cls.out)

    def read(self, name: str) -> str:
        return (self.out / name).read_text(encoding="utf-8")

    # ---- home ---------------------------------------------------------------------------

    def test_home_lists_every_code_with_its_counts(self):
        page = self.read("index.html")
        refs = Counter(self.c.provisions[r["source_article_id"]]["instrument_id"] for r in self.c.refs)
        for slug in self.c.slugs:
            inst = self.c.by_slug[slug]
            row = re.search(rf'<tr><th scope="row"><a href="{slug}/index.html">.*?</tr>', page).group(0)
            cells = re.findall(r'<td class="num">(.*?)</td>', row)
            articles = sum(1 for a in self.c.articles[inst["id"]] if a["body"] == inst["principal_body"])
            self.assertEqual(cells[0], portal.count(articles))
            self.assertEqual(cells[1], portal.count(refs[inst["id"]]))
        self.assertIn(portal.day(AS_OF), page)

    def test_home_groups_tools_and_keeps_three_part_entries(self):
        saved = list(features.TOOLS), dict(features.GROUPS)
        try:
            features.tool("w.html", "Pasta", "Guardado", 70, group="Ler")  # chosen group wins over order
            features.tool("x.html", "Coisa", "Sem grupo", 65)              # by order: Acompanhar
            features.tool("y.html", "Outra", "Com grupo", 5, group="Contribuir")
            self.assertTrue(all(len(entry) == 3 for _, entry in features.TOOLS))
            page = portal.home_page(self.c)
        finally:
            features.TOOLS[:] = saved[0]
            features.GROUPS.clear()
            features.GROUPS.update(saved[1])
        groups = dict(re.findall(r'<h2 id="g-\d">(\w+)</h2><ul>(.*?)</ul>', page))
        self.assertIn('href="w.html"', groups["Ler"])
        self.assertIn('href="x.html"', groups["Acompanhar"])
        self.assertIn('href="y.html"', groups["Contribuir"])
        self.assertIn('href="verificar.html"', groups["Verificar"])
        self.assertEqual(list(groups), ["Ler", "Verificar", "Acompanhar", "Contribuir"])
        # The method and API pages are linked by this module's own home section.
        self.assertIn('href="metodo.html"', page)
        self.assertIn('href="api.html"', page)
        self.assertNotIn("group_of", (PORTAL / "build.py").read_text(encoding="utf-8"))

    # ---- the Lean line ------------------------------------------------------------------

    def test_lean_line_names_the_theorem_of_a_broken_citation(self):
        # Código do Trabalho, art. 463.º, n.º 3: "alínea e) do número anterior", which does not exist.
        page = self.read("ct/463.html")
        line = lean_line(page)
        self.assertTrue(line.startswith("Dados conferidos pelo Lean"), line)
        self.assertIn("não existe", line)
        self.assertIn("Não confere se cada remissão foi bem lida", line)
        uid = next(r["uid"] for r in self.c.refs if r["source_article_id"].endswith("art-463") and r["status"] == "target_missing")
        self.assertIn(f"absent_{uid}", page)
        self.assertIn('href="../metodo.html#lean"', page)

    def test_lean_line_claims_no_approval(self):
        # It says what the data hold, never that a citation is right or a norm in force:
        # the kernel checks consistency, not the reading (CPP 187.º, n.º 2, e) linked CPP
        # articles where the sentence means the Código Penal's, until the parser was fixed).
        line = lean_line(self.read("cc/1937.html"))
        self.assertIn("com o estado que a página indica", line)
        self.assertIn("repealed_", self.read("cc/1937.html"))
        for page in self.out.glob("*/*.html"):
            line = lean_line(page.read_text(encoding="utf-8"))
            for word in ("Verificado", "em vigor", "está certa"):
                self.assertNotIn(word, line, page)

    def test_lean_line_counts_only_what_the_lean_files_contain(self):
        manifest = json.loads((paths.LEAN_DIR.parent / "manifest.json").read_text(encoding="utf-8"))
        listed = set()
        for entry in manifest["instruments"].values():
            text = (paths.ROOT / entry["file"]).read_text(encoding="utf-8")
            listed |= set(re.findall(r"⟨0x([0-9a-f]+),", text))
        for slug in self.c.slugs:
            for article in self.c.articles[self.c.by_slug[slug]["id"]]:
                checked = site.checked_refs(self.c, article)
                self.assertTrue({r["uid"] for r in checked} <= listed)
                if len(checked) > 1:
                    self.assertIn(f"as {len(checked)} remissões", lean_line(site.badge(self.c, article, "../")))
        # A Lean file that lacks a reference the data has: no claim for that code.
        entry = manifest["instruments"]["cc"]
        lean_file = paths.ROOT / entry["file"]
        text = lean_file.read_text(encoding="utf-8")
        article = next(a for a in self.c.articles[self.c.by_slug["cc"]["id"]] if portal.article_key(self.c.by_slug["cc"], a["id"]) == "1937")
        uid = site.checked_refs(self.c, article)[0]["uid"]
        try:
            lean_file.write_text(text.replace(f"⟨0x{uid},", "⟨0xffffffffff,", 1), encoding="utf-8")
            site._lean.clear()
            self.assertIn("Sem verificação Lean", site.badge(self.c, article, "../"))
        finally:
            lean_file.write_text(text, encoding="utf-8")
            site._lean.clear()

    def test_no_lean_claim_when_the_lean_data_are_for_other_data(self):
        manifest = paths.LEAN_DIR.parent / "manifest.json"
        saved = manifest.read_text(encoding="utf-8")
        try:
            # Same manifest, but the report vouches for another one.
            manifest.write_text(saved + " ", encoding="utf-8")
            site._lean.clear()
            article = self.c.articles[self.c.by_slug["ct"]["id"]][0]
            line = site.badge(self.c, article, "../")
            self.assertIn("Sem verificação Lean", line)
            self.assertNotIn("Verificado", line)
        finally:
            manifest.write_text(saved, encoding="utf-8")
            site._lean.clear()
        # A Lean file made from other text of the code.
        lean_file = paths.ROOT / json.loads(saved)["instruments"]["ct"]["file"]
        text = lean_file.read_text(encoding="utf-8")
        try:
            lean_file.write_text(re.sub(r"content hash [0-9a-f]{16}", "content hash 0000000000000000", text), encoding="utf-8")
            site._lean.clear()
            self.assertIn("Sem verificação Lean", site.badge(self.c, self.c.articles[self.c.by_slug["ct"]["id"]][0], "../"))
        finally:
            lean_file.write_text(text, encoding="utf-8")
            site._lean.clear()

    # ---- method and API pages -----------------------------------------------------------

    def test_method_and_api_pages_link_only_to_what_exists(self):
        for name in ("metodo.html", "api.html", "index.html", "rever.html"):
            page = self.read(name)
            for href, _anchor in HREF.findall(page):
                if href.startswith(("http", "data:", "mailto:")):
                    continue
                self.assertTrue((self.out / href).exists(), f"{name}: {href}")

    def test_method_page_counts_come_from_the_data(self):
        page = self.read("metodo.html")
        statuses = Counter(r["status"] for r in self.c.refs)
        self.assertIn(f"{portal.count(len(self.c.refs))} remissões", page)
        row = re.search(r'<th scope="row">em vigor</th><td class="num">([^<]+)</td>', page)
        self.assertEqual(row.group(1), portal.count(statuses["resolved"]))
        self.assertIn('id="lean"', page)
        self.assertIn("Não prova que os dados sejam a lei", html.unescape(re.sub(r"<[^>]+>", "", page)))

    def test_api_examples_are_the_served_files(self):
        page = self.read("api.html")
        blocks = [html.unescape(b) for b in re.findall(r"<pre><code>(.*?)</code></pre>", page, re.S)]
        record = next(json.loads(b) for b in blocks if b.lstrip().startswith("{") and '"cited_by_count"' in b)
        served = json.loads((self.out / "data/a" / record["code"] / f"{record['key']}.json").read_text(encoding="utf-8"))
        for field in ("id", "status", "version_date", "label", "url", "cited_by_count"):
            self.assertEqual(record[field], served[field])
        for name in ("search_law", "get_article", "check_citation"):
            self.assertIn(f"<code>{name}</code>", page)

    # ---- review queue -------------------------------------------------------------------

    def test_review_queue_puts_unread_first_and_says_who_read(self):
        page = self.read("rever.html")
        cards = re.findall(r'<section class="card" id="([^"]+)" data-id="[^"]+" data-code="([^"]+)" data-read="(\d+)"', page)
        self.assertEqual(len(cards), len(self.c.all_defects()))
        reads = [int(r) > 0 for _, _, r in cards]
        self.assertEqual(reads, sorted(reads))
        self.assertEqual(page.count("Quem já leu"), len(cards))
        self.assertIn('<progress max="%d" value="%d"' % (len(cards), sum(reads)), page)
        for word in ('id="skip"', "Saltar", "A seguir na fila", "review.js"):
            self.assertIn(word, page)

    def test_review_readings_are_escaped_and_labelled(self):
        defect = self.c.all_defects()[0]
        reading = {"finding": defect["id"], "verdict": "confirmed", "note": "<script>x</script>", "date": "2026-12-11",
                   "reviewer": {"github": "someone", "name": "<b>Ana</b>", "kind": "lawyer"}}
        defect["readings"].append(reading)
        try:
            page = portal.review_page(self.c)
        finally:
            defect["readings"].remove(reading)
        self.assertNotIn("<script>x", page)
        self.assertIn("&lt;b&gt;Ana&lt;/b&gt;", page)
        card = page[page.index(f'id="{defect["id"]}"'):]
        self.assertIn('data-read="1"', card[:200])
        self.assertIn("<b>Jurista</b>", card[:card.index("</section>")])

    # ---- document check export ----------------------------------------------------------

    def test_check_page_carries_the_data_date(self):
        page = self.read("verificar.html")
        self.assertIn(f'<meta name="data-as-of" content="{AS_OF}">', page)
        for word in ('id="copy"', 'id="csv"', 'id="print"'):
            self.assertIn(word, page)

    def node(self, body: str):
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        const el = () => ({{ value: '', dataset: {{}}, addEventListener() {{}}, classList: {{ add() {{}}, remove() {{}} }} }});
        const els = {{}};
        globalThis.document = {{ querySelector: (q) => ({{ content: q.includes('data-as-of') ? '2026-12-10' : '/lei/' }}), getElementById: (id) => (els[id] ||= el()) }};
        globalThis.window = globalThis;
        globalThis.location = {{ href: 'https://example.org/lei/verificar.html' }};
        (0, eval)(readFileSync({json.dumps(str(PORTAL / 'assets/check.js'))}, 'utf8'));
        const P = window.portalCheck;
        """ + body
        return json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_report_text_and_csv(self):
        out = self.node("""
        const rows = [
          { quote: 'n.º 3 do artigo 2192.º do Código Civil', slug: 'cc', label: 'Art. 2192.º, n.º 3', epi: 'Acompanhante', status: 'revogado', since: 'Revogado; "antes"', href: '/lei/cc/2192.html#n-3', state: 'gone', times: 2 },
          { quote: '=HYPERLINK("x")', slug: null, label: 'Art. 5.º', epi: '', status: 'código?', since: '', href: null, state: 'unknown', times: 1 },
          { quote: 'artigo 9.º do NRAU', slug: null, label: 'Art. 9.º', state: 'other', act: 'Lei n.º 6/2006', actHref: 'https://dre/lei/x', actDesc: 'NRAU', status: 'fora dos 9 códigos', since: 'Não verificado aqui · consolidado no DRE', times: 1 },
        ];
        console.log(JSON.stringify({ text: P.reportText(rows, '2015-01-01', '2026-12-10', '2026-12-12'), csv: P.csv(rows, '2015-01-01') }));
        """)
        text, table = out["text"], out["csv"]
        self.assertIn("em vigor a 10 dez 2026", text)
        self.assertIn("Data do documento: 1 jan 2015.", text)
        self.assertIn("1 revogada", text)
        self.assertIn("1 não verificada (outros diplomas)", text)
        self.assertIn("Lei n.º 6/2006", text)
        self.assertIn("https://example.org/lei/cc/2192.html#n-3", text)
        self.assertIn("(2 vezes)", text)
        lines = table.lstrip("\ufeff").split("\r\n")
        self.assertEqual(lines[0].split(";")[0], "No documento")
        self.assertIn('"Revogado; ""antes"""', lines[1])
        self.assertTrue(lines[2].startswith("\"'=HYPERLINK(\"\"x\"\")\""), lines[2])
        self.assertIn("Lei n.º 6/2006", lines[3])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_acts_named_without_an_article_are_rows_once(self):
        # A lawyer's review: "e do Decreto-Lei n.º 160/2006" and "o Decreto-Lei n.º 321-B/90" were
        # left out of the report; "(Lei n.º 6/2006)" after "NRAU" restates the cited act.
        clause = ("Aplica-se o artigo 9.º do NRAU (Lei n.º 6/2006) e o Decreto-Lei n.º 160/2006. "
                  "Subsidiariamente, o Decreto-Lei n.º 321-B/90, de 15 de outubro.")
        out = self.node(f"""
        const A = P.aliasTable(JSON.parse(readFileSync({json.dumps(str(self.out / 'data/codes.json'))}, 'utf8')));
        console.log(JSON.stringify(P.find({json.dumps(clause)}, A, null, true).map((c) => (c.bare ? 'bare:' : 'art:') + c.other.name)));
        """)
        self.assertEqual(out, ["art:NRAU", "bare:Decreto-Lei n.º 160/2006", "bare:Decreto-Lei n.º 321-B/90, de 15 de outubro"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_other_acts_and_earlier_codes_are_rows_not_dropped(self):
        # A lease clause: NRAU, two decree-laws (one DRE does not consolidate), an earlier code.
        clause = ("Nos termos do artigo 9.º do NRAU e do artigo 2.º do Decreto-Lei n.º 160/2006, de 8 de agosto, aplica-se o artigo 1083.º do CCiv. "
                  "O artigo 64.º do Decreto-Lei n.º 321-B/90 deixou de se aplicar, como o artigo 1022.º do Código Civil de 1867. "
                  "Vale o n.º 2 do artigo 549.º do NCPC e o artigo 3.º do presente contrato.")
        out = self.node(f"""
        const A = P.aliasTable(JSON.parse(readFileSync({json.dumps(str(self.out / 'data/codes.json'))}, 'utf8')));
        const cat = P.catalogIndex({{ kinds: [['lei', 'Lei'], ['decreto-lei', 'Decreto-Lei']], dre: 'https://dre/', rows: [
          [0, 'k1', '6/2006', 'Novo Regime do Arrendamento Urbano - NRAU', '20060227', 0, 0],
          [1, 'k2', '160/2006', 'Aprova os elementos do contrato de arrendamento', '20060808', 0, 2]] }});
        const all = P.find({json.dumps(clause)}, A, null, true);
        const codes = P.find({json.dumps(clause)}, A, null);
        console.log(JSON.stringify({{
          all: all.map((c) => c.other ? 'other:' + c.key + ':' + P.otherAct(c, cat, 9).act + ':' + P.otherAct(c, cat, 9).actNote : c.historical ? 'hist:' + c.historical + ':' + c.key : c.slug + ':' + c.key),
          codes: codes.map((c) => c.slug + ':' + c.key),
        }}));
        """)
        self.assertEqual(out["all"], [
            "other:9:Lei n.º 6/2006:consolidado no DRE",
            "other:2:Decreto-Lei n.º 160/2006:nenhum artigo lido como em vigor no DRE: confirme",
            "cc:1083",
            "other:64:Decreto-Lei n.º 321-B/90:não consolidado no DRE: confirme se está em vigor",
            "hist:cc:1022",
            "cpc:549",
        ])
        self.assertEqual(out["codes"], ["cc:1083", "cpc:549"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_scheduled_wording_and_undated_documents(self):
        out = self.node("""
        const data = { '549': ['in_force', '2026-12-09', 'Disposições', 'Decreto-Lei n.º 222/2026', { 'n-2': 'in_force' }, '2027-06-10'],
                       '1083': ['in_force', '2019-02-12', 'Fundamento', 'Lei n.º 13/2019', {}] };
        const c549 = { slug: 'cpc', key: '549', numero: '2', alinea: null };
        const c1083 = { slug: 'cc', key: '1083', numero: null, alinea: null };
        const dated = P.judge(c549, data, '2026-06-01', '2026-12-10');
        const undated = P.judge(c1083, data, '', '2026-12-10');
        console.log(JSON.stringify({ dated, undated, chips: P.summarize([{ ...undated }]).map((x) => x[1]) }));
        """)
        self.assertEqual(out["dated"]["state"], "scheduled")
        self.assertIn("Alteração agendada · efeitos a 10 jun 2027", out["dated"]["since"])
        self.assertNotIn("Alterado", out["dated"]["since"])
        self.assertEqual(out["undated"]["since"], "Redação de 12 fev 2019")
        self.assertFalse(any("sem alterações" in chip for chip in out["chips"]), out["chips"])

    def test_units_data_carry_the_effective_date_only_when_later(self):
        for path in (self.out / "data/units").glob("*.json"):
            for key, record in json.loads(path.read_text(encoding="utf-8")).items():
                if len(record) > 5:
                    self.assertGreater(record[5], AS_OF, (path.name, key))


if __name__ == "__main__":
    unittest.main()
