#!/usr/bin/env python3
"""Make the subject files (datasets/subjects/<slug>.json) from their definitions, and merge the
readings lawyers send through the issue form into them.

A subject (matéria) gathers the law of one subject across the codes and other acts. Its
definition, datasets/subjects/definitions/<slug>.json (schemas/subject_definition.schema.json),
is written by a person and proposes the core of the regime:

- acts by kind and number, each with a role (regime geral, procedimento, regulamentação…) and
  words its summary in DRE's catalog must contain; an act the catalog lacks, or whose summary
  does not confirm the subject, stops the run: nothing is written that the catalog does not say;
- sections of the codes, by their heading in DRE's structure, and ranges of articles, which
  may also name words every article in the range must contain.

Those entries are marked `"source": "definicao"`: proposed, to be confirmed by lawyers. Around
them, rules add entries marked `"source": "seed"` (automatic), each naming its rule:

- epigrafe  articles of a code whose heading contains one of the given words;
- cited     acts that the subject's articles cite, found in DRE's catalog by number or by name;
- amended   acts in DRE's catalog that amended those articles (DRE's history notes); an act
            whose catalog designation is a State Budget law is marked budget, a "norma do OE";
- title     acts whose catalog summary contains a keyword, unless it contains an excluded
            phrase. Word matches are noisy, so they are kept apart, in `related_by_title`.

The files hold no counts: how many articles an act cited or amended is computed by the page
from the database (`evidence`), so a new snapshot cannot leave a stale number behind.

A lawyer's confirmation turns an entry into `"source": "jurista"`; a withdrawal moves it to
`withdrawn`. Regenerating keeps both.

usage: python3 portal/subjects_seed.py [--db build/ptlaw.sqlite] [--as-of YYYY-MM-DD] [--check]
       python3 portal/subjects_seed.py apply ISSUE.md --by "Nome" --date YYYY-MM-DD [--act KEY] [--role ROLE]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(ROOT))
import build as core  # noqa: E402
from features.common import KINDS, NAMED, fold, full_year  # noqa: E402

SUBJECTS = ROOT / "datasets" / "subjects"
DEFINITIONS = SUBJECTS / "definitions"
GENERATOR = "portal/subjects_seed.py"

# Catalog types that are acts of personnel or administration (appointments, praise, notices):
# a keyword in their summaries says nothing about the law of a subject.
NOT_NORMATIVE = {"aviso", "aviso-extrato", "despacho-extrato", "louvor", "louvor-extracto", "alvara-extrato", "edital", "deliberacao-extrato", "regulamento-extrato", "declaracao-extrato", "mapa-oficial"}
CITED = {"external_named", "not_ingested", "historical"}
BUDGET = re.compile(r"\borcamento do estado\b")
ROLES = ["regime geral", "procedimento", "regulamentação", "regime conexo", "regime transitório", "norma do OE", "citado", "alteração", "outro"]
LISTS = ("code_sections", "code_ranges", "code_articles", "acts", "related_by_title")


def words_pattern(words: list[str]) -> re.Pattern:
    """Whole words or phrases, folded, singular or plural ('renda' finds 'rendas', not 'rendimento')."""
    alts = "|".join(re.escape(fold(w)) + r"(?:s|es)?" for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alts})(?![a-z0-9])")


def quoted(words: list[str]) -> str:
    items = [f"«{w}»" for w in words]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " ou " + items[-1]


def instrument_of(row: dict) -> str | None:
    """The pipeline's id for a catalog act: 'pt/lei/6/2006'."""
    if not row.get("numero") or not row.get("acronimo"):
        return None
    return f"pt/{row['acronimo']}/{full_year(row['numero']).lower()}"


def act_name(row: dict) -> str:
    return row.get("titulo") or row.get("designacao") or row["key"]


def summary(row: dict) -> str:
    return fold(f"{row.get('designacao') or ''} {row.get('titulo') or ''}")


