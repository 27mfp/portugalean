"""Gather what is needed to cross-check each defect candidate against the acts as
published in the Diário da República.

The consolidated text this project analyses is INCM's editorial compilation and
has no legal value. A finding there may be a slip of the legislator or a slip of
the consolidation. To tell them apart, this module fetches

* the acts that amended the *citing* article, newest first, and looks for the
  citation's exact words in them (falling back to the diploma that approved or
  republished the code);
* the acts that last amended the *target* article, and cuts out the target
  article as each of them prints it.

It writes ``build/crosscheck.json``. It decides nothing: a person reads the
excerpts and records a verdict in ``datasets/reviews/<snapshot>.json``.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3

from ptlaw import paths
from ptlaw.analysis import model as M
from ptlaw.analysis.pipeline import _BY_NUMBER_NOT_BECOME, _act_number
from ptlaw.db import connect
from ptlaw.ingestion.dre import DreClient, DreError
from ptlaw.ingestion.fetch import fetch_act
from ptlaw.parsers.references import _ACT, _act_info

_DETALHE = re.compile(r"/dr/detalhe/([^/]+)/([^/?#]+)")
MAX_SOURCE_ACTS = 14
MAX_TARGET_ACTS = 4


def plain(text: str) -> str:
    """Published HTML as comparable text: no tags, single spaces, one line per <p>/<br>."""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = text.replace("\xa0", " ").replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r" ?\n ?", "\n", text)


def squash(text: str) -> str:
    """Whitespace-insensitive form for searching a quotation."""
    return re.sub(r"\s+", " ", plain(text)).strip()


def _act_ref(url: str | None) -> tuple[str, str] | None:
    match = _DETALHE.search(url or "")
    return (match.group(1), match.group(2)) if match else None


def repeal_note(conn: sqlite3.Connection, article_id: str) -> dict | None:
    """The cited article's own repeal note. Do not choose between competing repeals."""
    notes = conn.execute(
        "SELECT p.label AS cited_article, amending_title AS act, amending_url AS url, amending_article AS article, effective_date"
        " FROM amendment a JOIN provision p ON p.id = a.provision_id"
        " WHERE p.id = ? AND p.status = 'revoked' AND a.action = 'revogado'", (article_id,),
    ).fetchall()
    if len(notes) != 1 or not re.fullmatch(r"https://diariodarepublica\.pt/dr/detalhe/[a-z-]+/[a-z0-9-]+-\d+", notes[0]["url"] or ""):
        return None
    return dict(notes[0])


# Decreto Legislativo Regional n.º 15/2021/M, annex, art. 61.º, names the regime by
# the act that approved it, then names an amendment. Decreto-Lei n.º 91/2018, art. 2.º,
# n.º 1, goes on to a second regime. Only read the approving act of the first regime.
_REGIME_HEAD = re.compile(
    r"^(?P<article>Artigo \d+\.º(?:-[A-Z]+)?)\n+(?:Remissões|Atualização de referências)\n+"
    r"(?P<clause>(?:\d+ - )?(?:Quaisquer remissões para o|As referências feitas, em qualquer diploma em vigor, ao)"
    r" regime jurídico [^,.;:\n]{1,160}?,? aprovado pel[oa] )", re.IGNORECASE | re.MULTILINE,
)
_REGIME_NEXT = re.compile(r", e (?:alterado pel[oa]|ao regime jurídico [^,.;:\n]{1,160}, publicado em anexo ao) ", re.IGNORECASE)
_REGIME_END = re.compile(
    r"(?:, constantes de lei, regulamento ou qualquer outro ac?to)?, consideram-se feitas "
    r"(?:para as disposições equivalentes do presente (?:diploma|decreto-lei)"
    r"|às normas correspondentes do Regime Jurídico [^,.;:\n]{1,160} aprovado em anexo ao presente decreto-lei)\.$",
    re.IGNORECASE | re.MULTILINE,
)
# The words before "aprovado pelo" can narrow the scope as well as name the regime.
_REGIME_LIMIT = re.compile(r"\b(?:exclusivamente|só|para (?:os )?(?:efeitos|fins))\b", re.IGNORECASE)


