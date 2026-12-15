"""What an amending act did to a code, and which citations it left behind.

An amending act renumbers: it inserts a número, and the old n.º 3 becomes n.º 4. The act
rewrites the citations it knows about; a citation in another article, or in another act,
that says "n.º 3 do artigo 1425.º" keeps its words and now points at different text, or
at nothing. Nothing in the consolidated text says so.

For one act and one code, this module compares the consolidated text on the day before the
act's publication with the text on the day of publication (DRE chooses the version by
publication date, not by the date of effect), pairs the units that moved, and looks in a
database built by the existing stages for every citation of a changed provision. Each is
classified:

    updated_by_act   the citing sentence itself was written or rewritten by the act
    fine             the cited unit still holds the same text under the same number
    left_behind      the cited unit was repealed or no longer exists, or its text now
                     sits under another number (the new number is a suggestion)
    not_checked      the citing text cannot be compared with the act, or the cited article
                     has changed since the act (see REASONS)

The verdict is about the day of the act. The database is later, so a citation of an article that
is no longer the text the act left is not_checked (cited_changed_later), not fine or left behind.

No language model is involved; the result is deterministic given the cache and the database.
The command is ``python -m ptlaw left-behind``; its limits are in docs/limitations.md.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import difflib
import gzip
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ptlaw import paths, schema
from ptlaw.corpus import BY_SLUG, CORPUS, CorpusEntry
from ptlaw.db import SCHEMA
from ptlaw.ingestion import normalize as N
from ptlaw.ingestion.dre import DreClient
from ptlaw.ingestion.fetch import _now, _write_gz, canonical_json, entry_dir, sha256_hex
from ptlaw.analysis.crosscheck import squash
from ptlaw.parsers.references import fold
from ptlaw.parsers.structure import parse_article

Log = Callable[[str], None]

# Two distinct units are the same text, moved, when their word sequences are at least this
# similar (difflib ratio). Read on Código Civil art. 2192.º (the moved n.º 3 scores about 0.8)
# and on the units of a few other articles: unrelated units of one article scored below 0.4.
MOVE_RATIO = 0.6
# Units shorter than this are never paired across numbers: "Revogado" or a one-line alínea
# would match anything.
MIN_WORDS = 6
# Below this word-level similarity a paired unit is shown as wholly replaced.
REWRITE_RATIO = 0.4
# A citing sentence that names the wording, or the act it speaks of, may be a statement about
# that version and not a stale pointer. The words flag it; they are not a judgement.
QUALIFIER = re.compile(r"reda[cç][aã]o|introduzid|presente (?:lei|decreto|diploma)|na vers[aã]o|data da entrada em vigor|anterior(?:mente)? à", re.I)
# "alínea anterior", "número seguinte": relative to the citing unit, so it moves with it.
RELATIVE = re.compile(r"\b(?:anterior|seguinte)\b")
RELATIVE_ARTICLE = re.compile(r"artigo\s+(?:anterior|seguinte)")
REASONS = {
    "relative_reference": "the citation is relative to its own unit (\"número anterior\") and moves with it",
    "citing_written_after_act": "the citing act was published on or after the day of the amending act",
    "citing_changed_later": "the citing article was changed after the amending act, or its wording is in neither version",
    "cited_changed_later": "the cited article was changed after the amending act, so the verdict about the day of the act may no longer hold",
}
CLASSES = ("updated_by_act", "fine", "left_behind", "not_checked")


# ------------------------------------------------------------------ text

def clean(s: str | None) -> str:
    return squash(s or "")


def clean_epigrafe(s: str | None) -> str:
    s = clean(s)
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if s.isupper() and len(s) > 3:
        s = s.capitalize()
    return s


def words(s: str) -> list[str]:
    return re.findall(r"\w+", s.lower())


def ratio(a: list[str], b: list[str]) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def spell_key(token: str) -> str:
    """The token without what the 1990 Acordo Ortográfico changed: a silent c or p before a
    consonant (acção, adopção, óptimo), and the grave accent old texts used as a stress mark
    (not on a or as, where it is the crase). Case, and the acute, circumflex and tilde, are
    real changes: tem/têm and e/é are different words."""
    t = unicodedata.normalize("NFC", token).translate(str.maketrans("èìòùÈÌÒÙ", "eiouEIOU"))
    return re.sub(r"[cp](?=[bcçdfghjklmnpqrstvwxyz])", "", t)


def _tokens(s: str) -> list[str]:
    return re.findall(r"(?:\w+|[^\w\s])\s*", s)


def word_diff(old: str, new: str) -> list[tuple[str, str, str]]:
    """Segments (kind, old_text, new_text), kind in eq | sp | del | ins. Every token carries its
    own trailing whitespace, so joining the old side (eq, sp, del) gives `old` exactly and the
    new side (eq, sp, ins) gives `new`. sp: the same word up to spelling only (see spell_key)."""
    ta, tb = _tokens(old), _tokens(new)
    sm = difflib.SequenceMatcher(None, [spell_key(t.strip()) for t in ta], [spell_key(t.strip()) for t in tb], autojunk=False)
    if sm.ratio() < REWRITE_RATIO:
        if old and new:
            return [("del", old, ""), ("ins", "", new)]
        return [("del", old, "")] if old else [("ins", "", new)]
    out: list[tuple[str, str, str]] = []

    def add(kind, o, n):
        if out and out[-1][0] == kind:
            out[-1] = (kind, out[-1][1] + o, out[-1][2] + n)
        else:
            out.append((kind, o, n))

    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for x, y in zip(ta[i1:i2], tb[j1:j2]):
                cx, cy = x.rstrip(), y.rstrip()
                add("eq" if cx == cy else "sp", cx, cy)
                # Whitespace belongs to each side: when only one has it, mark it so no words run together.
                if x[len(cx):] != y[len(cy):]:
                    if x[len(cx):]:
                        add("del", x[len(cx):], "")
                    if y[len(cy):]:
                        add("ins", "", y[len(cy):])
                elif x[len(cx):]:
                    add("eq", x[len(cx):], y[len(cy):])
        else:
            if i2 > i1:
                add("del", "".join(ta[i1:i2]), "")
            if j2 > j1:
                add("ins", "", "".join(tb[j1:j2]))
    return out


def side(segs, which: str) -> str:
    """One side of a word diff: 'old' joins eq, sp and del; 'new' joins eq, sp and ins."""
    pick = (lambda k, o, n: o if k in ("eq", "sp", "del") else "") if which == "old" else (lambda k, o, n: n if k in ("eq", "sp", "ins") else "")
    return "".join(pick(*seg) for seg in segs)


def spelling_only(segs) -> bool:
    """Some word changed spelling and nothing else changed."""
    return any(k == "sp" for k, _, _ in segs) and all(k in ("eq", "sp") for k, _, _ in segs)


# ------------------------------------------------------------------ articles and units

@dataclass
class Unit:
    key: str  # "/n-3/al-a": the unit's place in the article ("" for the text before the first número)
    kind: str  # corpo | numero | alinea | subalinea | item
    label: str  # "n.º 3, alínea a)"; "" for the corpo
    text: str
    revoked: bool = False
    words: list[str] = field(default_factory=list, repr=False)

    def __post_init__(self):
        self.words = words(self.text)


@dataclass
class Article:
    designation: str
    body: int
    label: str
    epigrafe: str
    revoked: bool
    version_date: str | None
    valid_from: str | None
    units: list[Unit]
    notes: list[dict]
    id: str = ""
    text: str = ""

    def signature(self):
        return (self.epigrafe, [(u.key, u.text) for u in self.units], self.revoked)


_MARKER = {
    "numero": re.compile(r"^\s*\d{1,3}\s*(?:\.|-|–|—)\s*"), "alinea": re.compile(r"^\s*[a-z]{1,4}\)\s*"),
    "subalinea": re.compile(r"^\s*[a-z]{1,4}\)\s*"), "item": re.compile(r"^\s*\d{1,3}\)\s*"),
}  # fmt: skip
_REVOKED_TEXT = re.compile(r"[(\[]?\s*revogad[oa]s?\s*\.?\s*[)\]]?\s*\.?\s*", re.I)


def units_of(text: str) -> list[Unit]:
    """The article's units as the pipeline's parser finds them: the corpo (text before the first
    número or alínea), then every número, alínea, subalínea and item with its own text."""
    structure = parse_article(text)
    top = [u.start for u in structure.units]
    units: list[Unit] = []
    corpo = clean(text[: min(top)] if top else text)
    if corpo or not structure.units:
        units.append(Unit("", "corpo", "", corpo, bool(_REVOKED_TEXT.fullmatch(corpo)) if corpo else False))
    seen: set[str] = set()
    for unit, ancestors in structure.walk():
        chain = (*ancestors, unit)
        key = "".join(f"/{N._UNIT_PREFIX[u.kind]}-{u.designation}" for u in chain)
        if key in seen:  # the same marker twice under one parent: the pipeline keeps both, with the offset
            key += f"~{unit.start}"
        seen.add(key)
        own_end = min((c.start for c in unit.children), default=unit.end)
        own = clean(_MARKER[unit.kind].sub("", text[unit.start:own_end], count=1))
        units.append(Unit(key, unit.kind, ", ".join(N._unit_label(u) for u in chain), own, unit.revoked or any(a.revoked for a in ancestors)))
    return units


def load_articles(conn: sqlite3.Connection) -> dict[str, Article]:
    """Every article of the database by DRE fragment id (stable across consolidations)."""
    notes: dict[str, list[dict]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM amendment ORDER BY provision_id, seq"):
        notes[r["provision_id"]].append(dict(r))
    out = {}
    for r in conn.execute("SELECT * FROM provision WHERE kind = 'artigo' ORDER BY ord"):
        text = r["text"] or ""
        # The pipeline derives units only for articles with a numbering body; so does this.
        units = units_of(text) if "#b" in r["id"] else [Unit("", "corpo", "", clean(text), bool(_REVOKED_TEXT.fullmatch(clean(text))))]
        out[r["dre_fragment_id"]] = Article(
            designation=r["designation"] or "", body=r["body"], label=clean(r["label"]), epigrafe=clean_epigrafe(r["epigrafe"]),
            revoked=r["status"] == "revoked" or bool(_REVOKED_TEXT.fullmatch(clean(text))),
            version_date=r["version_date"], valid_from=r["valid_from"], units=units, notes=notes[r["id"]], id=r["id"], text=text,
        )  # fmt: skip
    return out


def unit_label(u: Unit | None) -> str:
    return "" if u is None else u.label


# ------------------------------------------------------------------ unit diff

def pair_units(old: list[Unit], new: list[Unit]):
    """Greedy pairing of old units with new ones, best match first. Returns ([(i, j, how)], used_old,
    used_new) with how in same_key | moved. Units under the same number pair when equal or
    similar; units under different numbers pair only when their text is similar (MOVE_RATIO) and
    long enough (MIN_WORDS), or are identical and short but under a parent that moved with them. A repealed unit pairs only with the same number, also repealed."""
    candidates = []
    for i, o in enumerate(old):
        for j, n in enumerate(new):
            same = o.key == n.key
            if o.revoked or n.revoked:
                if not (same and o.revoked and n.revoked):
                    continue
                score = 1.0
            elif same and o.text == n.text:
                score = 1.0
            else:
                if not same and (len(o.words) < MIN_WORDS or len(n.words) < MIN_WORDS):
                    continue
                score = ratio(o.words, n.words)
                if score < MOVE_RATIO:
                    continue
            candidates.append((-score, not same, i, j))
    candidates.sort()
    used_old, used_new, pairs = set(), set(), []
    for _, _, i, j in candidates:
        if i in used_old or j in used_new:
            continue
        used_old.add(i), used_new.add(j)
        pairs.append((i, j, "same_key" if old[i].key == new[j].key else "moved"))
    # A short unit is too short to pair by similarity, but when its text is identical and its
    # parent moved to the parent of the new unit, it moved with it.
    parent_moved = {old[i].key: new[j].key for i, j, how in pairs if how == "moved"}
    for i, o in enumerate(old):
        parent = o.key.rpartition("/")[0]
        if i in used_old or o.revoked or not parent or parent not in parent_moved:
            continue
        j = next((j for j, n in enumerate(new) if j not in used_new and not n.revoked and n.text == o.text
                  and n.key.rpartition("/")[0] == parent_moved[parent]), None)
        if j is not None:
            used_old.add(i), used_new.add(j)
            pairs.append((i, j, "moved"))
            parent_moved[o.key] = new[j].key
    # What is left under the same number was rewritten in place (or repealed in place).
    left_new = {n.key: j for j, n in enumerate(new) if j not in used_new}
    for i, o in enumerate(old):
        if i not in used_old and o.key in left_new:
            j = left_new.pop(o.key)
            used_old.add(i), used_new.add(j)
            pairs.append((i, j, "same_key"))
    return pairs, used_old, used_new


def diff_article(a_old: Article, a_new: Article) -> dict:
    """Entries in the order of the new article (removed units after the nearest earlier paired one).
    kind: same | edited | spelling | moved | added | removed."""
    old, new = a_old.units, a_new.units
    pairs, used_old, _ = pair_units(old, new)
    partner_of_new = {j: (i, how) for i, j, how in pairs}
    entries = []
    for j, n in enumerate(new):
        if j in partner_of_new:
            i, how = partner_of_new[j]
            o = old[i]
            e = {"new": n, "old": o, "kind": "moved" if how == "moved" else ("same" if o.text == n.text else "edited")}
            if e["kind"] != "same":
                e["segs"] = word_diff(o.text, n.text)
                if e["kind"] == "edited" and spelling_only(e["segs"]):
                    e["kind"] = "spelling"
        else:
            e = {"kind": "added", "new": n, "old": None}
            twin = next((i for i, o in enumerate(old) if o.key == n.key), None)  # the number was used before
            moved_to = next((new[j2] for i, j2, _ in pairs if i == twin and new[j2].key != n.key), None) if twin is not None else None
            e["old_moved_to"], e["old_moved_from"] = moved_to, (old[twin] if moved_to is not None else None)
        twin_old = next((o for o in old if o.key == n.key), None)
        e["revoked_now"] = n.revoked and not (twin_old is not None and twin_old.revoked)
        entries.append(e)
    position = {i: j for i, j, _ in pairs}
    removed = defaultdict(list)
    for i, o in enumerate(old):
        if i not in used_old:
            at = max((position[p] for p in range(i) if p in position), default=-1)
            removed[at].append({"kind": "removed", "old": o, "new": None, "revoked_now": False})
    out = list(removed.get(-1, []))
    for j, e in enumerate(entries):
        out.append(e)
        out.extend(removed.get(j, []))
    return {"entries": out, "pairs": pairs, "old": old, "new": new}


# ------------------------------------------------------------------ acts and snapshots

ACT_SHORT = re.compile(r"(.*?\d+(?:-[A-Z])?/\d{4})")
ACT_DATE = re.compile(r"(\d{4}-\d\d-\d\d)\s*$")


def act_short(title: str | None) -> str | None:
    """'Lei n.º 49/2018' from 'Lei n.º 49/2018 - Diário da República n.º 156/2018, Série I de 2018-08-14'."""
    m = ACT_SHORT.match(clean(title))
    return m.group(1) if m else None


def act_date(title: str | None) -> str | None:
    m = ACT_DATE.search(clean(title))
    return m.group(1) if m else None


def acts_named(conn: sqlite3.Connection, act: str) -> tuple[str, dict[str, set[str]]]:
    """(day the act was published, {code slug: fragments whose notes name it}) from the amendment
    notes of a database. The name is matched as the notes write it ('Lei n.º 29/2026')."""
    by_key = {e.key: e for e in CORPUS}
    codes: dict[str, set[str]] = defaultdict(set)
    days: set[str] = set()
    inst = {r["id"]: by_key.get(r["dre_key"]) for r in conn.execute("SELECT id, dre_key FROM instrument")}
    for r in conn.execute("SELECT provision_id, amending_title FROM amendment"):
        if fold(act_short(r["amending_title"]) or "") != fold(act):
            continue
        entry = inst.get(r["provision_id"].split("#")[0])
        day = act_date(r["amending_title"])
        if entry is not None and day:
            codes[entry.slug].add(r["provision_id"])
            days.add(day)
    if not codes:
        raise ValueError(f"no amendment note of the nine codes names {act!r} in this database")
    if len(days) > 1:
        raise ValueError(f"the notes give {act!r} more than one publication day: {sorted(days)}")
    return days.pop(), codes


def previous_day(iso: str) -> str:
    return (dt.date.fromisoformat(iso) - dt.timedelta(1)).isoformat()


def dated_root() -> Path:
    """Where the snapshots of past days are cached, in the layout of ``data/raw/dre`` (cons/<tipo>__<key>/):
    apart from it, because `fetch` decides a snapshot is unchanged by comparing headers, which says
    nothing about a day in the past."""
    return paths.RAW_DIR.parent / "dre-dated"


def ensure_snapshot(entry: CorpusEntry, as_of: str, client: DreClient | None, *, interval: float = 1.0, log: Log = print) -> DreClient | None:
    """Cache the consolidated text of `entry` as DRE serves it for `as_of` (one request, plus one
    for the header the first time). Returns the client, created on first need so that a cached
    run never touches the network."""
    directory = entry_dir(dated_root(), entry.tipo, entry.key)
    directory.mkdir(parents=True, exist_ok=True)
    meta_path = directory / f"{as_of}.meta.json"
    if meta_path.exists():
        return client
    client = client or DreClient(min_interval=interval)
    header_path = directory / "header.json"
    if header_path.exists():
        header = json.loads(header_path.read_text("utf-8"))
    else:
        header = client.consolidated_header(entry.tipo, entry.key)
        header_path.write_bytes(canonical_json(header))
    snapshot = client.consolidated_snapshot(entry.tipo, entry.key, as_of, header)
    body = canonical_json(snapshot)
    _write_gz(directory / f"{as_of}.snapshot.json.gz", body)
    (directory / f"{as_of}.header.json").write_bytes(canonical_json(header))
    meta = {
        "slug": entry.slug, "tipo": entry.tipo, "key": entry.key, "as_of": as_of, "source_url": entry.url,
        "retrieved_at": _now(), "module_version": client.module_version, "snapshot_file": f"{as_of}.snapshot.json.gz",
        "snapshot_sha256": sha256_hex(body), "snapshot_bytes": len(body), "fragments": len(snapshot["LegConsBase"]["List"]),
    }  # fmt: skip
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
    log(f"  {entry.slug} {as_of}: downloaded {meta['fragments']} fragments")
    return client


@contextlib.contextmanager
def _raw_dir(path: Path):
    """`normalize_instrument` reads the cache from paths.RAW_DIR; point it at the dated cache meanwhile."""
    saved, paths.RAW_DIR = paths.RAW_DIR, path
    try:
        yield
    finally:
        paths.RAW_DIR = saved


def load_snapshot_articles(entry: CorpusEntry, as_of: str) -> tuple[dict[str, Article], dict]:
    """(articles by fragment id, the instrument row) of a cached snapshot, through the pipeline's own normalize stage."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    with _raw_dir(dated_root()):
        N.normalize_instrument(conn, entry, as_of)
    inst = dict(conn.execute("SELECT * FROM instrument").fetchone())
    articles = load_articles(conn)
    conn.close()
    return articles, inst


