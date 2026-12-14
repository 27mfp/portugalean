"""Generate the Lean data and theorems from the database.

For each instrument: its provisions as a search tree, the references that point
into it, and theorems whose proofs are evaluated by Lean's kernel. This module is
the trust boundary between the dataset and the proofs: Lean proves statements
about the *encoded* data, so the encoding below must be faithful. It is small on
purpose, deterministic, and tested (tests/test_leangen.py): every provision id
maps to a distinct key, and the key maps back to the id.

What Lean is told, and what it works out for itself:

* told: the provisions (key, status, date) and the target key of each reference,
  or its source key for "número anterior" in a first número;
* told, then checked: the list of keyed references that do not land on a provision
  in force (``expected``). Lean recomputes that list from the tree, so a resolver
  that wrongly reported "missing" or "resolved" makes the build fail;
* never told: codes, tree invariants, search results.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict

from ptlaw import paths
from ptlaw.analysis import model as M
from ptlaw.db import connect
from ptlaw.parsers.references import tokenize

BOUND = 100000  # must equal PtLaw.M in Basic.lean
ITEM_OFFSET = 1000  # numbered items "1)" share the `sub` slot with subalíneas "i)"
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50}
_STATUS = {"in_force": ".live", "revoked": ".revoked", "suspended": ".suspended"}
_SEGMENT = re.compile(r"(art|n|al|sub|item)-([^/~]+)(?:~(\d+))?")


def _letters(value: str, base: int) -> int:
    number = 0
    for char in value.lower():
        if not "a" <= char <= "z":
            raise ValueError(value)
        number = number * base + (ord(char) - ord("a") + 1)
    return number


def _roman(value: str) -> int:
    total, previous = 0, 0
    for char in reversed(value.lower()):
        digit = _ROMAN[char]
        total += -digit if digit < previous else digit
        previous = max(previous, digit)
    return total


def encode(body: int, article: str, numero: str | None = None, alinea: str | None = None,
           sub: str | None = None, sub_kind: str | None = None, dup: int = 0) -> tuple[int, ...]:  # fmt: skip
    """(body, art, sfx, num, al, sub, dup): the fields of ``PtLaw.Key``."""
    # "Artigo único" is article 0: no act numbers an article so.
    match = re.fullmatch(r"(\d+)(?:-([A-Z]+))?", "0" if article == "unico" else article)
    if not match:
        raise ValueError(f"article designation not encodable: {article!r}")
    key = (
        body,
        int(match.group(1)),
        _letters(match.group(2), 26) if match.group(2) else 0,
        int(numero) if numero else 0,
        _letters(alinea, 27) if alinea else 0,
        0 if not sub else ITEM_OFFSET + int(sub) if sub_kind == "item" else _roman(sub),
        dup,
    )
    if any(not 0 <= part < BOUND for part in key):
        raise ValueError(f"key out of bounds: {key}")
    return key


def decode(key: tuple[int, ...]) -> str:
    """The local part of the provision id for a key with ``dup == 0``."""

    def letters(number: int, base: int) -> str:
        out = ""
        while number:
            number, digit = divmod(number, base)
            out = chr(ord("a") + digit - 1) + out
        return out

    def roman(number: int) -> str:
        out = ""
        for value, symbol in ((50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            while number >= value:
                out, number = out + symbol, number - value
        return out

    body, art, sfx, num, al, sub, _dup = key
    local = f"b{body}/art-{art or 'unico'}" + (f"-{letters(sfx, 26).upper()}" if sfx else "")
    if num:
        local += f"/n-{num}"
    if al:
        local += f"/al-{letters(al, 27)}"
    if sub:
        local += f"/item-{sub - ITEM_OFFSET}" if sub >= ITEM_OFFSET else f"/sub-{roman(sub)}"
    return local


def provision_key(provision_id: str, dup: int = 0) -> tuple[int, ...] | None:
    """Key of a provision id; ``None`` for structural containers (``#frag-``). ``dup`` tells
    apart provisions whose designations are the same (``~offset`` in an id); see ``generate``."""
    local = provision_id.split("#", 1)[1]
    if not local.startswith("b"):
        return None
    body, _, rest = local.partition("/")
    fields = {kind: value for kind, value, _offset in _SEGMENT.findall(rest)}
    sub_kind = "item" if "item" in fields else "subalinea" if "sub" in fields else None
    return encode(int(body[1:]), fields["art"], fields.get("n"), fields.get("al"), fields.get("sub") or fields.get("item"), sub_kind, dup)


def written_key(ref: sqlite3.Row) -> tuple[int, ...] | None:
    """The provision a reference names, whether or not it exists."""
    if ref["target_body"] is None or not ref["target_article"]:
        return None
    try:
        return encode(ref["target_body"], ref["target_article"], ref["target_numero"], ref["target_alinea"], ref["target_sub"], ref["target_sub_kind"])
    except (ValueError, KeyError):
        return None


def _key_lit(key: tuple[int, ...]) -> str:
    return "⟨" + ", ".join(str(part) for part in key) + "⟩"


def _previous_numero(ref: sqlite3.Row) -> bool:
    """Only a standalone relative número in this article, never an implicit list member."""
    if (ref["method"] != "relative" or ref["target_id"] != ref["source_article_id"]
            or ref["target_instrument"] != ref["source_instrument"] or ref["target_numero"] is not None):
        return False
    tokens = tokenize(ref["quote"])
    if len(tokens) != 1:
        return False
    t = tokens[0]
    return (t.start == 0 and t.end == len(ref["quote"]) and t.kind == "rel"
            and t.level == "numero" and t.which == "anterior" and not t.plural)


def _tree(nodes: list[tuple[tuple[int, ...], str, int]]) -> str:
    """Balanced search tree over nodes sorted by key, one node per line."""
    lines: list[str] = []

    def build(lo: int, hi: int) -> None:
        if lo >= hi:
            lines.append(".leaf")
            return
        mid = (lo + hi) // 2
        key, status, since = nodes[mid]
        lines.append("(.node")
        build(lo, mid)
        lines.append(f"⟨{_key_lit(key)}, {status}, {since}⟩")
        build(mid + 1, hi)
        lines.append(")")

    build(0, len(nodes))
    return "\n".join(lines)


def _wrap(items: list[str], per_line: int = 6) -> str:
    rows = [", ".join(items[i : i + per_line]) for i in range(0, len(items), per_line)]
    return "[\n  " + ",\n  ".join(rows) + "\n]" if rows else "[]"


def namespace(slug: str, instrument_id: str) -> str:
    """The Lean module of an instrument: `Cc` for a code of the corpus, and for any other
    diploma a name made from its id (`pt/dec-lei/32/2018` -> `Dec_lei_32_2018`), because
    its slug is DRE's internal key, which says nothing to a reader and is not an identifier."""
    if slug.isalpha():
        return slug.capitalize()
    return re.sub(r"[^a-z0-9]", "_", instrument_id.removeprefix("pt/")).capitalize()


def generate(*, log=print) -> dict:
    conn = connect(paths.DB_PATH)
    instruments = [dict(row) for row in conn.execute("SELECT * FROM instrument ORDER BY slug")]
    by_id = {inst["id"]: inst for inst in instruments}

    # Provisions -> keys. Where the text repeats a designation (a decree that prints the new
    # wording of another act's "Artigo 5.º" inside its own article), the n-th provision with
    # it, in document order, gets occurrence index n - 1. Counting on the key and not on the
    # id keeps every key distinct however the repeats nest, and gives every key a parent:
    # the first provision with the parent's designations has index 0.
    seen: dict[tuple, int] = defaultdict(int)

    article_date = {row["id"]: row["version_date"] for row in conn.execute("SELECT id, version_date FROM provision WHERE kind = 'artigo'")}
    nodes: dict[str, dict[tuple, tuple]] = defaultdict(dict)  # instrument -> key -> (status, since, provision id)
    key_of: dict[str, tuple] = {}
    # Not encoded: the containers (a chapter or an annex is not what a citation of an article,
    # número or alínea points at), and the few provisions whose designation no key can hold
    # ("alínea llll)" of Decreto Legislativo Regional n.º 29/2011/A, art. 4.º).
    skipped = unencodable = 0
    for row in conn.execute("SELECT id, instrument_id, article_id, status, version_date FROM provision ORDER BY instrument_id, ord"):
        try:
            key = provision_key(row["id"])
        except (ValueError, KeyError):
            key, unencodable = None, unencodable + 1
        if key is None:
            skipped += 1
            continue
        occurrence = seen[(row["instrument_id"], key)]
        seen[(row["instrument_id"], key)] += 1
        key = key[:-1] + (occurrence,)
        if occurrence >= BOUND:
            raise RuntimeError(f"key out of bounds: {key} for {row['id']}")
        date = row["version_date"] or article_date.get(row["article_id"]) or ""
        nodes[row["instrument_id"]][key] = (_STATUS[row["status"]], int(date.replace("-", "") or 0), row["id"])
        key_of[row["id"]] = key

    # Most checks use a target key. A relative reference before the first
    # número has only a source key, so it gets a separate theorem.
    refs: dict[str, list[dict]] = defaultdict(list)
    first_numero: dict[str, list[tuple[sqlite3.Row, tuple]]] = defaultdict(list)
    sources: dict[str, set[tuple]] = defaultdict(set)
    not_encoded: list[dict] = []
    for ref in conn.execute("SELECT r.*, p.instrument_id AS source_instrument FROM reference r JOIN provision p ON p.id = r.source_id ORDER BY r.id"):
        uid = ref["uid"]
        source = key_of.get(ref["source_id"])
        if source is not None:
            sources[ref["source_instrument"]].add(source)
        if ref["status"] not in M.CHECKED:
            continue
        if ref["status"] == M.TARGET_MISSING:
            # CIRC art. 51.º n.º 1 b): the article exists. Encoding a fictitious
            # n.º 0 would name the article itself. Prove the bound at the source.
            if source is not None and source[3] == 1 and _previous_numero(ref):
                first_numero[ref["source_instrument"]].append((ref, source))
                continue
            key = written_key(ref)
        else:
            key = key_of.get(ref["target_id"])
        found = nodes[ref["target_instrument"]].get(key) if key is not None and ref["target_instrument"] in by_id else None
        if key is None or ref["target_instrument"] not in by_id or (ref["status"] == M.TARGET_MISSING and found is not None):
            not_encoded.append({"uid": uid, "reference_id": ref["id"], "status": ref["status"], "reason": "the target has no key (relative form without an antecedent)"})
            continue
        refs[ref["target_instrument"]].append({
            "uid": uid, "id": int(uid, 16), "reference_id": ref["id"], "key": key, "status": ref["status"],
            "found": found[0] if found else None, "quote": ref["quote"], "source_id": ref["source_id"],
        })  # fmt: skip

    data_dir = paths.LEAN_DIR / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for stale in data_dir.glob("*.lean"):
        stale.unlink()

    manifest = {"toolchain": (paths.ROOT / "lean-toolchain").read_text().strip(), "instruments": {}, "findings": {}, "not_encoded": not_encoded, "provisions_not_encoded": skipped, "provisions_not_encodable": unencodable}
    audit: list[str] = []
    modules: dict[str, str] = {}  # compared without case: the file system may not tell `Ab` from `AB`
    for inst in instruments:
        ns = namespace(inst["slug"], inst["id"])
        if modules.setdefault(ns.lower(), inst["id"]) != inst["id"]:
            raise RuntimeError(f"two instruments would share the Lean module {ns}: {inst['id']} and {modules[ns.lower()]}")
        ordered = sorted(nodes[inst["id"]].items(), key=lambda item: item[0])
        tree_nodes = [(key, status, since) for key, (status, since, _pid) in ordered]
        inst_refs = refs[inst["id"]]
        relative = first_numero[inst["id"]]
        expected = [(r["id"], {None: "none", ".revoked": "some .revoked", ".suspended": "some .suspended"}[r["found"]]) for r in inst_refs if r["found"] != ".live"]
        source_keys = sorted(sources[inst["id"]])
        checked_count = len(inst_refs) + len(relative)
        exception_count = len(expected) + len(relative)

        out = [
            "import PtLaw.Basic",
            "",
            "/-!",
            f"{inst['name']} ({inst['id']}), consolidated text as in force on {inst['as_of']}.",
            f"Generated by `python -m ptlaw lean` from content hash {inst['content_hash'][:16]}. Do not edit.",
            "",
            f"{len(tree_nodes)} provisions; {checked_count} references into this instrument, of which",
            f"{exception_count} do not land on a provision in force; {len(source_keys)} citing provisions.",
            *([f"References checked at the source instead of by target key: {len(relative)}."] if relative else []),
            "-/",
            "",
            "set_option maxRecDepth 100000",
            "",
            f"namespace PtLaw.Data.{ns}",
            "open PtLaw",
            "",
            "/-- Every provision of the instrument, down to alíneas and items. -/",
            "def tree : T :=",
            _tree(tree_nodes),
            "",
            "/-- The data is a well-formed search tree. Evaluated by the kernel. -/",
            "theorem tree_wf : tree.wf 0 bound = true := by decide +kernel",
            "",
            "/-- No two provisions share an identifier. -/",
            "theorem keys_unique : tree.toList.Pairwise (fun a b => a.key ≠ b.key) :=",
            "  T.keys_unique tree_wf",
            "",
            "theorem tree_closed : tree.closed = true := by decide +kernel",
            "",
            "/-- Every número, alínea and item belongs to a provision that exists. -/",
            "theorem parents_exist :",
            "    ∀ n ∈ tree.toList, n.key.isArticle = true ∨ ∃ p ∈ tree.toList, p.key = n.key.parent :=",
            "  T.parent_exists tree_wf tree_closed",
            "",
            "/-- The provisions that cite something (in any instrument). -/",
            "def sources : List Key := " + _wrap([_key_lit(key) for key in source_keys]),
            "",
            "theorem sources_checked : allPresent tree sources = true := by decide +kernel",
            "",
            "/-- Every citing provision exists in this instrument. -/",
            "theorem sources_exist : ∀ k ∈ sources, ∃ n ∈ tree.toList, n.key = k :=",
            "  present_of_allPresent tree_wf sources_checked",
            "",
            "/-- References into this instrument: (reference id, key of the provision named). -/",
            "def refs : List Ref := " + _wrap([f"⟨0x{r['uid']}, {_key_lit(r['key'])}⟩" for r in inst_refs], 4),
            "",
            "/-- The references that do not land on a provision in force, as the pipeline reports them. -/",
            "def expected : List (Nat × Option Status) := " + _wrap([f"(0x{uid:010x}, {found})" for uid, found in expected], 4),
            "",
            "/-- Lean recomputes that list from the data and gets the same one. -/",
            "theorem exceptions_eq : exceptions tree refs = expected := by decide +kernel",
            "",
            "/-- Every other reference points at a provision that exists and is in force. -/",
            "theorem refs_resolve : ∀ r ∈ refs, r.id ∉ expected.map Prod.fst →",
            "    ∃ n ∈ tree.toList, n.key = r.target ∧ n.status = .live :=",
            "  fun _ hr hid => live_of_not_exception tree_wf exceptions_eq hr hid",
        ]
        theorems = ["tree_wf", "keys_unique", "tree_closed", "parents_exist", "sources_checked", "sources_exist", "exceptions_eq", "refs_resolve"]
        for r in inst_refs:
            if r["found"] == ".live":
                continue
            quote = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", r["quote"])).replace("-/", "- /")
            if r["found"] is None:
                name = f"absent_{r['uid']}"
                out += [
                    "",
                    f"/-- `{r['source_id']}` cites \"{quote}\". No provision `{decode(r['key'])}` exists in this instrument. -/",
                    f"theorem {name} : ∀ n ∈ tree.toList, n.key ≠ {_key_lit(r['key'])} :=",
                    f"  T.absent_of_statusOf? tree_wf (k := {_key_lit(r['key'])}) (by decide) (by decide +kernel)",
                ]
            else:
                kind = "repealed" if r["found"] == ".revoked" else "suspended"
                name = f"{kind}_{r['uid']}"
                out += [
                    "",
                    f"/-- `{r['source_id']}` cites \"{quote}\". The provision `{decode(r['key'])}` exists and is {kind}. -/",
                    f"theorem {name} : ∃ n ∈ tree.toList, n.key = {_key_lit(r['key'])} ∧ n.status = {r['found']} :=",
                    f"  T.exists_of_statusOf? tree_wf (k := {_key_lit(r['key'])}) (by decide +kernel)",
                ]
            theorems.append(name)
            manifest["findings"][r["uid"]] = {"theorem": f"PtLaw.Data.{ns}.{name}", "file": f"verification/PtLaw/Data/{ns}.lean", "reference_id": r["reference_id"], "key": list(r["key"])}
        for ref, source in relative:
            name = f"no_previous_numero_{ref['uid']}"
            out += [
                "",
                f"/-- `{ref['source_id']}` cites \"{ref['quote']}\" in the first número. -/",
                f"theorem {name} : tree.NoPreviousNumero {_key_lit(source)} :=",
                "  T.no_previous_numero_of_first (sources_exist _ (by decide +kernel)) rfl",
            ]
            theorems.append(name)
            manifest["findings"][ref["uid"]] = {
                "theorem": f"PtLaw.Data.{ns}.{name}", "file": f"verification/PtLaw/Data/{ns}.lean",
                "reference_id": ref["id"], "source_key": list(source),
            }
        out += ["", f"end PtLaw.Data.{ns}", ""]
        (data_dir / f"{ns}.lean").write_text("\n".join(out), encoding="utf-8")
        audit += [f"#print axioms PtLaw.Data.{ns}.{name}" for name in theorems]
        manifest["instruments"][inst["slug"]] = {
            "id": inst["id"], "namespace": f"PtLaw.Data.{ns}", "file": f"verification/PtLaw/Data/{ns}.lean",
            "provisions": len(tree_nodes), "references": checked_count, "exceptions": exception_count,
            "sources": len(source_keys), "theorems": theorems,
        }  # fmt: skip
        log(f"lean: {ns:5} {len(tree_nodes):6} provisions {checked_count:6} references {exception_count:4} exceptions")

    namespaces = [namespace(inst["slug"], inst["id"]) for inst in instruments]
    (paths.LEAN_DIR.parent / "PtLaw.lean").write_text(
        "-- Generated by `python -m ptlaw lean`. Building this file checks every theorem.\n"
        "import PtLaw.Basic\n" + "".join(f"import PtLaw.Data.{ns}\n" for ns in namespaces),
        encoding="utf-8",
    )
    core = ["Key.code_inj", "T.find?_some", "T.find?_none", "T.keys_unique", "T.exists_of_statusOf?", "T.absent_of_statusOf?",
            "T.no_previous_numero_of_first", "T.parent_exists", "live_of_not_exception", "present_of_allPresent"]  # fmt: skip
    (paths.LEAN_DIR / "Audit.lean").write_text(
        "-- Generated. Run by scripts/check_lean.py: lists the axioms every theorem depends on.\n"
        "import PtLaw\n" + "".join(f"#print axioms PtLaw.{name}\n" for name in core) + "\n".join(audit) + "\n",
        encoding="utf-8",
    )
    manifest_path = paths.LEAN_DIR.parent / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    conn.close()
    log(f"lean: wrote {len(namespaces)} data files, {len(manifest['findings'])} finding theorems, {len(not_encoded)} reference(s) not encodable")
    return manifest
