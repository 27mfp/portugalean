"""Counts should agree with the rows even when the report passes its schema."""

import copy
import gzip
import io
import json
import shutil
import sqlite3
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from ptlaw import paths, schema
from ptlaw.analysis.findings import analyze
from ptlaw.analysis.pipeline import extract_and_resolve
from ptlaw.reports.build import build_reports, collect
from ptlaw.verification.leangen import generate
from scripts.check_counts import check_counts, check_report
from tests.support import AS_OF, FIXTURE, Workspace, quiet


class ReportCounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ws = Workspace().__enter__()
        cls.addClassCleanup(ws.__exit__)
        extract_and_resolve(log=quiet)
        analyze(log=quiet)
        cls.report, cls.rows = collect()
        cls.db = ws.db()
        cls.addClassCleanup(cls.db.close)

    def test_checked_with_and_without_source_rows(self):
        check_report(self.report, AS_OF)
        check_report(self.report, AS_OF, db=self.db)
        check_report(self.report, AS_OF, db=self.db, findings=reversed(self.rows))

    def test_one_extra_reference_passes_the_schema(self):
        report = copy.deepcopy(self.report)
        report["counts"]["references"] += 1
        schema.check(report, "report")
        with self.assertRaisesRegex(ValueError, "references"):
            check_report(report, AS_OF)

    def test_each_published_count_is_checked_against_the_rows(self):
        for key, counts in self.report["counts"].items():
            for bucket in counts if isinstance(counts, dict) else [None]:
                report = copy.deepcopy(self.report)
                if bucket is None:
                    report["counts"][key] += 1
                else:
                    report["counts"][key][bucket] += 1
                with self.subTest(key=key, bucket=bucket), self.assertRaises(ValueError):
                    check_report(report, AS_OF, db=self.db, findings=self.rows)

    def test_bucket_swap_preserving_totals_and_classifications(self):
        report = copy.deepcopy(self.report)
        status = report["counts"]["by_status"]
        status["not_ingested"] -= 1
        status["unverifiable_structure"] += 1
        # Both statuses contribute to missing_source_data. Only the snapshot can tell.
        check_report(report, AS_OF)
        with self.assertRaisesRegex(ValueError, "by_status"):
            check_report(report, AS_OF, db=self.db, findings=self.rows)

    def test_transfer_between_instruments(self):
        report = copy.deepcopy(self.report)
        first, second = report["coverage"]["instruments"][:2]
        first["references"] += 1
        second["references"] -= 1
        with self.assertRaisesRegex(ValueError, "references"):
            check_report(report, AS_OF, db=self.db, findings=self.rows)

    def test_missing_and_duplicate_findings(self):
        for kind in ("reference", "data"):
            first, second = [i for i, row in enumerate(self.rows) if row["kind"] == kind][:2]
            for duplicate in (True, False):
                rows = self.rows.copy()
                if duplicate:
                    rows[first] = rows[second]
                else:
                    rows.pop(first)
                with self.subTest(kind=kind, duplicate=duplicate), self.assertRaises(ValueError):
                    check_report(self.report, AS_OF, db=self.db, findings=rows)

    def test_counts_are_nonnegative_integers(self):
        for invalid in (False, 0.0, -1, "0"):
            report = copy.deepcopy(self.report)
            report["counts"]["historical"] = invalid
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "historical"):
                check_report(report, AS_OF)

    def test_data_issues_are_counted_once_per_distinct_issue(self):
        self.addCleanup(self.db.rollback)
        self.db.execute("INSERT INTO extraction_issue SELECT * FROM extraction_issue LIMIT 1")
        check_report(self.report, AS_OF, db=self.db, findings=self.rows)

    def test_removing_an_issue_and_adjusting_the_total_is_still_wrong(self):
        rows = self.rows.copy()
        issue = next(row for row in rows if row["kind"] == "data")
        rows.remove(issue)
        report = copy.deepcopy(self.report)
        report["counts"]["data_anomalies"][issue["rule"]] -= 1
        with self.assertRaisesRegex(ValueError, "missing findings"):
            check_report(report, AS_OF, db=self.db, findings=rows)

    def test_orphaned_records_cannot_disappear_in_a_join(self):
        self.addCleanup(self.db.rollback)
        self.db.execute("UPDATE reference SET target_id='absent' WHERE status='resolved'")
        with self.assertRaisesRegex(ValueError, "both articles"):
            check_report(self.report, AS_OF, db=self.db)
        self.db.rollback()
        # Exercise the broken join even on SQLite builds that enforce foreign keys.
        self.db.execute("PRAGMA defer_foreign_keys=ON")
        self.db.execute("UPDATE reference SET source_id='absent' WHERE status='resolved'")
        with self.assertRaisesRegex(ValueError, "source instrument"):
            check_report(self.report, AS_OF, db=self.db)

    def test_proof_flags_must_be_boolean(self):
        report = copy.deepcopy(self.report)
        report["defects"][0]["formal"]["kernel_checked"] = 0
        with self.assertRaisesRegex(ValueError, "kernel_checked"):
            check_report(report, AS_OF)

    def test_ranked_candidates_and_checked_proofs_are_different_counts(self):
        for field in ("rank", "id", "classification", "rule", "formal"):
            report = copy.deepcopy(self.report)
            first, second = report["defects"][:2]
            if field == "formal":
                first["formal"]["kernel_checked"] = True
            elif field == "classification":
                first[field] = "verified_structural_defect"
            elif field == "rule":
                first[field] = "suspended_target"
            else:
                first[field] = second[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_report(report, AS_OF)

    def test_snapshot_date_must_match(self):
        with self.assertRaisesRegex(ValueError, "snapshot"):
            check_report(self.report, "2000-01-01")


class PublishedFiles(unittest.TestCase):
    def setUp(self):
        ws = Workspace().__enter__()
        self.addCleanup(ws.__exit__)
        shutil.copytree(FIXTURE, paths.SNAPSHOTS_DIR / AS_OF)
        extract_and_resolve(log=quiet)
        generate(log=quiet)
        analyze(log=quiet)
        self.folder = build_reports(log=quiet)
        self.full = self.folder.with_name(f"{AS_OF}-all") / "report.json.gz"
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def test_offline_with_an_unrelated_working_database(self):
        paths.DB_PATH.write_bytes(b"untouched")
        with patch("socket.socket.connect", side_effect=AssertionError("network access")):
            check_counts(AS_OF)
        self.assertEqual(paths.DB_PATH.read_bytes(), b"untouched")
        self.assertIn("no full report", self.output.getvalue())

    def test_partial_full_run_and_wrong_compressed_total(self):
        self.full.parent.mkdir()
        report = json.loads((self.folder / "report.json").read_bytes())
        self.full.write_bytes(gzip.compress(json.dumps(report).encode()))
        check_counts(AS_OF)
        self.assertIn("without --full-db", self.output.getvalue())
        check_counts(AS_OF, paths.DB_PATH)
        report["counts"]["references"] += 1
        self.full.write_bytes(gzip.compress(json.dumps(report).encode()))
        with self.assertRaisesRegex(ValueError, "references"):
            check_counts(AS_OF)

    def test_missing_full_db_is_never_created(self):
        self.full.parent.mkdir()
        self.full.write_bytes(gzip.compress((self.folder / "report.json").read_bytes()))
        missing = paths.BUILD_DIR / "missing.sqlite"
        with self.assertRaises(sqlite3.OperationalError):
            check_counts(AS_OF, missing)
        self.assertFalse(missing.exists())

    def test_truncated_findings_are_not_a_successful_empty_run(self):
        path = self.folder / "findings.jsonl.gz"
        path.write_bytes(path.read_bytes()[:-4])
        with self.assertRaises(EOFError):
            check_counts(AS_OF)