# ------------------------------------------------------------------ one code

def compare_code(entry: CorpusEntry, before: str, after: str, act: str | None) -> dict:
    """What changed in one code between two snapshots. With an act, only the articles whose new
    amendment note names it count as its work; the rest that differ go to `not_attributed`
    (DRE chooses versions by publication day, so other acts of the same day show up too)."""
    a_old, _ = load_snapshot_articles(entry, before)
    a_new, inst = load_snapshot_articles(entry, after)
    changed: dict[tuple[int, str], dict] = {}
    added, formal, not_attributed = [], [], []
    for frag, n in a_new.items():
        o = a_old.get(frag)
        old_notes = {x["raw"] for x in o.notes} if o else set()
        names = sorted({act_short(x["amending_title"]) or "outro ato" for x in n.notes if x["raw"] not in old_notes})
        mine = act is None or any(fold(x) == fold(act) for x in names)
        if o is None:
            (added if mine else not_attributed).append(n)
        elif o.signature() != n.signature():
            if mine:
                changed[(n.body, n.designation)] = {"old": o, "new": n, "diff": diff_article(o, n), "other_acts": [x for x in names if act and fold(x) != fold(act)]}
            else:
                not_attributed.append(n)
        elif mine and names:
            formal.append(n)
    gone = [a for f, a in a_old.items() if f not in a_new]
    return {"entry": entry, "before": before, "after": after, "instrument": inst, "changed": changed, "added": added,
            "formal": formal, "not_attributed": not_attributed, "gone": gone, "old": a_old, "new": a_new}  # fmt: skip