def _regime_redirects(text: str, instrument: dict) -> list[dict]:
    """Published wording for the reader, without assuming any particular provision has an equivalent."""
    clauses = []
    for head in _REGIME_HEAD.finditer(text):
        act = _ACT.match(text, head.end())
        if not act:
            continue
        info = _act_info(act)
        # A missing year, or an unspecified region shared by Madeira and the
        # Açores, cannot identify the act even if the catalog lacks it too.
        if info["year"] is None or (info["type"] in ("declegreg", "decregulreg") and not info["region"]):
            continue
        if (info["type"] != instrument["acronimo"] or info["year"] != instrument["ano"]
                or (info["number"], info["region"] or info["series"]) != _act_number(instrument["numero"])):
            continue
        following = _REGIME_NEXT.match(text, act.end())
        last = _ACT.match(text, following.end()) if following else act
        end = _REGIME_END.match(text, last.end()) if last else None
        if not end:
            continue
        line = text[head.start("clause") : end.end()]
        if _BY_NUMBER_NOT_BECOME.search(line) or _REGIME_LIMIT.search(line):
            continue
        clause = {"article": head["article"], "text": line}
        # Artigo 61.º is in the annex. Artigo 3.º of the approving act is the repeal.
        annexes = re.findall(r"^ANEXO(?: [IVX]+)?$", text[:head.start()], re.MULTILINE)
        if annexes:
            clause["annex"] = annexes[-1]
        clauses.append(clause)
    return clauses


def article_blocks(act_text: str, designation: str, within_article: str | None = None) -> list[str]:
    """Every printing of article ``designation`` in an act, optionally only inside
    the act's own article ``within_article`` ("Artigo 278.º", amending a code).

    An act that approves a code prints "Artigo 3.º" twice, once for itself and once
    for the code, so all occurrences are returned and the reader tells them apart.
    """
    number, _, suffix = designation.partition("-")
    # The 1966 Código Civil prints "ARTIGO 1937.º".
    heading = rf"(?m)^[ «\"]*(?:Artigo|ARTIGO) {number}\.º" + (rf"[ -]{suffix}\b" if suffix else r"(?![ -]?[A-Z]\b)")
    spans = [(0, len(act_text))]
    own = re.search(r"\d+", within_article or "")
    if own:
        n = int(own.group(0))
        spans = []
        for match in re.finditer(rf"(?m)^Artigo {n}\.º", act_text):
            following = re.search(rf"(?m)^Artigo {n + 1}\.º", act_text[match.start() :])
            spans.append((match.start(), match.start() + following.start() if following else len(act_text)))
    blocks = []
    for lo, hi in spans:
        for found in re.finditer(heading, act_text[lo:hi]):
            start = lo + found.start()
            end = re.search(r"(?m)^[ «\"]*(?:Artigo|ARTIGO) \d+\.º|»", act_text[start + 10 : hi])
            block = act_text[start : start + 10 + end.start() if end else min(hi, start + 8000)].strip()[:8000]
            if block not in blocks:
                blocks.append(block)
    return blocks


def _repealed_lines(blocks: list[str], target: sqlite3.Row) -> list[str]:
    """Lines of an article, as an act prints it, that show the target as repealed."""
    pattern = {
        "numero": rf"(?m)^\s*{re.escape(target['designation'])} - \(Revogad[^\n]*",
        "alinea": rf"(?m)^\s*{re.escape(target['designation'])}\) \(Revogad[^\n]*",
    }.get(target["kind"], r"(?m)^\s*\(Revogad[^\n]*")
    return [match.group(0).strip()[:80] for block in blocks for match in re.finditer(pattern, block)][:3]


def _repeal_clauses(act_text: str, designation: str) -> list[str]:
    """Sentences of an act that repeal something and name the article."""
    number, _, suffix = designation.partition("-")
    name = rf"\b{number}\.º" + (rf"-{suffix}\b" if suffix else r"(?!-[A-Z])")
    clauses = []
    for match in re.finditer(r"(?:É|São|são|é)\s+(?:igualmente\s+)?revogad[^\n]*(?:\n\n?[a-z]\) [^\n]*)*", act_text):
        for line in match.group(0).split("\n"):
            if re.search(name, line):
                clauses.append(line.strip()[:400])
    return clauses[:3]


