#!/usr/bin/env python3
"""Build the Lean project and audit it.

1. Source guard: no `sorry`, `axiom`, `native_decide` or other escape hatch anywhere
   under verification/ (comments excluded).
2. `lake build`: the kernel checks every theorem.
3. Axiom audit: every theorem may depend only on the three axioms that `decide`
   and `omega` use. Anything else fails.

Exit code 0 only if all three pass.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = {"propext", "Classical.choice", "Quot.sound"}
FORBIDDEN = re.compile(r"\b(sorry|admit|axiom|native_decide|unsafe|implemented_by|extern|opaque|partial|ofReduceBool|csimp)\b")


def strip_comments(source: str) -> str:
    out, depth, i = [], 0, 0
    while i < len(source):
        if source.startswith("/-", i):
            depth, i = depth + 1, i + 2
        elif depth and source.startswith("-/", i):
            depth, i = depth - 1, i + 2
        elif depth:
            i += 1
        elif source.startswith("--", i):
            i = source.find("\n", i) if "\n" in source[i:] else len(source)
        else:
            out.append(source[i])
            i += 1
    return "".join(out)


def main() -> int:
    failures = []
    files = sorted((ROOT / "verification").rglob("*.lean"))
    for path in files:
        for match in FORBIDDEN.finditer(strip_comments(path.read_text(encoding="utf-8"))):
            failures.append(f"{path.relative_to(ROOT)}: forbidden `{match.group(1)}`")
    print(f"source guard: {len(files)} file(s), {len(failures)} violation(s)")

    build = subprocess.run(["lake", "build"], cwd=ROOT, capture_output=True, encoding="utf-8")
    print(f"lake build: exit {build.returncode}")
    if build.returncode != 0:
        print(build.stdout[-4000:], build.stderr[-4000:])
        return 1

    audit = subprocess.run(["lake", "env", "lean", "verification/PtLaw/Audit.lean"], cwd=ROOT, capture_output=True, encoding="utf-8")
    if audit.returncode != 0:
        print(audit.stdout[-4000:], audit.stderr[-4000:])
        return 1
    theorems, used = 0, set()
    for line in re.sub(r"\n\s+", " ", audit.stdout).splitlines():
        match = re.match(r"'(.+)' depends on axioms: \[(.*)\]", line)
        if match:
            theorems += 1
            axioms = {name.strip() for name in match.group(2).split(",")}
            used |= axioms
            if axioms - ALLOWED:
                failures.append(f"{match.group(1)}: axioms {sorted(axioms - ALLOWED)}")
        elif "does not depend on any axioms" in line:
            theorems += 1
        elif line.strip():
            failures.append(f"unexpected audit output: {line[:200]}")
    expected = sum(1 for line in (ROOT / "verification/PtLaw/Audit.lean").read_text(encoding="utf-8").splitlines() if line.startswith("#print axioms"))
    if theorems != expected:
        failures.append(f"audit covered {theorems} theorems, expected {expected}")
    print(f"axiom audit: {theorems} theorem(s); axioms used: {sorted(used)}")

    for failure in failures:
        print("FAIL", failure)
    manifest = ROOT / "verification" / "manifest.json"
    record = {
        "ok": not failures, "theorems_audited": theorems, "axioms": sorted(used), "failures": failures,
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.exists() else None,
        "lean": subprocess.run(["lake", "env", "lean", "--version"], cwd=ROOT, capture_output=True, encoding="utf-8").stdout.strip(),
    }
    build_dir = Path(os.environ.get("PTLAW_BUILD_DIR", ROOT / "build"))
    build_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / "lean_check.json").write_text(json.dumps(record, indent=1) + "\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
