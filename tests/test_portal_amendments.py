"""The act pages of the portal, built from the committed results (datasets/amendments) with no database:
the callout of citations left behind, the redline with moved units, and a clean skip without data."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from ptlaw import paths

PORTAL = Path(__file__).resolve().parent.parent / "portal"
sys.path.insert(0, str(PORTAL))
import build as portal  # noqa: E402

portal.features.load()
from features import amendments  # noqa: E402

C = SimpleNamespace(provisions={}, instruments={})  # no database: links fall back to plain text


def act(name):
    return next(d for d in amendments.load(paths.DATASETS_DIR / "amendments") if d["_file"] == name)


class Pages(unittest.TestCase):
    def test_the_page_of_lei_29_2026_calls_out_the_citation_and_suggests_the_new_number(self):
        html = amendments.page(C, act("lei-29-2026"))
        self.assertIn('<div class="imp"><h2>Importante</h2>', html)
        self.assertIn("sugestão automática — por verificar", html)
        self.assertIn("<mark>n.º 3 do artigo anterior</mark>", html)
        self.assertIn("n.º 4 do Artigo 1425.º", html)
        self.assertIn('<span class="mv">antes n.º 3</span>', html)
        self.assertIn("<ins>", html)

    def test_the_page_of_lei_49_2018_marks_spelling_apart_from_changes(self):
        html = amendments.page(C, act("lei-49-2018"))
        self.assertIn("n.º 2 do Artigo 2192.º", html)
        self.assertIn('class="ort"', html)
        self.assertIn("unidades sem alteração", html)

    def test_counts_agree_in_number_and_zero_parts_are_left_out(self):
        d = copy.deepcopy(act("lei-29-2026"))
        code = d["codes"][0]
        code["summary"]["citations_not_checked"] = 1
        html = amendments.page(C, d)
        self.assertIn("1 remissão que o diploma não alterou e que aponta", html)
        self.assertIn("<b>1 deixada para trás</b>", html)
        self.assertIn("1 não verificada", html)
        self.assertNotIn("1 deixadas", html)
        self.assertNotIn("0 reescritas", html)
        self.assertNotIn("0 revogadas", html)
        behind = [x for x in code["citations"] if x["class"] == "left_behind"]
        code["citations"] += copy.deepcopy(behind)
        code["summary"]["citations_left_behind"] = 2
        code["summary"]["citations_not_checked"] = 2
        html = amendments.page(C, d)
        self.assertIn("2 remissões que o diploma não alterou e que apontam", html)
        self.assertIn("2 deixadas para trás", html)
        self.assertIn("2 não verificadas", html)

    def test_the_reason_of_a_cited_article_changed_later_is_worded(self):
        d = copy.deepcopy(act("lei-49-2018"))
        d["codes"][0]["summary"]["citations_not_checked_by_reason"] = {"cited_changed_later": 2}
        self.assertIn("2 (o artigo citado foi alterado depois do diploma)", amendments.page(C, d))

    def test_the_redline_of_a_diff_has_both_sides(self):
        segs = [["eq", "a ", "a "], ["sp", "acção", "ação"], ["del", " velha", ""], ["ins", "", " nova"]]
        self.assertIn("<del> velha</del>", amendments.red(segs))
        self.assertNotIn("nova", amendments.red(segs, "old"))
        self.assertNotIn("velha", amendments.red(segs, "new"))


class Without(unittest.TestCase):
    def test_no_data_writes_nothing(self):
        saved = amendments.AMENDMENTS
        with tempfile.TemporaryDirectory() as tmp:
            amendments.AMENDMENTS = Path(tmp) / "none"
            try:
                amendments.write(C, Path(tmp))
            finally:
                amendments.AMENDMENTS = saved
            self.assertEqual(list(Path(tmp).iterdir()), [])


class Linking(unittest.TestCase):
    """The section on alteracoes.html is inserted at a mark in the lawyer feature's markup; without the mark the build must fail."""

    def write(self, html):
        with tempfile.TemporaryDirectory() as tmp:
            if html is not None:
                (Path(tmp) / "alteracoes.html").write_text(html, encoding="utf-8")
            amendments.write(C, Path(tmp))
            return (Path(tmp) / "alteracoes.html").read_text(encoding="utf-8")

    def test_the_section_is_inserted_before_the_mark(self):
        html = self.write(f"<main>{amendments.LINK_MARK}Feeds</main>")
        self.assertIn("Remissões deixadas para trás", html)
        self.assertIn("alteracoes/lei-29-2026.html", html)
        self.assertLess(html.index("Remissões deixadas para trás"), html.index(amendments.LINK_MARK))

    def test_a_missing_or_repeated_mark_fails(self):
        for html in ("<main>sem marca</main>", f"{amendments.LINK_MARK}{amendments.LINK_MARK}", None):
            with self.assertRaises(RuntimeError, msg=html):
                self.write(html)

    def test_the_mark_is_the_one_the_lawyer_feature_writes(self):
        source = (PORTAL / "features" / "lawyer.py").read_text(encoding="utf-8")
        self.assertEqual(source.count(amendments.LINK_MARK), 1)


if __name__ == "__main__":
    unittest.main()
