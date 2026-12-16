"""Contribution links: every prefilled value matches the issue form it opens (as the review
page's do), and the machine-readable block validates against its schema."""

import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ptlaw import paths, schema
from ptlaw.analysis.pipeline import extract_and_resolve
from tests.support import AS_OF, Workspace, quiet

PORTAL = Path(__file__).resolve().parent.parent / "portal"
sys.path.insert(0, str(PORTAL))
import build as portal  # noqa: E402
from features import contribute  # noqa: E402

ISSUE = re.compile(r'href="(https://github\.com/[^"]+/issues/new\?template=[^"]+)"')


def issues(text: str) -> list[tuple[str, dict[str, str]]]:
    """(form, params) of every issue link in a page."""
    out = []
    for href in ISSUE.findall(text):
        query = parse_qs(urlsplit(html.unescape(href)).query)
        params = {k: v[0] for k, v in query.items()}
        out.append((params.pop("template"), params))
    return out


class Contribute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = Workspace().__enter__()
        cls.addClassCleanup(cls.ws.__exit__)
        extract_and_resolve(log=quiet)
        cls.out = Path(tempfile.mkdtemp(prefix="contribute-test-")) / "lei"
        cls.addClassCleanup(shutil.rmtree, cls.out.parent, True)
        portal.build(paths.DB_PATH, AS_OF, cls.out)

    def check_links(self, page: Path) -> int:
        links = [x for x in issues(page.read_text(encoding="utf-8")) if x[0] in (contribute.CITATION_FORM, contribute.SUBJECT_FORM)]
        for form, params in links:
            fields = contribute.form_fields(form)
            for key, value in params.items():
                if key == "title":
                    continue
                self.assertIn(key, fields, f"{page.name}: {form} has no field {key}")
                if fields[key]:
                    self.assertIn(value, fields[key], f"{page.name}: {key}={value!r} is not an option of {form}")
            data = json.loads(params["data"])
            self.assertEqual(schema.errors(data, schema.load("contribution")), [], params["data"])
            self.assertEqual(data["as_of"], AS_OF)
            self.assertTrue((self.out / data["page"]).exists(), data["page"])
        return len(links)

    def test_the_forms_have_the_fields_the_pages_fill(self):
        self.assertEqual(len(contribute.options(contribute.CITATION_FORM, "kind")), len(contribute.ARTICLE_KINDS))
        self.assertEqual(len(contribute.options(contribute.SUBJECT_FORM, "action")), len(contribute.SUBJECT_ACTIONS))
        self.assertIn("norma do OE", contribute.options(contribute.SUBJECT_FORM, "role"))
        for form in (contribute.CITATION_FORM, contribute.SUBJECT_FORM):
            self.assertIn("data", contribute.form_fields(form))
        # The existing form reads the same way through the general reader.
        self.assertEqual(contribute.form_fields("contest-finding.yml")["verdict"], portal.issue_options("verdict"))

    def test_article_pages_offer_three_forms(self):
        # Código Civil, art. 1937.º: without scripts, the three links open the empty form.
        text = (self.out / "cc" / "1937.html").read_text(encoding="utf-8")
        self.assertIn("Melhorar esta página", text)
        self.assertIn('data-article="pt/dec-lei/47344/1966#b1/art-1937"', text)
        self.assertEqual(re.findall(r'data-kind="([a-z_]+)"', text), [k for k, _ in contribute.ARTICLE_KINDS])
        self.assertIn('src="../assets/contribute.js"', text)

    def test_article_links_in_python_match_the_forms(self):
        c = portal.Corpus(paths.DB_PATH, AS_OF)
        article = c.provisions["pt/dec-lei/47344/1966#b1/art-1937"]
        for kind, _ in contribute.ARTICLE_KINDS:
            page = self.out / "x.html"
            page.write_text(f'<a href="{html.escape(contribute.article_link(c, article, kind))}">', encoding="utf-8")
            self.assertEqual(self.check_links(page), 1)
            page.unlink()

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_script_builds_the_same_links_as_python(self):
        c = portal.Corpus(paths.DB_PATH, AS_OF)
        article = c.provisions["pt/dec-lei/47344/1966#b1/art-1937"]
        text = (self.out / "cc" / "1937.html").read_text(encoding="utf-8")
        box = re.search(r'<section class="improve"[^>]*>', text).group(0)
        attrs = {k: html.unescape(v) for k, v in re.findall(r'data-([a-z]+)="([^"]*)"', box)}
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        const links = {json.dumps([k for k, _ in contribute.ARTICLE_KINDS])}.map((kind) => ({{ dataset: {{ kind }}, href: '' }}));
        const box = {{ dataset: {json.dumps(attrs)}, querySelectorAll: () => links }};
        globalThis.document = {{ querySelectorAll: () => [box] }};
        eval(readFileSync({json.dumps(str(self.out / "assets" / "contribute.js"))}, 'utf8'));
        console.log(JSON.stringify(links.map((a) => a.href)));
        """
        hrefs = json.loads(subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", check=True).stdout)
        for (kind, _), href in zip(contribute.ARTICLE_KINDS, hrefs):
            expected = parse_qs(urlsplit(contribute.article_link(c, article, kind)).query)
            got = parse_qs(urlsplit(href).query)
            self.assertEqual(got, expected, kind)

    def test_every_subject_link_matches_its_form(self):
        pages = list((self.out / "materias").glob("*.html"))
        self.assertTrue(pages)
        total = sum(self.check_links(p) for p in pages)
        self.assertGreater(total, 0)

    def test_the_site_sends_nothing_itself(self):
        # Links only: no form posts, no script that calls out.
        text = (self.out / "cc" / "1937.html").read_text(encoding="utf-8")
        script = (self.out / "assets" / "contribute.js").read_text(encoding="utf-8")
        self.assertNotIn("fetch(", script)
        self.assertNotIn("XMLHttpRequest", script)
        improve = text[text.index('class="improve"'):text.index("</section>", text.index('class="improve"'))]
        self.assertNotIn("<form", improve)
        self.assertNotIn("fetch(", improve)


if __name__ == "__main__":
    unittest.main()
