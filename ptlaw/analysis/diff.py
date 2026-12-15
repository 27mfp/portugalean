"""What changed between two snapshots: two databases built by ``normalize`` and
``references`` from the consolidation as it stood on two days.

Provisions are matched by id. References are matched by uid, which changes when text before
the citation moves it; so a candidate counts as new or gone only when no candidate with the
same citing article and the same words is on the other side.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path

from ptlaw.analysis import model as M

CANDIDATES = (M.TARGET_MISSING, M.RESOLVED_REVOKED, M.RESOLVED_SUSPENDED)


def diff(old_path: Path, new_path: Path) -> dict:
    for path in (old_path, new_path):
        if not Path(path).exists():
            raise FileNotFoundError(path)
    # Encode literal URI characters in filenames before adding the read-only option.
    conn = sqlite3.connect(Path(old_path).absolute().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("ATTACH DATABASE ? AS new", (Path(new_path).absolute().as_uri() + "?mode=ro",))

    def rows(sql: str, *params) -> list[dict]:
        return [dict(row) for row in conn.execute(sql, params)]

    def as_of(schema: str) -> str:
        return ", ".join(row[0] for row in conn.execute(f"SELECT DISTINCT as_of FROM {schema}.instrument ORDER BY 1"))

    in_both = "o.instrument_id IN (SELECT id FROM new.instrument)"
    statuses = rows(
        "SELECT o.id, o.kind, o.label, o.status AS was, n.status AS \"is\", n.repealed_on FROM main.provision o"
        " JOIN new.provision n ON n.id = o.id WHERE o.status != n.status ORDER BY o.instrument_id, o.ord"
    )
    candidates = {}
    for schema in ("main", "new"):
        found = rows(
            f"SELECT uid, source_article_id, quote, status, target_id, note FROM {schema}.reference WHERE status IN (?, ?, ?) ORDER BY source_article_id, start",
            *CANDIDATES,
        )
        candidates[schema] = {(r["source_article_id"], " ".join(r["quote"].split())): r for r in found}
    moved = Counter(
        (row["was"], row["is"])
        for row in conn.execute("SELECT o.status AS was, n.status AS \"is\" FROM main.reference o JOIN new.reference n ON n.uid = o.uid WHERE o.status != n.status")
    )
    result = {
        "from": as_of("main"),
        "to": as_of("new"),
        "instruments": {
            "from": conn.execute("SELECT count(*) FROM main.instrument").fetchone()[0],
            "to": conn.execute("SELECT count(*) FROM new.instrument").fetchone()[0],
            "added": rows("SELECT id, name FROM new.instrument WHERE id NOT IN (SELECT id FROM main.instrument) ORDER BY id"),
            "removed": rows("SELECT id, name FROM main.instrument WHERE id NOT IN (SELECT id FROM new.instrument) ORDER BY id"),
        },
        # Within the instruments that are in both snapshots.
        "provisions": {
            "added": rows("SELECT n.id, n.kind, n.label, n.status FROM new.provision n WHERE n.instrument_id IN (SELECT id FROM main.instrument) AND n.id NOT IN (SELECT id FROM main.provision) ORDER BY n.instrument_id, n.ord"),
            "removed": rows(f"SELECT o.id, o.kind, o.label, o.status FROM main.provision o WHERE {in_both} AND o.id NOT IN (SELECT id FROM new.provision) ORDER BY o.instrument_id, o.ord"),
            "status_changed": statuses,
            "text_changed": rows("SELECT o.id, o.kind, o.label FROM main.provision o JOIN new.provision n ON n.id = o.id WHERE o.status = n.status AND o.text IS NOT n.text ORDER BY o.instrument_id, o.ord"),
        },
        "references": {
            "from": conn.execute("SELECT count(*) FROM main.reference").fetchone()[0],
            "to": conn.execute("SELECT count(*) FROM new.reference").fetchone()[0],
            "status_changed": [{"was": was, "is": now, "count": count} for (was, now), count in moved.most_common()],
            "candidates_new": [r for key, r in candidates["new"].items() if key not in candidates["main"]],
            "candidates_gone": [r for key, r in candidates["main"].items() if key not in candidates["new"]],
        },
    }  # fmt: skip
    conn.close()
    return result


def text(result: dict, *, limit: int = 40) -> str:
    def listing(title: str, items: list[dict], line) -> list[str]:
        out = [f"{title}: {len(items):,}"]
        out += [f"  {line(item)}" for item in items[:limit]]
        if len(items) > limit:
            out.append(f"  ... and {len(items) - limit:,} more")
        return out

    instruments, provisions, references = result["instruments"], result["provisions"], result["references"]
    articles = lambda items: [item for item in items if item["kind"] == "artigo"]  # noqa: E731
    lines = [
        f"snapshot {result['from']} -> {result['to']}",
        f"instruments: {instruments['from']:,} -> {instruments['to']:,}",
        *listing("  added", instruments["added"], lambda i: f"{i['id']}  {i['name']}"),
        *listing("  removed", instruments["removed"], lambda i: f"{i['id']}  {i['name']}"),
        "provisions, in the instruments present on both days:",
        *listing(f"  status changed ({len(provisions['status_changed']):,} units), articles", articles(provisions["status_changed"]), lambda p: f"{p['id']}  {p['was']} -> {p['is']}" + (f" on {p['repealed_on']}" if p["repealed_on"] else "")),
        *listing(f"  text changed ({len(provisions['text_changed']):,} units), articles", articles(provisions["text_changed"]), lambda p: p["id"]),
        *listing(f"  added ({len(provisions['added']):,} units), articles", articles(provisions["added"]), lambda p: f"{p['id']}  {p['status']}"),
        *listing(f"  removed ({len(provisions['removed']):,} units), articles", articles(provisions["removed"]), lambda p: f"{p['id']}  {p['status']}"),
        f"references: {references['from']:,} -> {references['to']:,}",
        *[f"  {move['was']} -> {move['is']}: {move['count']:,}" for move in references["status_changed"]],
        *listing("  candidates that appeared", references["candidates_new"], lambda r: f"F-{r['uid']}  {r['status']}  {r['source_article_id']}  \"{' '.join(r['quote'].split())[:90]}\""),
        *listing("  candidates that went away", references["candidates_gone"], lambda r: f"F-{r['uid']}  {r['status']}  {r['source_article_id']}  \"{' '.join(r['quote'].split())[:90]}\""),
    ]  # fmt: skip
    return "\n".join(lines)
