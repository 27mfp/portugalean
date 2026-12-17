"""The contributed readings and the web pages built from the committed reports."""

import gzip
import json
import re
import subprocess
import sys
import tempfile
import unittest
from functools import cache
from pathlib import Path

from ptlaw import paths, schema

sys.path.insert(0, str(paths.ROOT / "scripts"))
import make_site  # noqa: E402

CONTRIBUTED = paths.DATASETS_DIR / "reviews" / "contributed"


@cache
def candidates(snapshot: str) -> set[str]:
    """Ids a reading may be about: the candidates of the whole corpus, or of the nine codes."""
    nine = json.loads((paths.REPORTS_DIR / snapshot / "report.json").read_text(encoding="utf-8"))
    known = {defect["id"] for defect in nine["defects"]}
    everything = paths.REPORTS_DIR / f"{snapshot}-all" / "report.json.gz"
    if everything.exists():
        report = json.loads(gzip.decompress(everything.read_bytes()))
        known.update(defect["id"] for defect in report["defects"])
    return known


def problems(name: str, review: dict, known: set[str]) -> list[str]:
    """Why a contributed reading cannot be accepted; empty when it can."""
    found = schema.errors(review, schema.load("contributed_review"))
    if found:
        return found
    reviewer = review["reviewer"]
    if name != f"{review['finding']}.{reviewer['github']}.json":
        found.append(f"the file must be called {review['finding']}.{reviewer['github']}.json")
    if review["finding"] not in known:
        found.append(f"{review['finding']} is not a candidate of snapshot {review['snapshot']}")
    if reviewer["kind"] == "ai_agent" and not reviewer.get("model", "").strip():
        found.append("an AI agent must name its model")
    if not review["checked_against"]:
        found.append("no act was read: checked_against is empty")
    if len(review["note"].strip()) < 40:
        found.append("the note does not say what was read")
    return found


class Contributed(unittest.TestCase):
    GOOD = {
        "finding": "F-9ed284142f", "snapshot": "2026-12-10", "verdict": "confirmed",
        "note": "Código do Trabalho art. 463.º n.º 3 cites 'alínea e) do número anterior'; n.º 2 has no alíneas, the alínea is in n.º 1.",
        "reviewer": {"github": "someone", "kind": "lawyer", "name": "Someone"},
        "date": "2026-12-11", "checked_against": ["https://diariodarepublica.pt/dr/detalhe/lei/7-2009-602073"],
    }  # fmt: skip

    def test_what_a_reading_must_carry(self):
        known = candidates("2026-12-10")
        self.assertEqual(problems("F-9ed284142f.someone.json", self.GOOD, known), [])
        self.assertTrue(problems("F-9ed284142f.other.json", self.GOOD, known))
        for change in (
            {"finding": "F-0000000000"},  # not a candidate
            {"checked_against": []},
            {"checked_against": ["https://example.org/lei"]},  # not the Diário da República
            {"note": "looks right"},
            {"verdict": "true"},
            {"reviewer": {"github": "someone", "kind": "ai_agent"}},  # an agent that does not say which model
        ):
            review = {**self.GOOD, **change}
            self.assertTrue(problems(f"{review['finding']}.someone.json", review, known), change)

    def test_every_contributed_reading_is_acceptable(self):
        for path in sorted(CONTRIBUTED.glob("*/*.json")):
            review = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(path.parent.name, review.get("snapshot"), path)
            self.assertEqual(problems(path.name, review, candidates(path.parent.name)), [], path)