# ------------------------------------------------------------------ citations

def ref_key(r) -> str:
    """The unit a reference names, in the key of Unit."""
    k = ""
    if r["target_numero"]:
        k += f"/n-{r['target_numero']}"
    if r["target_alinea"]:
        k += f"/al-{r['target_alinea']}"
    if r["target_sub"]:
        k += f"/{'item' if r['target_sub_kind'] == 'item' else 'sub'}-{r['target_sub']}"
    return k


def target_fate(d: dict, a_old: Article, a_new: Article, key: str):
    """(verdict, old unit, new unit, the unit now holding the old text) for a citation of `key`."""
    o = next((u for u in d["old"] if u.key == key), None)
    n = next((u for u in d["new"] if u.key == key), None)
    if key == "":
        return ("revoked" if a_new.revoked and not a_old.revoked else None), o, n, None
    if o is None:
        return None, o, n, None
    partner = next((j for i, j, _ in d["pairs"] if d["old"][i] is o), None)
    moved_to = d["new"][partner] if partner is not None and d["new"][partner].key != key else None
    if moved_to is not None:
        return "moved", o, n, moved_to
    if n is None:
        return "missing", o, n, None
    if n.revoked and not o.revoked:
        return "revoked", o, n, None
    return None, o, n, None


def _chain(prov: Callable[[str], sqlite3.Row | None], row) -> str:
    out, p = [], row
    while p is not None and p["kind"] != "artigo":
        out.append(clean(p["label"]))
        p = prov(p["parent_id"]) if p["parent_id"] else None
    return ", ".join(reversed(out))