class Finder:
    """Acts of DRE's catalog from how a text names them: by kind and number (two- or
    four-digit year: the catalog writes '480/99'), or by the name before ' - ' in the
    designation ('Código das Sociedades Comerciais')."""

    def __init__(self, c: core.Corpus):
        self.by_number: dict[tuple[str, str], dict] = {}
        self.by_name: dict[str, list[dict]] = defaultdict(list)
        for row in sorted(c.catalog.values(), key=lambda r: (r["tipo"], r["key"])):
            if row.get("numero"):
                self.by_number.setdefault((row["tipo"], full_year(row["numero"]).lower()), row)
            for name in {(row.get("designacao") or "").split(" - ")[0], row.get("titulo") or ""}:
                if name.strip():
                    self.by_name[fold(name).strip()].append(row)

    def number(self, tipo: str, numero: str) -> dict | None:
        return self.by_number.get((tipo, full_year(numero).lower()))

    def find(self, text: str | None) -> dict | None:
        if not text:
            return None
        m = NAMED.search(text)
        if m:
            tipo = next(t for k, t in KINDS if re.fullmatch(k, fold(m.group("kind")), re.I))
            return self.number(tipo, m.group("num"))
        rows = self.by_name.get(fold(text).strip(), [])
        return rows[0] if len(rows) == 1 else None  # two acts of the same name: no guess


def finder(c: core.Corpus) -> Finder:
    if getattr(c, "_subject_finder", None) is None:
        c._subject_finder = Finder(c)
    return c._subject_finder


def number_key(text: str) -> str | None:
    """'Decreto-Lei n.º 26/99, de 28 de janeiro' -> 'decreto-lei 26/1999', for acts outside the catalog."""
    m = NAMED.search(text or "")
    if not m:
        return None
    tipo = next(t for k, t in KINDS if re.fullmatch(k, fold(m.group("kind")), re.I))
    return f"{tipo} {full_year(m.group('num')).lower()}"


def find_section(c: core.Corpus, code: str, epigrafe: str) -> dict:
    inst = c.by_slug.get(code)
    if not inst:
        raise SystemExit(f"subjects: no code {code!r} in the database")
    want = fold(epigrafe).strip()
    found = [p for p in c.provisions.values() if p["instrument_id"] == inst["id"] and p["kind"] in core.CONTAINERS and fold(core.clean_epigrafe(p["epigrafe"])).strip() == want]
    if len(found) != 1:
        raise SystemExit(f"subjects: {len(found)} sections of {code} headed {epigrafe!r}; the definition must name exactly one")
    return found[0]


def section_articles(c: core.Corpus, section_id: str) -> list[dict]:
    """The articles under a container, in document order (DRE nests a few added articles under
    the one they follow, so articles are walked too)."""
    out, stack = [], list(reversed(c.children.get(section_id, [])))
    while stack:
        pid = stack.pop()
        p = c.provisions[pid]
        if p["kind"] == "artigo":
            out.append(p)
        stack.extend(reversed([k for k in c.children.get(pid, []) if c.provisions[k]["kind"] in core.CONTAINERS | core.TRANSPARENT | {"artigo"}]))
    return sorted(out, key=lambda a: a["ord"])


def range_articles(c: core.Corpus, code: str, first: str, last: str) -> list[dict] | None:
    """The articles of a code's own body from `first` to `last`, in document order; None if
    either end is not in the database."""
    inst = c.by_slug.get(code)
    if not inst:
        return None
    body = f"{inst['id']}#b{inst['principal_body']}/art-"
    a, b = c.provisions.get(body + first), c.provisions.get(body + last)
    if not a or not b or a["ord"] > b["ord"]:
        return None
    return [p for p in c.articles[inst["id"]] if p["body"] == inst["principal_body"] and a["ord"] <= p["ord"] <= b["ord"]]


def text_of(a: dict) -> str:
    return fold(f"{core.clean_epigrafe(a['epigrafe'])} {core.plain(a['text'] or '')}")


