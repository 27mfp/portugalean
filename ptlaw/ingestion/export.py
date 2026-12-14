"""The normalized dataset as plain files, and back.

``export`` writes ``datasets/snapshots/<as-of>/``: one sorted JSONL file per table,
gzipped. ``import`` rebuilds the database from those files with no network access.

The hashes in MANIFEST.json are of the JSONL content, not of the .gz files: the same
database gives the same lines everywhere, but zlib builds differ in the bytes they
compress them to.

Números, alíneas and subalíneas are slices of their article's text. The files keep
their offsets and leave their text out; ``import`` cuts it again from the article.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from ptlaw import paths, schema
from ptlaw.db import connect
from ptlaw.ingestion.dre import USER_AGENT
from ptlaw.ingestion.normalize import _hash

SCHEMA_ID = "ptlaw-snapshot/1"
TABLES = {
    "instrument": "id",
    "provision": "instrument_id, ord",
    "amendment": "provision_id, seq",
    "extraction_issue": "instrument_id, provision_id, code, detail",
    # The resolver says of an act outside the corpus whether DRE consolidates it.
    "catalog": "tipo, key",
}


def _lines(rows: list[dict]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows).encode("utf-8")


def _gzip(content: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0, filename="") as handle:
        handle.write(content)
    return buffer.getvalue()


def snapshot_dir(as_of: str) -> Path:
    return paths.SNAPSHOTS_DIR / as_of


def export_snapshot(as_of: str, *, db_path: Path | None = None, out_dir: Path | None = None, log=print) -> dict:
    conn = connect(db_path or paths.DB_PATH)
    stored = conn.execute("SELECT DISTINCT as_of FROM instrument").fetchall()
    if [row[0] for row in stored] != [as_of]:
        raise SystemExit(f"export: the database holds snapshot(s) {[row[0] for row in stored]}, not {as_of}")
    out = out_dir or snapshot_dir(as_of)
    out.mkdir(parents=True, exist_ok=True)

    articles = {row["id"]: row["text"] for row in conn.execute("SELECT id, text FROM provision WHERE kind = 'artigo'")}
    manifest = {"schema": SCHEMA_ID, "as_of": as_of, "files": {}}
    for table, order in TABLES.items():
        rows = [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]
        if table == "provision":
            for row in rows:
                if row["provenance"] != "derived:text":
                    continue
                if articles[row["article_id"]][row["text_start"] : row["text_end"]] != row["text"]:
                    raise SystemExit(f"export: {row['id']} is not the slice of its article that its offsets say")
                del row["text"]
        for row in rows:
            schema.check(row, table, where=f"{table} {row.get('id') or row.get('provision_id') or ''}")
        content = _lines(rows)
        name = f"{table}.jsonl.gz"
        (out / name).write_bytes(_gzip(content))
        manifest["files"][name] = {"rows": len(rows), "sha256_of_content": hashlib.sha256(content).hexdigest(), "bytes_of_content": len(content)}
    conn.close()
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    total = sum((out / name).stat().st_size for name in manifest["files"])
    log(f"export: {out} ({total / 1e6:.1f} MB compressed, " + ", ".join(f"{entry['rows']} {name.split('.')[0]}" for name, entry in manifest["files"].items()) + ")")
    return manifest


def import_snapshot(as_of: str, *, db_path: Path | None = None, in_dir: Path | None = None, log=print) -> dict:
    source = in_dir or snapshot_dir(as_of)
    manifest_path = source / "MANIFEST.json"
    if not manifest_path.exists():
        raise SystemExit(f"import: no dataset snapshot at {source}. Build one with `python -m ptlaw fetch` and `normalize`, or obtain the files.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tables = {}
    for name, entry in manifest["files"].items():
        content = gzip.decompress((source / name).read_bytes())
        if hashlib.sha256(content).hexdigest() != entry["sha256_of_content"]:
            raise SystemExit(f"import: {name} does not match the hash in MANIFEST.json")
        table = name.split(".")[0]
        # Split on the newline only: str.splitlines() would also cut at U+2028 inside a text.
        tables[table] = [json.loads(line) for line in content.split(b"\n") if line]
        for row in tables[table]:
            schema.check(row, table, where=f"{name} {row.get('id') or row.get('provision_id') or ''}")

    articles = {row["id"]: row["text"] for row in tables["provision"] if row["kind"] == "artigo"}
    for row in tables["provision"]:
        if "text" not in row:
            row["text"] = articles[row["article_id"]][row["text_start"] : row["text_end"]]
    # The instrument hash covers every provision's id and content hash: a file that was
    # edited by hand, or cut short, does not get past this.
    by_instrument: dict[str, list] = {}
    for row in tables["provision"]:
        by_instrument.setdefault(row["instrument_id"], []).append((row["id"], row["content_hash"]))
    for instrument in tables["instrument"]:
        if _hash(by_instrument.get(instrument["id"], [])) != instrument["content_hash"]:
            raise SystemExit(f"import: provisions of {instrument['id']} do not match the instrument's content hash")

    conn = connect(db_path or paths.DB_PATH)
    with conn:
        for table in ("finding", "reference", *reversed(TABLES)):
            conn.execute(f"DELETE FROM {table}")
        for table in TABLES:
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            conn.executemany(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                [tuple(row.get(column) for column in columns) for row in tables.get(table, [])],
            )
    conn.close()
    log(f"import: {source} -> " + ", ".join(f"{len(rows)} {table}" for table, rows in tables.items()))
    return manifest


def _sha256_gzip_file(path: Path) -> str:
    """SHA-256 of the decompressed bytes of a .gz file, streamed in chunks."""
    digest = hashlib.sha256()
    with gzip.open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _http_open(url: str, *, timeout: float = 120.0):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SystemExit(f"import: unsupported URL scheme in {url!r} (expected http or https)")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(request, timeout=timeout)


def download_snapshot(url: str, dest: Path, *, as_of: str | None = None, log=print) -> Path:
    """Download a snapshot directory (MANIFEST.json and its table files) into ``dest``.

    Files already in ``dest`` whose decompressed content matches MANIFEST.json are kept.
    Each downloaded file is verified against its manifest hash before being moved into place.
    """
    base = url.rstrip("/")
    with _http_open(f"{base}/MANIFEST.json") as response:
        manifest_bytes = response.read()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if manifest.get("schema") != SCHEMA_ID:
        raise SystemExit(f"import: unexpected snapshot schema {manifest.get('schema')!r} at {base}/MANIFEST.json")
    if as_of and manifest.get("as_of") != as_of:
        raise SystemExit(f"import: snapshot at {base} is dated {manifest.get('as_of')!r}, not {as_of!r}")

    allowed = {f"{table}.jsonl.gz" for table in TABLES}
    files = manifest.get("files") or {}
    unexpected = [name for name in files if name not in allowed]
    if unexpected:
        raise SystemExit(f"import: unexpected file(s) in MANIFEST.json: {', '.join(unexpected)}")

    dest.mkdir(parents=True, exist_ok=True)
    fetched = 0
    for name, entry in files.items():
        target = dest / name
        expected = entry["sha256_of_content"]
        if target.exists():
            try:
                if _sha256_gzip_file(target) == expected:
                    continue
            except (OSError, EOFError, zlib.error):
                pass
        tmp = dest / f".{name}.part"
        digest = hashlib.sha256()
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            with _http_open(f"{base}/{name}") as response, open(tmp, "wb") as out:
                for chunk in iter(lambda: response.read(1 << 20), b""):
                    out.write(chunk)
                    digest.update(decompressor.decompress(chunk))
                digest.update(decompressor.flush())
            if digest.hexdigest() != expected:
                raise SystemExit(f"import: downloaded {name} does not match the hash in MANIFEST.json")
            tmp.replace(target)
            fetched += 1
        except BaseException:
            if tmp.exists():
                tmp.unlink()
            raise
    tmp_manifest = dest / ".MANIFEST.json.part"
    tmp_manifest.write_bytes(manifest_bytes)
    tmp_manifest.replace(dest / "MANIFEST.json")
    log(f"download: {base} -> {dest} ({fetched} fetched, {len(files) - fetched} cached)")
    return dest


__all__ = ["download_snapshot", "export_snapshot", "import_snapshot", "snapshot_dir"]