def classify_citations(db: sqlite3.Connection, act_day: str | None, results: dict[str, dict]) -> dict[str, list[dict]]:
    """Every citation, in `db`, of an article that the act changed in one of the compared codes.
    `results` is compare_code's output by slug. Returns {slug: [citation records]}."""
    # The database may name an instrument by a different id than a fresh snapshot gives it; both come from the ELI.
    db_inst = {r["dre_key"]: r["id"] for r in db.execute("SELECT id, dre_key FROM instrument")}
    cache: dict[str, sqlite3.Row | None] = {}

    def prov(pid: str):
        if pid not in cache:
            cache[pid] = db.execute("SELECT id,label,kind,instrument_id,text,version_date,parent_id,body FROM provision WHERE id = ?", (pid,)).fetchone()
        return cache[pid]

    inst_cache: dict[str, sqlite3.Row | None] = {}

    def instrument(iid: str):
        if iid not in inst_cache:
            inst_cache[iid] = db.execute("SELECT id,name,publication_date FROM instrument WHERE id = ?", (iid,)).fetchone()
        return inst_cache[iid]

    later: dict[tuple, bool] = {}

    def cited_changed_later(iid: str, after: Article) -> bool:
        """The cited article in the database is not the text the act left (or is gone), by text and repeal, whitespace aside."""
        k = (iid, after.body, after.designation)
        if k not in later:
            row = db.execute("SELECT text, status FROM provision WHERE instrument_id = ? AND kind = 'artigo' AND body = ? AND designation = ? ORDER BY ord",
                             (iid, after.body, after.designation)).fetchone()
            now = clean(row["text"]) if row else None
            later[k] = row is None or now != clean(after.text) or (row["status"] == "revoked" or bool(_REVOKED_TEXT.fullmatch(now))) != after.revoked
        return later[k]

    note_titles: dict[str, list[str]] = {}

    def notes(pid: str) -> list[str]:
        if pid not in note_titles:
            note_titles[pid] = [r["amending_title"] or "" for r in db.execute("SELECT amending_title FROM amendment WHERE provision_id = ?", (pid,))]
        return note_titles[pid]

    out: dict[str, list[dict]] = {}
    code_of_instrument = {db_inst[res["entry"].key]: slug for slug, res in results.items() if res["entry"].key in db_inst}
    for slug, res in results.items():
        records: list[dict] = []
        iid = db_inst.get(res["entry"].key)
        if iid is None:
            out[slug] = records
            continue
        principal = res["instrument"]["principal_body"]
        changed = res["changed"]
        seen = set()
        for r in db.execute("SELECT * FROM reference WHERE target_instrument = ? ORDER BY source_article_id, start, id", (iid,)):
            art = changed.get((r["target_body"] if r["target_body"] is not None else principal, r["target_article"]))
            if art is None:
                continue
            ident = (r["source_id"], r["start"], r["end"], r["target_body"], r["target_article"], r["target_numero"], r["target_alinea"], r["target_sub"])
            if ident in seen:
                continue
            seen.add(ident)
            key = ref_key(r)
            verdict, o, n, moved_to = target_fate(art["diff"], art["old"], art["new"], key)
            src, art_row = prov(r["source_id"]), prov(r["source_article_id"])
            text = art_row["text"] or ""
            line_start = text.rfind("\n", 0, r["start"]) + 1
            line_end = text.find("\n", r["end"])
            line_end = len(text) if line_end < 0 else line_end
            sentence = clean(text[line_start:line_end])
            # The citing words without the número's marker: the marker changes when the act only renumbers the unit.
            lead = re.match(r"\s*(?:\d{1,3}\s*(?:\.|-|–|—)|[a-z]{1,4}\)|\d{1,3}\))\s*", text[line_start:line_end])
            context = clean(text[max(line_start + (lead.end() if lead else 0), r["start"] - 100):min(line_end, r["end"] + 100)])
            src_inst = instrument(art_row["instrument_id"])
            cls, reason = None, None
            if RELATIVE.search(r["quote"]) and not RELATIVE_ARTICLE.search(r["quote"]):
                cls, reason = "not_checked", "relative_reference"
            elif act_day and src_inst["publication_date"] and src_inst["publication_date"] >= act_day:
                cls, reason = "not_checked", "citing_written_after_act"
            else:
                cslug = code_of_instrument.get(art_row["instrument_id"])
                if cslug is not None:
                    # The citing article is in a compared code: did the act write this very sentence?
                    cres = results[cslug]
                    find = lambda arts: next((a for a in arts.values() if a.designation == art_row["id"].split("/art-")[1] and a.body == art_row["body"]), None)  # noqa: E731
                    ao, an = find(cres["old"]), find(cres["new"])
                    in_old = ao is not None and context in clean(ao.text)
                    in_new = an is not None and context in clean(an.text)
                    place = r["source_id"].partition("/art-")[2].partition("/")[2]  # "n-15/al-a": the citing unit's key in the article
                    unit = next((u for u in an.units if u.key == (f"/{place}" if place else "") and context in u.text), None) if in_new and (art_row["body"], an.designation) in cres["changed"] else None
                    if unit is not None:
                        # The act changed the citing article: the sentence is the act's own unless the unit's partner in the old
                        # version (under the same number or another) already held these words.
                        d = cres["changed"][(art_row["body"], an.designation)]["diff"]
                        partner = next((d["old"][i] for i, j, _ in d["pairs"] if d["new"][j] is unit), None)
                        if partner is None or context not in partner.text:
                            cls = "updated_by_act"
                    elif in_new and not in_old:
                        cls = "updated_by_act"
                    elif not in_new and not in_old:
                        cls, reason = "not_checked", "citing_changed_later"
                elif act_day is not None and res["act"] and any(fold(res["act"]) == fold(act_short(t) or "") for t in notes(art_row["id"])):
                    # Another instrument: coarse. Its article was amended by the act, so the sentence may be among the changes.
                    cls = "updated_by_act"
                elif art_row["version_date"] and act_day and art_row["version_date"] > act_day:
                    cls, reason = "not_checked", "citing_changed_later"
            if cls is None and cited_changed_later(iid, art["new"]):
                cls, reason = "not_checked", "cited_changed_later"
            if cls == "updated_by_act":
                verdict, moved_to = None, None  # the act wrote the sentence: what became of the old text is not the question
            if cls is None:
                cls = "left_behind" if verdict else "fine"
            if cls == "not_checked" and verdict is None:
                records.append({"class": cls, "reason": reason, "what_happened": None})  # counted only
                continue
            if cls == "fine":
                records.append({"class": cls, "reason": None, "what_happened": None})  # counted only
                continue
            target_article = art["new"]
            records.append({
                "class": cls, "reason": reason, "what_happened": verdict,
                "citing": {
                    "provision": r["source_id"], "article_id": r["source_article_id"], "instrument": clean(src_inst["name"]),
                    "article": clean(art_row["label"]), "unit": _chain(prov, src),
                    "before": clean(text[line_start:r["start"]]).lstrip()[-170:], "quote": clean(r["quote"]),
                    "after": clean(text[r["end"]:line_end]).rstrip()[:120],
                    "version_qualifiers": QUALIFIER.findall(sentence),
                },
                "target": {
                    "code": slug, "article_id": target_article.id, "article": target_article.label, "designation": r["target_article"], "body": r["target_body"],
                    "key": key, "unit": unit_label(o), "text_before": o.text if o else None, "text_after": n.text if n else None,
                },
                "suggestion": None if moved_to is None else {
                    "key": moved_to.key, "unit": moved_to.label or "corpo", "article": target_article.label, "text": moved_to.text,
                },
                "repo_status": r["status"], "repo_reference_uid": r["uid"],
            })  # fmt: skip
        records.sort(key=lambda x: (x["class"], x.get("citing", {}).get("provision", ""), x.get("citing", {}).get("quote", ""), x.get("target", {}).get("key", "")))
        out[slug] = records
    return out