def evidence(c: core.Corpus, members: list[str]) -> dict[str, dict]:
    """For every act the subject's articles cite or that amended them: which articles, and the
    dates of the amendments. Keyed by entry id ('act:lei/2006-34578375', 'cited:decreto-lei 26/1999').
    Shared by the seed (to pick acts) and the page (to count them), so both say the same."""
    find = finder(c)
    codes = set(c.instruments)
    out: dict[str, dict] = {}

    def entry(ident: str) -> dict:
        return out.setdefault(ident, {"cited": [], "amended": [], "dates": set(), "row": None, "name": "", "quote": ""})

    for aid in members:
        for ref in c.outgoing.get(aid, []):
            if ref["status"] not in CITED or ref["target_instrument"] in codes:
                continue
            text = ref["target_instrument_text"] or ""
            row = find.find(text) or find.find(ref["quote"])
            if row and instrument_of(row) in codes:
                continue
            if row:
                ident = f"act:{row['tipo']}/{row['key']}"
            else:
                number = number_key(text) or number_key(ref["quote"])
                if not number:
                    continue  # "daquele diploma", a treaty, an act named only by a word: nothing to look up
                ident = f"cited:{number}"
            e = entry(ident)
            e["row"], e["name"] = row, act_name(row) if row else (text or ref["quote"])
            e["quote"] = e["quote"] or core.plain(ref["quote"])
            if aid not in e["cited"]:
                e["cited"].append(aid)
        for note in c.amendments.get(aid, []):
            row = find.find(note["amending_title"])
            if not row or instrument_of(row) in codes:
                continue
            e = entry(f"act:{row['tipo']}/{row['key']}")
            e["row"], e["name"] = row, act_name(row)
            if aid not in e["amended"]:
                e["amended"].append(aid)
            when = core.published(note["amending_title"]) or note["effective_date"]
            if when:
                e["dates"].add(when)
    return out


def load_definition(path: Path) -> dict:
    from ptlaw import schema

    definition = json.loads(path.read_text(encoding="utf-8"))
    schema.check(definition, "subject_definition", where=path.name)
    if definition["slug"] != path.stem:
        raise SystemExit(f"{path.name}: slug {definition['slug']!r} differs from the file name")
    return definition


def definitions(folder: Path = DEFINITIONS) -> list[dict]:
    return [load_definition(p) for p in sorted(folder.glob("*.json"))]


def seed(c: core.Corpus, spec: dict) -> dict:
    """One subject's entries, from its definition and the database alone."""
    find = finder(c)
    codes = set(c.instruments)
    members: dict[str, dict] = {}

    sections = []
    for s in spec["sections"]:
        p = find_section(c, s["code"], s["epigrafe"])
        for a in section_articles(c, p["id"]):
            members.setdefault(a["id"], a)
        sections.append({"id": f"sec:{s['code']}:{p['id'].split('#', 1)[1]}", "code": s["code"], "section": p["id"], "label": p["label"], "epigrafe": core.clean_epigrafe(p["epigrafe"]), "provenance": {"source": "definicao"}})

    ranges = []
    for r in spec["articles"]:
        arts = range_articles(c, r["code"], r["from"], r["to"])
        if not arts:
            raise SystemExit(f"subjects {spec['slug']}: {r['code']} articles {r['from']} to {r['to']} are not in the database")
        if r.get("confirm"):
            words = [fold(w) for w in r["confirm"]]
            for a in arts:
                if not any(w in text_of(a) for w in words):
                    raise SystemExit(f"subjects {spec['slug']}: {a['id']} contains none of {r['confirm']}; the definition says every article of the range should")
        for a in arts:
            members.setdefault(a["id"], a)
        entry = {"id": f"rng:{r['code']}/{r['from']}" + (f"-{r['to']}" if r["to"] != r["from"] else ""), "code": r["code"], "from": r["from"], "to": r["to"], "provenance": {"source": "definicao"}}
        if r.get("note"):
            entry["note"] = r["note"]
        ranges.append(entry)

    articles = []
    for rule in spec["epigrafes"]:
        inst = c.by_slug[rule["code"]]
        pattern = words_pattern(rule["words"])
        for a in c.articles[inst["id"]]:
            if a["id"] in members or a["body"] != inst["principal_body"] or not pattern.search(fold(core.clean_epigrafe(a["epigrafe"]))):
                continue
            members[a["id"]] = a
            articles.append({"id": f"art:{rule['code']}/{core.article_key(inst, a['id'])}", "code": rule["code"], "article": core.article_key(inst, a["id"]), "provenance": {"source": "seed", "rule": "epigrafe"}})

    # The proposed acts: by number, confirmed by their own summary, or the run stops.
    acts_out = []
    for d in spec["acts"]:
        row = find.number(d["tipo"], d["numero"])
        if not row:
            raise SystemExit(f"subjects {spec['slug']}: {d['tipo']} {d['numero']} is not in DRE's catalog; it cannot be proposed")
        if fold(d["confirm"]) not in summary(row):
            raise SystemExit(f"subjects {spec['slug']}: the catalog's summary of {act_name(row)} does not contain {d['confirm']!r}: {row.get('designacao')!r}")
        acts_out.append({"id": f"act:{row['tipo']}/{row['key']}", "key": row["key"], "tipo": row["tipo"], "name": act_name(row), "role": d["role"], "provenance": {"source": "definicao"}})
    taken = {x["id"] for x in acts_out}

    auto = []
    for ident, e in evidence(c, list(members)).items():
        if ident in taken:
            continue
        row = e["row"]
        if e["cited"]:
            auto.append((0, -len(e["cited"]), {"id": ident, "key": row["key"] if row else None, "tipo": row["tipo"] if row else None, "name": e["name"], "role": "citado", "provenance": {"source": "seed", "rule": "cited"}}))
        elif e["amended"]:
            budget = bool(BUDGET.search(summary(row)))
            auto.append((1 if budget else 2, -len(e["amended"]), {"id": ident, "key": row["key"], "tipo": row["tipo"], "name": e["name"], "role": "norma do OE" if budget else "alteração", "provenance": {"source": "seed", "rule": "budget" if budget else "amended"}}))
    auto.sort(key=lambda x: (x[0], x[1], x[2]["name"], x[2]["id"]))
    acts_out += [x[2] for x in auto]
    taken |= {x[2]["id"] for x in auto}

    # Keyword matches on the catalog's summaries, apart.
    pattern = words_pattern(spec["keywords"])
    excluded = words_pattern(spec["exclude"]) if spec["exclude"] else None
    related = []
    for row in sorted(c.catalog.values(), key=lambda r: (r.get("data_publicacao") or "", r["key"]), reverse=True):
        ident = f"act:{row['tipo']}/{row['key']}"
        if ident in taken or row["tipo"] in NOT_NORMATIVE or instrument_of(row) in codes:
            continue
        hay = fold(row.get("designacao") or "")
        if not pattern.search(hay) or (excluded and excluded.search(hay)):
            continue
        hit = [w for w in spec["keywords"] if words_pattern([w]).search(hay)]
        related.append({"id": ident, "key": row["key"], "tipo": row["tipo"], "name": act_name(row), "matched": hit, "provenance": {"source": "seed", "rule": "title"}})

    return {
        "slug": spec["slug"], "title": spec["title"], "scope": spec["scope"], "as_of": c.as_of,
        "seed": {"generator": GENERATOR, "definition": f"datasets/subjects/definitions/{spec['slug']}.json",
                 "epigrafes": spec["epigrafes"], "keywords": spec["keywords"], "exclude": spec["exclude"]},
        "code_sections": sections, "code_ranges": ranges, "code_articles": articles, "acts": acts_out,
        "related_by_title": related, "withdrawn": [],
    }


