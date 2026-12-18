#!/usr/bin/env python3
"""Check published counts without regenerating the reports or touching the working database.

The nine-code snapshot and findings are in the repository. For the compressed full
report we can check the arithmetic offline. Pass --full-db to recount its rows too.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sqlite3
import sys
import tempfile
import zlib
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ptlaw import paths, schema
from ptlaw.analysis import model as M
from ptlaw.analysis.pipeline import extract_and_resolve
from ptlaw.cli import DEFAULT_AS_OF
from ptlaw.ingestion.export import SCHEMA_ID, TABLES, import_snapshot

CHANGED = "resolved_references_whose_target_article_changed_after_the_citing_article"
PENDING = "resolved_references_to_a_provision_whose_repeal_is_published"
BREAKDOWNS = ("by_status", "findings_by_classification", "defect_candidates_by_rule", "data_anomalies")


def expect(label: str, reported, counted) -> None:
    if reported == counted:
        return
    # Name the differing category instead of printing two long breakdowns.
    if isinstance(reported, dict) and isinstance(counted, dict):
        for key in sorted(reported.keys() | counted.keys()):
            expect(f"{label}.{key}", reported.get(key, "<missing>"), counted.get(key, "<missing>"))
    raise ValueError(f"{label}: got {reported!r}, expected {counted!r}")


def number(label: str, value) -> int:
    # JSON booleans and floating-point numbers can compare equal to integers.
    if type(value) is not int or value < 0:
        raise ValueError(f"{label}: expected a nonnegative integer, got {value!r}")
    return value


def kernel_checked(key: str, formal: dict | None, audited: bool) -> bool:
    if formal is None:
        return False
    flag = formal["kernel_checked"]
    if not isinstance(flag, bool) or flag != (bool(formal["theorem"]) and audited):
        raise ValueError(f"{key}: invalid kernel_checked evidence")
    return flag


def check_coverage(coverage: dict, counts: dict) -> None:
    instruments = coverage["instruments"]
    size = len(instruments)
    expect("coverage.instruments_ingested", number("instruments_ingested", coverage["instruments_ingested"]), size)
    expect("counts.instruments", counts["instruments"], size)
    expect("distinct instruments", len({i["id"] for i in instruments}), size)
    expect("distinct instrument slugs", len({i["slug"] for i in instruments}), size)
    for field in ("provisions", "articles", "references", "resolved"):
        expect(f"counts.{field}", counts[field], sum(number(f"{i['id']}.{field}", i[field]) for i in instruments))
    for i in instruments:
        active = number("articles_in_force", i["articles_in_force"])
        if not active <= i["articles"] <= i["provisions"] or i["resolved"] > i["references"]:
            raise ValueError(f"{i['id']}: inconsistent coverage")


def check_report(report: dict, as_of: str, *, db: sqlite3.Connection | None = None, findings=None) -> None:
    """Check independent breakdowns within one report, then the source rows if available."""
    schema.check(report, "report")
    expect("snapshot", report["snapshot"], as_of)
    counts = report["counts"]
    for key in BREAKDOWNS:
        if not isinstance(counts.get(key), dict):
            raise ValueError(f"counts.{key}: expected a breakdown")
        for name, count in counts[key].items():
            number(f"counts.{key}.{name}", count)
    for key, value in counts.items():
        if key not in BREAKDOWNS:
            number(f"counts.{key}", value)
    check_coverage(report["coverage"], counts)
    status = Counter(counts["by_status"])
    expect("counts.references", counts["references"], sum(status.values()))
    for key in (M.RESOLVED, M.TARGET_MISSING, M.AMBIGUOUS, M.HISTORICAL):
        expect(f"counts.{key}", counts[key], status[key])
    key = "resolved_to_a_repealed_or_suspended_provision"
    expect(f"counts.{key}", counts[key], status[M.RESOLVED_REVOKED] + status[M.RESOLVED_SUSPENDED])
    unresolved = (M.NOT_INGESTED, M.EXTERNAL_NAMED, M.EU, M.UNVERIFIABLE, M.UNSUPPORTED, M.PARSER_ERROR)
    expect("counts.unresolved", counts["unresolved"], sum(status[k] for k in unresolved))
    expect(PENDING, counts[PENDING], sum(number("pending_repeals.references", row["references"]) for row in report["pending_repeals"]))
    repealed = sum(number("repealed_acts_still_cited.references", row["references"]) for row in report["repealed_acts_still_cited"])
    expect("repealed_acts_still_cited", repealed, counts["defect_candidates_by_rule"].get(M.REPEALED_ACT, 0))
    if max(counts[CHANGED], counts[PENDING]) > counts["resolved"]:
        raise ValueError("references to amended or pending repeal provisions exceed resolved references")
    audited = report["lean"]["build_and_audit_passed"]
    if not isinstance(audited, bool):
        raise ValueError("lean.build_and_audit_passed must be a boolean")
    check_candidates(report["defects"], counts, status, audited)
    check_summaries(report)
    if db is not None:
        check_database(report, db, findings)
    elif findings is not None:
        raise ValueError("checking individual findings requires the matching database")


def check_summaries(report: dict) -> None:
    review = report["review"]
    expect("review.findings_reviewed", number("findings_reviewed", review["findings_reviewed"]),
           sum(number(key, value) for key, value in review["verdicts"].items()))
    for name in ("resolved_sample", "resolved_sample_whole_corpus"):
        sample = review.get(name)
        if sample:
            expect(name, number("checked", sample["checked"]), sum(number(k, sample[k]) for k in ("correct", "incorrect")))

    # Lean groups references by destination or proof at the source. Compare
    # totals across instruments, not each instrument's outgoing references.
    lean = report["lean"]
    if lean["build_and_audit_passed"]:
        # An empty instrument can have no entry in the proof manifest.
        encoded = [row["lean"] for row in report["coverage"]["instruments"]
                   if row["provisions"] or row["lean"]["provisions_encoded"] is not None]
        if not isinstance(lean["references_not_encodable"], list):
            raise ValueError("lean.references_not_encodable must be a list")
        expect("lean.provisions_encoded", number("provisions_encoded", lean["provisions_encoded"]),
               sum(number("provisions_encoded", row["provisions_encoded"]) for row in encoded))
        expect("lean provisions", lean["provisions_encoded"] + number("provisions_not_encoded", lean["provisions_not_encoded"]),
               report["counts"]["provisions"])
        checked = sum(number("references_checked", row["references_checked"]) for row in encoded)
        expect("lean references", checked + len(lean["references_not_encodable"]),
               report["counts"]["resolved"] + report["counts"]["defect_candidates"])


def check_candidates(defects: list[dict], counts: dict, status: Counter, audited: bool) -> None:
    # Every reference except a successful resolution has one finding. Only
    # candidates have a rank, including those rejected after manual review.
    classes = Counter()
    candidate_status = Counter()
    checked = 0
    for rank, row in enumerate(defects, 1):
        uid = row["id"]
        expect(f"{uid}.rank", number("rank", row["rank"]), rank)
        kind = row["resolution"]["status"]
        if kind not in M.DEFECT_RULES or row["classification"] not in (M.VERIFIED_DEFECT, M.POTENTIAL_DEFECT, M.REJECTED):
            raise ValueError(f"{uid}: invalid candidate status or classification")
        if row["rule"] == M.REPEALED_ACT:
            expect(f"{uid}.status", kind, M.RESOLVED_REVOKED)
        else:
            expect(f"{uid}.rule", row["rule"], M.DEFECT_RULES[kind])
        candidate_status[kind] += 1
        classes[row["classification"]] += 1
        proved = kernel_checked(uid, row["formal"], audited)
        if row["classification"] == M.VERIFIED_DEFECT and not proved:
            raise ValueError(f"{uid}: verified defect without a checked theorem")
        checked += proved
    expect("distinct candidate ids", len({d["id"] for d in defects}), len(defects))
    expect("counts.defect_candidates", counts["defect_candidates"], len(defects))
    expect("counts.defect_candidates_by_rule", counts["defect_candidates_by_rule"], dict(Counter(d["rule"] for d in defects)))
    expect("counts.mechanically_verified_findings", counts["mechanically_verified_findings"], checked)
    expect("counts.verified_structural_defects", counts["verified_structural_defects"], classes[M.VERIFIED_DEFECT])
    for key in M.DEFECT_RULES:
        expect(f"counts.by_status.{key}", status[key], candidate_status[key])
    for key, total in status.items():
        if key in M.STATUS_TO_CLASS:
            classes[M.STATUS_TO_CLASS[key]] += total
        elif key != M.RESOLVED and key not in M.DEFECT_RULES:
            raise ValueError(f"unknown reference status {key!r}")
    expect("counts.findings_by_classification", counts["findings_by_classification"], dict(classes))


def check_database(report: dict, db: sqlite3.Connection, findings) -> None:
    """Match the report to source instruments and join each finding to its evidence."""
    counts = report["counts"]
    instruments = {i["id"]: i for i in report["coverage"]["instruments"]}
    slugs = dict(db.execute("SELECT id, slug FROM instrument"))
    expect("instrument dates", {r[0] for r in db.execute("SELECT DISTINCT as_of FROM instrument")}, {report["snapshot"]})
    if slugs != {key: i["slug"] for key, i in instruments.items()}:
        raise ValueError("instrument ids or slugs differ from the database")
    expect("counts.provisions", counts["provisions"], db.execute("SELECT count(*) FROM provision").fetchone()[0])
    for key, provisions, articles, active in db.execute("""
        SELECT i.id, count(p.id), count(*) FILTER (WHERE p.kind='artigo'),
               count(*) FILTER (WHERE p.kind='artigo' AND p.status='in_force')
        FROM instrument i LEFT JOIN provision p ON p.instrument_id = i.id GROUP BY i.id
    """):
        for field, value in (("provisions", provisions), ("articles", articles), ("articles_in_force", active)):
            expect(f"{key}.{field}", instruments[key][field], value)

    by_source = {key: Counter() for key in instruments}
    status = Counter()
    missing = {}
    for uid, key, kind in db.execute("""
        SELECT r.uid, p.instrument_id, r.status FROM reference r LEFT JOIN provision p ON p.id = r.source_id
    """):
        if key not in by_source:
            raise ValueError(f"{uid}: reference without a source instrument")
        status[kind] += 1
        by_source[key][kind] += 1
        if kind != M.RESOLVED:
            missing[uid] = kind
    expect("counts.by_status", counts["by_status"], dict(status))
    for key, values in by_source.items():
        expect(f"{key}.references", instruments[key]["references"], values.total())
        expect(f"{key}.resolved", instruments[key]["resolved"], values[M.RESOLVED])

    # The version and the repeal notice belong to the enclosing article.
    resolved, changed, pending = db.execute("""
        SELECT count(*),
               count(*) FILTER (WHERE t.article_id != a.id AND ta.version_date > a.version_date),
               count(*) FILTER (WHERE ta.status = 'in_force' AND ta.repealed_on IS NOT NULL)
        FROM reference r JOIN provision a ON a.id = r.source_article_id
        JOIN provision t ON t.id = r.target_id JOIN provision ta ON ta.id = coalesce(t.article_id, t.id)
        WHERE r.status = 'resolved'
    """).fetchone()
    expect("resolved references with both articles", resolved, counts["resolved"])
    expect(CHANGED, counts[CHANGED], changed)
    expect(PENDING, counts[PENDING], pending)

    if findings is None:
        findings = database_findings(db)
    check_findings(report, findings, missing, db)


def database_findings(db: sqlite3.Connection):
    for key, kind, classification, rule, rank, evidence in db.execute("SELECT id, kind, classification, rule, rank, evidence FROM finding"):
        yield dict(id=key, kind=kind, classification=classification, rule=rule, rank=rank, evidence=json.loads(evidence))


def check_findings(report: dict, findings, missing: dict, db: sqlite3.Connection) -> None:
    # Repeated labels can produce the same extraction issue several times.
    issues = {tuple(row) for row in db.execute("SELECT instrument_id, provision_id, code, detail FROM extraction_issue")}
    counts = report["counts"]
    classes, anomalies = Counter(), Counter()
    seen = set()
    ranked = {d["id"]: d for d in report["defects"]}
    for row in findings:
        key, evidence = row["id"], row["evidence"]
        if key in seen:
            raise ValueError(f"duplicate finding {key}")
        seen.add(key)
        expect(f"{key}.snapshot", evidence["snapshot"], report["snapshot"])
        if row["kind"] == "data":
            issue = (evidence["instrument"], evidence["provision"], row["rule"], evidence["detail"])
            if issue not in issues or row["rank"] is not None:
                raise ValueError(f"{key}: unexpected data finding")
            digest = hashlib.sha256("|".join(map(str, issue)).encode()).hexdigest()[:10]
            expect(f"{key}.id", key, f"D-{digest}")
            issues.remove(issue)
            anomalies[row["rule"]] += 1
            continue
        expect(f"{key}.kind", row["kind"], "reference")
        uid = evidence["reference_uid"]
        expect(f"{key}.id", key, f"F-{uid}")
        kind = missing.pop(uid, None)
        expect(f"{key}.status", evidence["resolution"]["status"], kind)
        if kind in M.DEFECT_RULES:
            if key not in ranked:
                raise ValueError(f"{key}: missing ranked candidate")
            expect(f"{key}.status", ranked[key]["resolution"]["status"], kind)
            for field in ("rank", "classification", "rule"):
                expect(f"{key}.{field}", ranked[key][field], row[field])
            kernel_checked(key, evidence["formal"], report["lean"]["build_and_audit_passed"])
            expect(f"{key}.formal", ranked[key]["formal"], evidence["formal"])
        else:
            expect(f"{key}.rank", row["rank"], None)
            expect(f"{key}.rule", row["rule"], kind)
            expect(f"{key}.classification", row["classification"], M.STATUS_TO_CLASS[kind])
        classes[row["classification"]] += 1
    if missing or issues:
        raise ValueError(f"missing findings for {len(missing)} references and {len(issues)} data issues")
    expect("counts.findings_by_classification", counts["findings_by_classification"], dict(classes))
    expect("counts.data_anomalies", counts["data_anomalies"], dict(anomalies))


def read_findings(lines):
    for line in lines:
        row = json.loads(line)
        schema.check(row, "finding", where=row["id"])
        yield row


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def check_counts(as_of: str, full_db: Path | None = None) -> None:
    expect("snapshot date", as_of, date.fromisoformat(as_of).isoformat())
    folder = paths.REPORTS_DIR / as_of
    print(f"Checking {folder.name}/report.json against the snapshot and findings", flush=True)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ptlaw.sqlite"
        manifest = import_snapshot(as_of, db_path=path, log=lambda _: None)
        expect("snapshot schema", manifest["schema"], SCHEMA_ID)
        expect("snapshot date", manifest["as_of"], as_of)
        expect("snapshot files", set(manifest["files"]), {f"{table}.jsonl.gz" for table in TABLES})
        extract_and_resolve(db_path=path, log=lambda _: None)
        with closing(read_only(path)) as db, gzip.open(folder / "findings.jsonl.gz", "rt", encoding="utf-8") as lines:
            check_report(report, as_of, db=db, findings=read_findings(lines))
    print(f"{folder.name}: counts match the rebuilt references and saved findings")

    full = paths.REPORTS_DIR / f"{as_of}-all" / "report.json.gz"
    if not full.parent.exists() and full_db is None:
        print(f"{full.parent.name}: no full report to check")
        return
    print(f"Checking {full.parent.name}/report.json.gz", flush=True)
    with gzip.open(full, "rt", encoding="utf-8") as stream:
        full_report = json.load(stream)
    if full_report == report:
        print(f"Warning: {full.parent.name} is identical to {folder.name}. Check the full snapshot selection.")
    if full_db is None:
        check_report(full_report, as_of)
        print(f"{full.parent.name}: internal totals agree. Source rows, data issues and amendment dates not recounted without --full-db.")
    else:
        with closing(read_only(full_db)) as db:
            check_report(full_report, as_of, db=db)
        print(f"{full.parent.name}: counts match {full_db}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=DEFAULT_AS_OF)
    parser.add_argument("--full-db", type=Path, help="read-only database from the corresponding full pipeline run")
    args = parser.parse_args()
    try:
        check_counts(args.as_of, args.full_db)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, EOFError, sqlite3.Error, zlib.error) as error:
        sys.exit(f"Report count check failed: {error}")