_SAVINGS = re.compile(
    r"continua[m]?(?:-se)? a aplicar|mant[êe]m(?:-se)? (?:em vigor|aplicáve)|reda[c]?ção anterior|aplica(?:m)?-se (?:apenas )?a(?:os)? |"
    r"aplicável a partir|produz(?:em)? efeitos|regime transitório",
    re.IGNORECASE,
)


def _savings_clauses(act_text: str, designation: str) -> list[str]:
    """Lines of an act that may keep a repealed provision alive for some cases.

    Two places are read: any line that names the article together with words of
    transitional law, and the lines right after a repeal clause that names it. They
    are shown to the reviewer; nothing is decided from them.
    """
    number, _, suffix = designation.partition("-")
    name = re.compile(rf"\b{number}\.º" + (rf"-{suffix}\b" if suffix else r"(?!-[A-Z])"))
    found = [line.strip() for line in act_text.split("\n") if name.search(line) and _SAVINGS.search(line) and "revogad" not in line.lower()[:40]]
    for match in re.finditer(r"(?:É|São|são|é)\s+(?:igualmente\s+)?revogad[^\n]*(?:\n\n?[a-z]\) [^\n]*)*", act_text):
        if name.search(match.group(0)):
            after = act_text[match.end() : match.end() + 1500]
            stop = re.search(r"(?m)^Artigo \d+\.º", after)
            found += [line.strip() for line in after[: stop.start() if stop else None].split("\n") if _SAVINGS.search(line)]
    return list(dict.fromkeys(line[:500] for line in found))[:4]


def _contexts(haystack: str, needle: str, width: int = 260, limit: int = 3) -> list[str]:
    out, position = [], 0
    while len(out) < limit:
        position = haystack.find(needle, position)
        if position < 0:
            break
        out.append(haystack[max(0, position - width) : position + len(needle) + 120])
        position += len(needle)
    return out