def merge(old: dict | None, fresh: dict) -> dict:
    """The fresh entries, keeping what lawyers did: their entries stay as they are, and an entry
    they withdrew is not brought back."""
    if not old:
        return fresh
    out = dict(fresh, withdrawn=old.get("withdrawn", []))
    gone = {w["id"] for w in out["withdrawn"]}
    # A lawyer may have moved an entry between lists (a word match confirmed as an act), so
    # their ids are kept out of every fresh list.
    mine = {name: [x for x in old.get(name, []) if x["provenance"]["source"] == "jurista"] for name in LISTS}
    keep = {x["id"] for xs in mine.values() for x in xs}
    for name in LISTS:
        out[name] = [x for x in fresh[name] if x["id"] not in keep and x["id"] not in gone] + mine[name]
    return out


def dump(subject: dict) -> str:
    return json.dumps(subject, ensure_ascii=False, indent=1) + "\n"


def write_all(c: core.Corpus, folder: Path = SUBJECTS, specs: list[dict] | None = None, check: bool = False) -> list[Path]:
    """Write (or, with check, compare) every subject file. Returns the files that changed."""
    specs = definitions() if specs is None else specs
    folder.mkdir(parents=True, exist_ok=True)
    changed = []
    for spec in specs:
        path = folder / f"{spec['slug']}.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        text = dump(merge(old, seed(c, spec)))
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            changed.append(path)
            if not check:
                path.write_text(text, encoding="utf-8")
    return changed


# ---- contributions -------------------------------------------------------------------------

BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def read_block(body: str) -> dict:
    """The machine-readable block of an issue made from one of the portal's forms."""
    from ptlaw import schema

    m = BLOCK.search(body)
    if not m:
        raise SystemExit("no JSON block in the issue body")
    data = json.loads(m.group(1))
    schema.check(data, "contribution")
    return data


