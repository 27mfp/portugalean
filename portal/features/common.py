"""Helpers more than one feature needs: finding an act of DRE's catalog from how a text names
it, and that act's address on DRE."""

from __future__ import annotations

import re
import unicodedata

# How the codes name an act -> the catalog's `tipo`.
KINDS = [
    (r"decreto[\s-]+lei|d\.?\s?-?l\.?", "decreto-lei"),
    (r"decreto\s+legislativo\s+regional", "decreto-legislativo-regional"),
    (r"decreto\s+regulamentar\s+regional", "decreto-regulamentar-regional"),
    (r"decreto\s+regulamentar", "decreto-regulamentar"),
    (r"lei\s+org[aâ]nica", "lei-organica"),
    (r"lei", "lei"),
    (r"portaria", "portaria"),
    (r"resolu[cç][aã]o\s+do\s+conselho\s+de\s+ministros", "resolucao-conselho-ministros"),
    (r"decreto", "decreto"),
]
NAMED = re.compile(
    r"(?P<kind>" + "|".join(k for k, _ in KINDS) + r")\s*(?:n\.?\s*[º°o]\s*)?(?P<num>\d{1,4}(?:-[A-Z])?/\d{2,4}(?:/[AM])?)",
    re.I,
)


def fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch)).lower()


def full_year(num: str) -> str:
    """'437/91' -> '437/1991' (the catalog writes four-digit years)."""
    head, _, year = num.partition("/")
    tail = ""
    if "/" in year:
        year, tail = year.split("/", 1)
        tail = "/" + tail
    if len(year) == 2:
        year = ("19" if int(year) > 30 else "20") + year
    return f"{head}/{year}{tail}"


class Acts:
    """DRE's catalog of consolidated acts, looked up by kind and number."""

    def __init__(self, catalog: dict[str, dict]):
        self.catalog = catalog
        self.by_number: dict[tuple[str, str], dict] = {}
        for row in catalog.values():
            if row.get("numero"):
                self.by_number[(row["tipo"], full_year(row["numero"]).lower())] = row

    def find(self, text: str | None) -> dict | None:
        """The catalog entry for the first act named in `text` ("Decreto-Lei n.º 160/2006", "DL 437/91"), if DRE consolidates it."""
        if not text:
            return None
        m = NAMED.search(text)
        if not m:
            return None
        kind = fold(m.group("kind"))
        tipo = next(t for k, t in KINDS if re.fullmatch(k, kind, re.I))
        return self.by_number.get((tipo, full_year(m.group("num")).lower()))

    @staticmethod
    def url(row: dict) -> str:
        """The act's consolidated text on DRE."""
        return f"https://diariodarepublica.pt/dr/legislacao-consolidada/{row['tipo']}/{row['key']}"


def acts(c) -> Acts:
    """One index per corpus, kept on the corpus (an id()-keyed cache can outlive it in tests)."""
    if not hasattr(c, "_catalog_lookup"):
        c._catalog_lookup = Acts(c.catalog)
    return c._catalog_lookup