# ------------------------------------------------------------------ result

def _unit_json(u: Unit | None) -> dict | None:
    return None if u is None else {"key": u.key, "kind": u.kind, "label": u.label, "text": u.text, "revoked": u.revoked}


def _entry_json(e: dict) -> dict:
    out = {"kind": e["kind"], "old": _unit_json(e["old"]), "new": _unit_json(e["new"]), "revoked_now": e["revoked_now"]}
    if "segs" in e:
        out["segs"] = [list(s) for s in e["segs"]]
    if e["kind"] == "added" and e["old_moved_to"] is not None:
        out["old_moved_from"], out["old_moved_to"] = _unit_json(e["old_moved_from"]), _unit_json(e["old_moved_to"])
    return out


def _article_json(a_old: Article | None, a_new: Article, diff: dict, other_acts: list[str]) -> dict:
    epi_segs = word_diff(a_old.epigrafe, a_new.epigrafe) if a_old and a_old.epigrafe != a_new.epigrafe else None
    return {
        "designation": a_new.designation, "body": a_new.body, "label": a_new.label, "id": a_new.id,
        "epigrafe": a_new.epigrafe, "epigrafe_segs": [list(s) for s in epi_segs] if epi_segs else None,
        "added": a_old is None, "revoked_now": a_new.revoked and not (a_old is not None and a_old.revoked),
        "version_date": a_new.version_date, "valid_from": a_new.valid_from, "other_acts_same_day": other_acts,
        "entries": [_entry_json(e) for e in diff["entries"]],
    }  # fmt: skip