def entry_label(entry: dict) -> str:
    if entry.get("name"):
        return entry["name"]
    if entry.get("epigrafe"):
        return f"{entry['label']} · {entry['epigrafe']}"
    if entry.get("from"):
        return f"{entry['code'].upper()} {entry['from']}–{entry['to']}"
    if entry.get("article"):
        return f"{entry['code'].upper()} {entry['article']}"
    return entry["id"]


def apply(subject: dict, data: dict, by: str, date: str, act: dict | None = None, role: str | None = None, note: str | None = None) -> dict:
    """A lawyer's reading, merged into a subject: confirm, withdraw, or add an act."""
    if data.get("subject") != subject["slug"]:
        raise SystemExit(f"the issue is about {data.get('subject')!r}, not {subject['slug']!r}")
    stamp = {"source": "jurista", "by": by, "date": date}
    if note:
        stamp["note"] = note
    kind = data["kind"]
    if kind in ("subject_confirm", "subject_withdraw"):
        for name in LISTS:
            for i, entry in enumerate(subject[name]):
                if entry["id"] != data.get("entry"):
                    continue
                if kind == "subject_withdraw":
                    del subject[name][i]
                    subject["withdrawn"].append({"id": entry["id"], "name": entry_label(entry), **stamp, "was": entry["provenance"]})
                    return subject
                entry = dict(entry, provenance={**stamp, "was": entry["provenance"]})
                if role and name == "acts":
                    entry["role"] = role
                if name == "related_by_title":
                    # Confirmed as part of the regime: it leaves the list of word matches.
                    del subject[name][i]
                    entry.pop("matched", None)
                    entry.setdefault("role", role or "outro")
                    subject["acts"].append(entry)
                else:
                    subject[name][i] = entry
                return subject
        raise SystemExit(f"no entry {data.get('entry')!r} in {subject['slug']}")
    if kind == "subject_add_act":
        if not act:
            raise SystemExit("--act KEY is needed: the act the reader named, as DRE's catalog keys it")
        ident = f"act:{act['tipo']}/{act['key']}"
        subject["related_by_title"] = [x for x in subject["related_by_title"] if x["id"] != ident]
        subject["withdrawn"] = [x for x in subject["withdrawn"] if x["id"] != ident]
        subject["acts"] = [x for x in subject["acts"] if x["id"] != ident]
        subject["acts"].append({"id": ident, "key": act["key"], "tipo": act["tipo"], "name": act_name(act), "role": role or "outro", "provenance": stamp})
        return subject
    raise SystemExit(f"a {kind} contribution is not a change to a subject; read it by hand")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", nargs="?", default="seed", choices=["seed", "apply"])
    parser.add_argument("issue", nargs="?", type=Path, help="apply: the issue body, saved to a file")
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "ptlaw.sqlite")
    parser.add_argument("--as-of", default="2026-12-10")
    parser.add_argument("--check", action="store_true", help="seed: fail if a committed file differs from a fresh run")
    parser.add_argument("--by", help="apply: the name the reading is recorded under")
    parser.add_argument("--date", help="apply: YYYY-MM-DD")
    parser.add_argument("--act", help="apply: catalog key of the act the reader suggested")
    parser.add_argument("--role", help="apply: the act's role (" + ", ".join(ROLES) + ")")
    parser.add_argument("--note", help="apply: a line from the reading")
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"{args.db} not found: run `make import references` first")
    c = core.Corpus(args.db, args.as_of)
    if args.command == "seed":
        changed = write_all(c, check=args.check)
        for path in changed:
            print(f"{'differs' if args.check else 'wrote'}: {path.relative_to(ROOT)}")
        if args.check and changed:
            raise SystemExit(1)
        return
    if not (args.issue and args.by and args.date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date)):
        raise SystemExit("apply needs ISSUE, --by and --date YYYY-MM-DD")
    data = read_block(args.issue.read_text(encoding="utf-8"))
    path = SUBJECTS / f"{data.get('subject')}.json"
    if not path.exists():
        raise SystemExit(f"no subject file {path}")
    act = None
    if args.act:
        act = next((r for r in c.catalog.values() if r["key"] == args.act), None)
        if not act:
            raise SystemExit(f"no act {args.act!r} in DRE's catalog")
    subject = apply(json.loads(path.read_text(encoding="utf-8")), data, args.by, args.date, act, args.role, args.note)
    path.write_text(dump(subject), encoding="utf-8")
    print(f"updated {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
