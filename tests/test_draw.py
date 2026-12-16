from __future__ import annotations

import unittest

from ptlaw import draw

AS_OF = "2026-12-10"


class Draw(unittest.TestCase):
    def test_the_rank_hashes_the_id_without_its_prefix(self):
        self.assertEqual(draw.rank("F-3bf4a039d5"), "058c2d5c8c0ea83476733df9985d3283013adc8106f6ad98781af15df8bea241")

    def test_the_seventh_sample_split_comes_from_the_board(self):
        counts = {"nonexistent_target": 777, "repealed_target": 1156, "repealed_act": 688}
        self.assertEqual(draw.shares(counts, 50), {"nonexistent_target": 15, "repealed_target": 22, "repealed_act": 13})

    def test_each_kind_gives_its_unread_candidates_in_rank_order(self):
        board = [{"id": f"F-000000000{i}", "rule": "repealed_target" if i <= 4 else "repealed_act"} for i in range(1, 9)]
        drawn = [c["id"] for c in draw.draw(board, {"F-0000000002", "F-0000000005"}, 4)]
        self.assertEqual(drawn, ["F-0000000003", "F-0000000001", "F-0000000008", "F-0000000006"])

    def test_readings_in_a_pull_request_are_skipped(self):
        files = [
            {"filename": f"datasets/reviews/contributed/{AS_OF}/F-3bf4a039d5.someone.json", "status": "added"},
            {"filename": f"datasets/reviews/contributed/{AS_OF}/F-1052728494.someone.json", "status": "removed"},
            {"filename": "datasets/reviews/contributed/2027-01-01/F-aaaaaaaaaa.someone.json", "status": "added"},
            {"filename": "README.md", "status": "modified"},
        ]
        self.assertEqual(draw.findings_in(files, AS_OF), {"F-3bf4a039d5"})


if __name__ == "__main__":
    unittest.main()