def crosscheck(*, interval: float = 1.0, log=print) -> dict:
    conn = connect(paths.DB_PATH)
    client = DreClient(min_interval=interval)
    instruments = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM instrument")}
    findings = conn.execute(
        "SELECT f.id, f.rank, f.rule, f.explanation, r.* FROM finding f JOIN reference r ON r.id = f.reference_id"
        " WHERE f.rank IS NOT NULL ORDER BY f.rank"
    ).fetchall()

    def act(url: str | None) -> dict | None:
        ref = _act_ref(url)
        if ref is None:
            return None
        try:
            return fetch_act(client, paths.RAW_DIR, *ref, log=log)
        except DreError as exc:
            log(f"crosscheck: {url}: {exc}")
            return None

    def amendments(article_id: str) -> list[sqlite3.Row]:
        return conn.execute("SELECT * FROM amendment WHERE provision_id = ? ORDER BY seq", (article_id,)).fetchall()

    out = {}
    for finding in findings:
        uid = finding["uid"]
        source_article = conn.execute("SELECT * FROM provision WHERE id = ?", (finding["source_article_id"],)).fetchone()
        source_inst = instruments[source_article["instrument_id"]]
        quote = squash(finding["quote"])
        # The citation with the words around it: short citations ("n.º 2") occur many
        # times in an article, the sentence they sit in does not.
        article_text = source_article["text"] or ""
        line_start = article_text.rfind("\n", 0, finding["start"]) + 1
        line_end = article_text.find("\n", finding["end"])
        line_end = len(article_text) if line_end < 0 else line_end
        window = squash(article_text[max(line_start, finding["start"] - 90) : min(line_end, finding["end"] + 60)])
        numero = re.search(r"/n-(\d+)", finding["source_id"])
        record = {"finding": finding["id"], "rank": finding["rank"], "rule": finding["rule"], "explanation": finding["explanation"],
                  "quote": quote, "window": window, "source_article": source_article["id"], "citing_text": [], "target_text": []}  # fmt: skip

        # --- the citing words, in the acts that wrote the citing article -----------
        # Looked for inside the citing article as each act prints it, so that the same
        # words elsewhere in the act do not count.
        candidates = [(row["amending_title"], row["amending_url"], row["amending_article"]) for row in amendments(source_article["id"])][:MAX_SOURCE_ACTS]
        candidates.append((f"{source_inst['name']} as published", source_inst["original_url"], None))
        for title, url, within in candidates:
            record_act = act(url)
            if record_act is None:
                continue
            text = plain(record_act.get("TextoFormatado") or record_act.get("Texto") or "")
            blocks = article_blocks(text, source_article["designation"], within) or article_blocks(text, source_article["designation"])
            flat = [re.sub(r"\s+", " ", block) for block in blocks]
            hits = [context for block in flat for context in _contexts(block, window, limit=1)]
            loose = [context for block in flat for context in _contexts(block, quote, limit=1)] if not hits else []
            # How this act prints the citing número: "[...]" or "..." means left as it was,
            # "(Anterior n.º X.)" a renumbering. A later act printing other words here would
            # contradict the consolidated text.
            unit_lines = [m.group(0).strip()[:200] for block in blocks for m in re.finditer(rf"(?m)^\s*{numero.group(1)} - [^\n]*", block)] if numero else []
            record["citing_text"].append({"act": title, "url": url, "pdf": record_act.get("URL_PDF"), "found": bool(hits),
                                          "citation_alone_found": bool(hits or loose), "printings_of_article": len(blocks),
                                          "citing_numero_as_printed": unit_lines[:3], "contexts": (hits or loose)[:2]})  # fmt: skip
            if hits:
                break

        # --- the target article, as the acts that last touched it print it -----------
        target_article = None
        if finding["target_id"]:
            row = conn.execute("SELECT article_id FROM provision WHERE id = ?", (finding["target_id"],)).fetchone()
            target_article = conn.execute("SELECT * FROM provision WHERE id = ?", (row["article_id"],)).fetchone() if row else None
        if target_article is not None:
            target = conn.execute("SELECT kind, designation FROM provision WHERE id = ?", (finding["target_id"],)).fetchone()
            target_inst = instruments[target_article["instrument_id"]]
            record["target_article"] = target_article["id"]
            record["target_consolidated"] = target_article["text"][:3000]
            # The approving decree and its annex may share the same repeal note, even
            # though the redirect names only the regime in the annex (DL 317/2009).
            note = None
            if finding["status"] == M.RESOLVED_REVOKED and target_article["body"] == target_inst["principal_body"]:
                note = repeal_note(conn, target_article["id"])
            changes = amendments(target_article["id"])
            record["target_notes"] = [row["raw"] and re.sub(r"<[^>]+>", "", row["raw"])[:240] for row in changes[:6]]
            acts = [(row["amending_title"], row["amending_url"], row["amending_article"], row["action"]) for row in changes[:MAX_TARGET_ACTS]]
            acts.append((f"{target_inst['name']} as published", target_inst["original_url"], None, None))
            for title, url, within, action in acts:
                record_act = act(url)
                if record_act is None:
                    continue
                text = plain(record_act.get("TextoFormatado") or record_act.get("Texto") or "")
                blocks = article_blocks(text, target_article["designation"], within) or article_blocks(text, target_article["designation"])
                record["target_text"].append({
                    "act": title, "url": url, "pdf": record_act.get("URL_PDF"), "amending_article": within, "blocks": blocks[:3],
                    "printed_as_repealed": _repealed_lines(blocks, target), "repeal_clauses": _repeal_clauses(text, target_article["designation"]),
                    "savings_clauses": _savings_clauses(text, target_article["designation"]) if finding["rule"] != "nonexistent_target" else [],
                })  # fmt: skip
                if (note and action == "revogado" and url == note["url"] == record_act.get("url")
                        and str(record_act.get("Id")) == url.rsplit("-", 1)[-1]):
                    redirects = _regime_redirects(text, target_inst)
                    if redirects:
                        record["target_text"][-1]["possible_redirects"] = redirects
        out[uid] = record
        found = next((entry["act"] for entry in record["citing_text"] if entry["found"]), None)
        log(f"crosscheck: #{finding['rank']:<3} {finding['id']} citing words {'found in ' + found if found else 'NOT found in any act fetched'}")

    path = paths.BUILD_DIR / "crosscheck.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    conn.close()
    log(f"crosscheck: {len(out)} finding(s), {client.requests_made} request(s) to DRE -> {path}")
    return out