def check_roundtrip(a_old: str, a_new: str, segs) -> None:
    """The redline's two sides must be the two source texts, character for character."""
    assert side(segs, "old") == a_old, ("old side", side(segs, "old"), a_old)
    assert side(segs, "new") == a_new, ("new side", side(segs, "new"), a_new)


def code_result(res: dict, citations: list[dict]) -> dict:
    changed = res["changed"]
    entries = [e for a in changed.values() for e in a["diff"]["entries"]]
    count = lambda kind: sum(1 for e in entries if e["kind"] == kind)  # noqa: E731
    for a in changed.values():
        for e in a["diff"]["entries"]:
            if "segs" in e:
                check_roundtrip(e["old"].text, e["new"].text, e["segs"])
        if a["old"].epigrafe != a["new"].epigrafe:
            check_roundtrip(a["old"].epigrafe, a["new"].epigrafe, word_diff(a["old"].epigrafe, a["new"].epigrafe))
    cites = Counter(c["class"] for c in citations)
    ordered = sorted(changed.values(), key=lambda a: (a["new"].body, int(re.match(r"\d+", a["new"].designation).group()) if re.match(r"\d+", a["new"].designation) else 0, a["new"].designation))
    added = [_article_json(None, a, diff_article(Article(a.designation, a.body, a.label, "", False, None, None, [], []), a), []) for a in res["added"]]
    return {
        "slug": res["entry"].slug, "name": res["entry"].name, "before": res["before"], "after": res["after"],
        "source": {"retrieved_at": res["retrieved_at"], "before_sha256": res["before_sha256"], "after_sha256": res["after_sha256"]},
        "summary": {
            "articles_changed": len(changed), "articles_added": len(res["added"]), "articles_note_only": len(res["formal"]),
            "articles_gone": len(res["gone"]), "articles_revoked_now": sum(1 for a in changed.values() if a["new"].revoked and not a["old"].revoked),
            "units_moved": count("moved"), "units_added": sum(1 for e in entries if e["kind"] == "added" and not e["revoked_now"]),
            "units_removed": count("removed"), "units_rewritten": count("edited"), "units_spelling_only": count("spelling"),
            "units_revoked_now": sum(1 for e in entries if e["revoked_now"] and e["new"].kind != "corpo"),
            "epigrafes_changed": sum(1 for a in changed.values() if a["old"].epigrafe != a["new"].epigrafe),
            "citations_into_changed": len(citations), **{f"citations_{k}": cites[k] for k in CLASSES},
            "citations_not_checked_by_reason": dict(sorted(Counter(c["reason"] for c in citations if c["class"] == "not_checked").items())),
        },
        "articles": [_article_json(a["old"], a["new"], a["diff"], a["other_acts"]) for a in ordered],
        "articles_added": added,
        "not_attributed": [{"label": a.label, "designation": a.designation, "body": a.body} for a in sorted(res["not_attributed"], key=lambda a: (a.body, a.designation))],
        "citations": [c for c in citations if c["class"] in ("updated_by_act", "left_behind") or c["reason"] is not None and c["what_happened"]],
    }  # fmt: skip