class Progress(unittest.TestCase):
    def test_the_bar_is_full_or_empty_only_when_the_reading_is(self):
        self.assertEqual(make_site.progress_bar(0, 2627), "░" * 30)
        self.assertEqual(make_site.progress_bar(2627, 2627), "█" * 30)
        self.assertEqual(make_site.progress_bar(1, 2627), "█" + "░" * 29)
        self.assertEqual(make_site.progress_bar(2626, 2627), "█" * 29 + "░")
        self.assertEqual(make_site.progress_bar(736, 2627), "█" * 8 + "░" * 22)

    def test_the_line_counts_who_read(self):
        candidates = [{"r": []}, {"r": [["ai", "confirmed", "a model"]]}, {"r": [["ai", "rejected", "a model"], ["lawyer", "rejected", "Someone"]]}, {"r": []}]
        line = make_site.readme_progress(candidates)
        self.assertIn("**50% read.** 2 of the 4 ", line)
        self.assertIn("2 by AI agents, 1 by people.", line)

    def test_only_what_is_between_the_marks_is_rewritten(self):
        start, end = make_site.PROGRESS_MARKS
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(f"# title\n\n{start}\nold\n{end}\n\nThe rest.\n", encoding="utf-8")
            make_site.write_progress(readme, "new")
            self.assertEqual(readme.read_text(encoding="utf-8"), f"# title\n\n{start}\nnew\n{end}\n\nThe rest.\n")
            readme.write_text("# title\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                make_site.write_progress(readme, "new")

    def test_the_readme_has_the_marks(self):
        readme = (paths.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual([readme.count(mark) for mark in make_site.PROGRESS_MARKS], [1, 1])


class Site(unittest.TestCase):
    def test_repeal_note_and_redirect_on_the_board_are_optional(self):
        full = json.loads((paths.REPORTS_DIR / "2026-12-10" / "report.json").read_text(encoding="utf-8"))
        defect = next(d for d in full["defects"] if d["rule"] == "repealed_target")
        full["defects"] = [defect]
        defect.pop("repeal_note", None)
        defect["as_published"] = None
        old, = make_site.board_data(full, {}, {})["candidates"]
        self.assertNotIn("repeal", old)
        url = "https://diariodarepublica.pt/dr/detalhe/decreto-legislativo-regional/15-2021-166099800"
        defect["repeal_note"] = {"url": url, "cited_article": "Artigo 28.º", "article": "Artigo 3.º", "act": None, "effective_date": None}
        offline, = make_site.board_data(full, {}, {})["candidates"]
        self.assertEqual(offline["repeal"]["redirects"], [])
        clause = {"article": "Artigo 61.º", "annex": "ANEXO", "text": "Quaisquer remissões para o regime jurídico do SERAM…"}
        defect["as_published"] = {"target": [{"url": "https://other.invalid", "possible_redirects": [clause]}, {"url": url, "possible_redirects": [clause]}]}
        current, = make_site.board_data(full, {}, {})["candidates"]
        note = current.pop("repeal")
        self.assertEqual(note["redirects"], [clause])
        self.assertEqual((note["cited_article"], note["article"]), ("Artigo 28.º", "Artigo 3.º"))
        self.assertEqual(current, old)

    def test_repeal_scope_uses_the_cited_act_and_keeps_the_published_words(self):
        # DL 178/99, art. 9.º: adjacent entries both name artigo 3.º.
        other = "g) Os artigos 2.º e 3.º do Decreto-Lei n.º 214/76, de 24 de Março;"
        line = ("h) O n.º 1 do artigo 3.º do Decreto-Lei n.º 3/74, de 8 de Janeiro, com a nova redacção "
                "dada pelo artigo 1.º do Decreto-Lei n.º 58/84, de 21 de Fevereiro, para os produtos do sector vitivinícola;")
        url = "https://diariodarepublica.pt/dr/detalhe/decreto-lei/178-1999-321573"
        evidence = {"target": [{"url": url, "repeal_clauses": [other, line]}]}
        self.assertEqual(make_site.repeal_scope(evidence, "Decreto-Lei n.º 3/74"), [[url, line]])
        self.assertEqual(make_site.repeal_scope(evidence, "Decreto-Lei n.º 214/76"), [])
        self.assertEqual(make_site.repeal_scope(evidence, "Lei n.º 3/74"), [])
        self.assertEqual(make_site.repeal_scope(evidence, "Decreto-Lei n.º 58/84"), [])
        self.assertEqual(make_site.repeal_scope(None, "Decreto-Lei n.º 3/74"), [])

    def test_repeal_exception_is_evidence_even_when_it_names_another_paragraph(self):
        line = "É revogado o Decreto-Lei n.º 33/2020, de 1 de julho, com exceção do n.º 5 do artigo 2.º"
        url = "https://diariodarepublica.pt/dr/detalhe/decreto-lei/70-c-2021-169269297"
        evidence = {"target": [{"url": url, "repeal_clauses": [line]}]}
        self.assertEqual(make_site.repeal_scope(evidence, "Decreto-Lei n.º 33/2020"), [[url, line]])

    def test_pages_are_built_from_the_committed_reports(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, str(paths.ROOT / "scripts" / "make_site.py"), "--out", out], check=True, capture_output=True)
            data = json.loads((Path(out) / "candidates.json").read_text(encoding="utf-8"))
            index = (Path(out) / "index.html").read_text(encoding="utf-8")
            board = (Path(out) / "quadro.html").read_text(encoding="utf-8")
        ids = [candidate["i"] for candidate in data["candidates"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), candidates(data["snapshot"]))
        nine = json.loads((paths.REPORTS_DIR / data["snapshot"] / "report.json").read_text(encoding="utf-8"))
        # The home page carries no finding of its own: the board has every one, and the findings
        # of the nine codes link their theorem in the committed Lean files.
        self.assertEqual(index.count('<article class="finding"'), 0)
        board_ids = {candidate["i"]: candidate for candidate in data["candidates"]}
        self.assertLessEqual({defect["id"] for defect in nine["defects"]}, set(board_ids))
        proved = {defect["id"] for defect in nine["defects"] if (defect["formal"] or {}).get("kernel_checked")}
        self.assertTrue(proved)
        for finding in proved:
            self.assertRegex(board_ids[finding].get("h", ""), r"/blob/main/verification/PtLaw/Data/\w+\.lean#L\d+$", finding)
            self.assertEqual(board_ids[finding]["l"], 1, finding)
        for defect in nine["defects"]:
            self.assertEqual(board_ids[defect["id"]]["v"], int(defect["classification"] == "verified_structural_defect"), defect["id"])
        # Only candidates with a project verdict or a contributed reading appear as read.
        read = {candidate["i"] for candidate in data["candidates"] if candidate["r"]}
        contributed = {path.name.split(".")[0] for path in (CONTRIBUTED / data["snapshot"]).glob("F-*.json")}
        self.assertEqual(read, {defect["id"] for defect in nine["defects"] if defect["review"]} | contributed)
        # "${...}" is the board's own JavaScript; a bare "{name[" would be Python that was never formatted.
        self.assertIsNone(re.search(r"(?<!\$)\{[a-z_]+\[", index + board), "an unformatted placeholder was written to a page")
        self.assertIn("candidates.js", board)
        # The portal is reached from the first screen and from the menu of both pages.
        self.assertEqual(index.count('href="lei/"'), 2)
        self.assertEqual(board.count('href="lei/"'), 1)


if __name__ == "__main__":
    unittest.main()