def check_act(
    db_path: Path, *, act: str | None = None, codes: list[str] | None = None, before: str | None = None, after: str | None = None,
    client: DreClient | None = None, interval: float = 1.0, log: Log = print,
) -> dict:
    """The whole check. By act: its publication day and the codes it amended come from the amendment
    notes of the database; by code and two days: those. Fetches (and caches) what is missing."""
    db = sqlite3.connect(Path(db_path).absolute().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        if act is not None:
            day, named = acts_named(db, act)
            slugs = [e.slug for e in CORPUS if e.slug in named and (not codes or e.slug in codes)]
            if not slugs:
                raise ValueError(f"{act} amended none of the requested codes ({', '.join(codes or [])})")
            after, before = after or day, before or previous_day(after or day)
        else:
            if not (codes and len(codes) == 1 and before and after):
                raise ValueError("without an act, give exactly one --code, --before and --after")
            slugs = codes
        requests_before = client.requests_made if client else 0
        results = {}
        for slug in slugs:
            entry = BY_SLUG[slug]
            for day_ in (before, after):
                client = ensure_snapshot(entry, day_, client, interval=interval, log=log)
            res = compare_code(entry, before, after, act)
            res["act"] = act
            metas = [json.loads((entry_dir(dated_root(), entry.tipo, entry.key) / f"{d}.meta.json").read_text("utf-8")) for d in (before, after)]
            res["retrieved_at"], res["before_sha256"], res["after_sha256"] = max(m["retrieved_at"] for m in metas), metas[0]["snapshot_sha256"], metas[1]["snapshot_sha256"]
            results[slug] = res
        found = classify_citations(db, after if act else None, results)
        instruments = db.execute("SELECT count(*) FROM instrument").fetchone()[0]
        as_of = ", ".join(r[0] for r in db.execute("SELECT DISTINCT as_of FROM instrument ORDER BY 1"))
        notes_url = None
        if act is not None:
            for res in results.values():
                for a in res["changed"].values():
                    for x in a["new"].notes:
                        if fold(act_short(x["amending_title"]) or "") == fold(act):
                            notes_url = notes_url or x["amending_url"]
    finally:
        db.close()
    result = {
        "act": act, "published": after if act else None, "act_url": notes_url,
        "database": {"as_of": as_of, "instruments": instruments, "scope": "nine codes" if instruments <= len(CORPUS) else "whole corpus"},
        "codes": [code_result(results[s], found[s]) for s in slugs],
    }  # fmt: skip
    schema.check(result, "amendment_check")
    result["_dre_requests"] = (client.requests_made - requests_before) if client else 0
    return result


def file_name(result: dict) -> str:
    """'lei-29-2026' for an act; '<code>-<before>-<after>' for two days of one code."""
    if result["act"]:
        short = re.sub(r"\bn\.º\s*", "", result["act"].lower())
        return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", short).encode("ascii", "ignore").decode()).strip("-")
    code = result["codes"][0]
    return f"{code['slug']}-{code['before']}-{code['after']}"


def write(result: dict, out_dir: Path) -> Path:
    result = {k: v for k, v in result.items() if not k.startswith("_")}
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{file_name(result)}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def text(result: dict) -> str:
    title = result["act"] or "changes between two days"
    lines = [f"{title}  (citations searched in the {result['database']['scope']}, database of {result['database']['as_of']})"]
    for code in result["codes"]:
        s = code["summary"]
        lines += [
            f"{code['name']}: {code['before']} -> {code['after']}",
            f"  {s['articles_changed']} article(s) changed, {s['articles_added']} added; units: {s['units_moved']} moved, {s['units_revoked_now']} newly repealed, "
            f"{s['units_rewritten']} rewritten, {s['units_spelling_only']} spelling only, {s['units_added']} added, {s['units_removed']} removed",
            f"  citations into changed articles: {s['citations_into_changed']}: {s['citations_updated_by_act']} updated by the act, {s['citations_fine']} fine, "
            f"{s['citations_left_behind']} left behind, {s['citations_not_checked']} not checked",
        ]
        for c in code["citations"]:
            if c["class"] != "left_behind":
                continue
            who, t = c["citing"], c["target"]
            hint = f"; the text is now {c['suggestion']['unit']} of {c['suggestion']['article']} (automatic suggestion, to be checked)" if c["suggestion"] else ""
            lines.append(f"  LEFT BEHIND [{c['what_happened']}] {who['instrument']}, {who['article']}{', ' + who['unit'] if who['unit'] else ''}: \"{who['quote']}\" -> {t['unit'] or 'article'} of {t['article']}{hint}")
    return "\n".join(lines)
