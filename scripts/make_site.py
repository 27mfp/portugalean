#!/usr/bin/env python3
"""Write the project's web pages into build/site: index.html, quadro.html and the candidates.

Every number and every finding on the pages is read from reports/<as-of>/report.json (the
nine codes, reviewed), reports/<as-of>-all/report.json.gz (every consolidated diploma,
not reviewed) and the verdicts under datasets/reviews/contributed/. The line of each
theorem is looked up in the committed Lean files. Nothing is typed here but the copy, in
Portuguese and English.

usage: python3 scripts/make_site.py [--as-of YYYY-MM-DD] [--out DIR]
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import shutil
from collections import Counter
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/microchipgnu/portugalean"
SITE = "https://microchipgnu.github.io/portugalean/"
REVIEW = REPO + "/issues/new?template=contest-finding.yml"
GUIDE = REPO + "/blob/main/CONTRIBUTING.md"
AGENT_PROMPT = f"Read {GUIDE} and follow it."
RULES = ["nonexistent_target", "repealed_target", "suspended_target", "repealed_act"]


def e(text: object) -> str:
    return html.escape(str(text), quote=True)


def both(pt: str, en: str) -> str:
    """The same sentence in the two languages; the page shows one."""
    return f'<span class="pt">{pt}</span><span class="en">{en}</span>'


def number(value: int) -> str:
    return both(f"{value:,}".replace(",", "."), f"{value:,}")


def where(path: str) -> str:
    """"Diploma > Anexo > ... > Artigo 463.º > n.º 3" -> "Artigo 463.º, n.º 3"."""
    return ", ".join(path[max(path.find("Artigo"), 0):].split(" > "))


def theorem_lines() -> dict[str, tuple[str, int]]:
    """Fully qualified theorem name -> (file, line), from the committed Lean data."""
    found = {}
    for path in sorted((ROOT / "verification/PtLaw/Data").glob("*.lean")):
        for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = re.match(r"theorem (\w+)", line)
            if match:
                found[f"PtLaw.Data.{path.stem}.{match.group(1)}"] = (str(path.relative_to(ROOT)), index)
    return found


def verdicts(nine: dict, as_of: str) -> dict[str, list[list[str]]]:
    """Finding id -> [[tier, verdict, by, note], ...]. Tiers: ai, lawyer, person."""
    found: dict[str, list[list[str]]] = {}
    for defect in nine["defects"]:
        review = defect["review"]
        if review:
            ai = review["reviewer"].startswith("AI agent")
            by = "Claude, for the project" if ai else review["reviewer"]
            found.setdefault(defect["id"], []).append(["ai" if ai else "person", review["verdict"], by, review["note"]])
    for path in sorted((ROOT / "datasets/reviews/contributed" / as_of).glob("F-*.json")):
        review = json.loads(path.read_text(encoding="utf-8"))
        reviewer = review["reviewer"]
        tier = {"ai_agent": "ai", "lawyer": "lawyer", "person": "person"}[reviewer["kind"]]
        by = f"{reviewer['model']}, run by @{reviewer['github']}" if tier == "ai" else reviewer.get("name") or f"@{reviewer['github']}"
        found.setdefault(review["finding"], []).append([tier, review["verdict"], by, review["note"]])
    return found


WHAT = {
    "nonexistent_target": ("Remete para «{q}», que não existe no texto.", "Cites “{q}”, which does not exist in the text."),
    "repealed_target": ("Remete para «{q}», que está revogado.", "Cites “{q}”, which is repealed."),
    "suspended_target": ("Remete para «{q}», que está suspenso.", "Cites “{q}”, which is suspended."),
    "repealed_act": ("Remete para «{q}», de um diploma sem nenhum artigo em vigor.", "Cites “{q}”, of an act with no article left in force."),
}
VERDICT = {
    "confirmed": ("confirmado nos diplomas publicados", "confirmed in the acts as published"),
    "uncertain": ("incerto: pode ainda produzir efeitos", "uncertain: may still be doing its job"),
    "rejected": ("rejeitado: não é um defeito", "rejected: not a defect"),
}


def review_link(finding: str) -> str:
    return f"{REVIEW}&finding={quote(finding)}&title={quote(finding + ': ')}"


def finding_card(defect: dict, lines: dict, read: list[list[str]]) -> str:
    source, formal, published = defect["source"], defect["formal"] or {}, defect["as_published"] or {}
    code = source["instrument"].split(" - ")[0]
    verified = defect["classification"] == "verified_structural_defect"
    context = e(defect["context"]).replace("⟦", "<mark>").replace("⟧", "</mark>")
    pt, en = WHAT[defect["rule"]]
    links = [f'<a href="{e(source["url"])}">{both("Texto consolidado", "Consolidated text")}</a>']
    act = published.get("citing_words_found_in") or {}
    if act.get("url"):
        links.append(f'<a href="{e(act["url"])}">{both("Diploma publicado", "Act as published")}</a>')
    if formal.get("theorem") in lines:
        file, line = lines[formal["theorem"]]
        links.append(f'<a href="{REPO}/blob/main/{file}#L{line}">{both("Teorema em Lean", "Lean theorem")}</a>')
    by_ai = [r for r in read if r[0] == "ai"]
    by_lawyers = [r for r in read if r[0] == "lawyer"]
    lawyer = both(*VERDICT[by_lawyers[0][1]]) + " · " + e(by_lawyers[0][2]) if by_lawyers else both("ainda ninguém", "nobody yet")
    notes = "".join(f"<p><b>{e(by)}:</b> {e(note)}</p>" for _tier, _verdict, by, note in read)
    return f"""
<article class="finding" data-state="{'verified' if verified else 'potential'}" data-code="{e(code)}">
  <header>
    <span class="tag {'ok' if verified else 'open'}">{both('Verificado', 'Verified') if verified else both('Por decidir', 'Open')}</span>
    <h3>{e(where(source['path']))}</h3>
    <span class="code">{e(code)}</span>
  </header>
  <p class="what">{both(pt.format(q=e(defect['quote'])), en.format(q=e(defect['quote'])))}</p>
  <blockquote lang="pt">{context}</blockquote>
  <dl>
    <div><dt>{both('Lido por IA', 'Read by AI')}</dt><dd>{both(*VERDICT[by_ai[0][1]]) if by_ai else both('ainda não', 'not yet')}</dd></div>
    <div><dt>{both('Jurista', 'Lawyer')}</dt><dd class="{'' if by_lawyers else 'missing'}">{lawyer}</dd></div>
    <div><dt>Lean</dt><dd>{both('provado pelo kernel', 'proved by the kernel') if formal.get('kernel_checked') else both('sem teorema', 'no theorem')}</dd></div>
  </dl>
  <details><summary>{both('Notas de quem leu (em inglês)', 'Notes of those who read it')}</summary>{notes}</details>
  <footer>
    <span class="links">{' · '.join(links)}</span>
    <a class="button small" href="{e(review_link(defect['id']))}">{both('Rever ou contestar', 'Review or contest')}</a>
    <code>{e(defect['id'])}</code>
  </footer>
</article>"""


def board_data(full: dict, read: dict) -> dict:
    """What quadro.html shows, with instruments listed once."""
    coverage = {inst["id"]: inst for inst in full["coverage"]["instruments"]}
    position: dict[str, int] = {}
    instruments: list[list] = []

    def instrument(inst_id: str) -> int:
        if inst_id not in position:
            inst = coverage[inst_id]
            position[inst_id] = len(instruments)
            instruments.append([inst["act"], inst["name"], inst["url"], 0 if inst["articles_in_force"] else 1])
        return position[inst_id]

    candidates = []
    for defect in full["defects"]:
        source, target = defect["source"]["provision"].split("#")[0], defect["expected_target"]["instrument"]
        candidates.append({
            "i": defect["id"], "k": RULES.index(defect["rule"]), "w": where(defect["source"]["path"]),
            "s": instrument(source), "t": instrument(target) if target != source else -1,
            "q": defect["quote"], "c": defect["context"], "f": defect["resolution"]["confidence"],
            "l": 1 if (defect["formal"] or {}).get("kernel_checked") else 0,
            "v": 1 if defect["classification"] == "verified_structural_defect" else 0,
            "r": [review[:3] for review in read.get(defect["id"], [])],
            # The act as published in which the cross-check found the citing words, if it found them.
            "p": (((defect["as_published"] or {}).get("citing_words_found_in")) or {}).get("url") or "",
        })  # fmt: skip
    return {"snapshot": full["snapshot"], "instruments": instruments, "candidates": candidates}


def page(title: str, body: str, script: str, here: str) -> str:
    home = "" if here == "index" else "index.html"
    return f"""<!DOCTYPE html>
<html lang="pt" data-lang="pt">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="Static analysis of the cross-references in Portuguese legislation, with the structural facts checked by the Lean 4 kernel.">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="Quando um artigo remete para outro, esse outro existe e está em vigor? Os candidatos, a frase, o diploma e a prova.">
<meta property="og:image" content="{SITE}banner.jpg">
<meta name="twitter:card" content="summary_large_image">
<style>{CSS}</style>
</head>
<body>
<p class="notice">{both('Não é uma versão oficial da lei nem aconselhamento jurídico. O texto com valor legal é o do <a href="https://diariodarepublica.pt">Diário da República</a>.',
                        'Not an official version of the law and not legal advice. The authoritative text is the <a href="https://diariodarepublica.pt">Diário da República</a>.')}</p>
<nav>
  <a class="brand" href="{home}#top">portugalean</a>
  <a href="lei/">{both('Ler a lei', 'Read the law')}</a>
  <a href="{home}#resultados">{both('Resultados', 'Findings')}</a>
  <a href="quadro.html">{both('Quadro', 'Board')}</a>
  <a href="{home}#metodo">{both('Método', 'Method')}</a>
  <a href="{home}#participar">{both('Participar', 'Take part')}</a>
  <span class="spacer"></span>
  <button id="lang" aria-label="Language">{both('EN', 'PT')}</button>
  <a class="button small" href="{REPO}">GitHub</a>
</nav>
<main id="top">
{body}
</main>
<footer class="page">
  <p>{both('Fonte: Diário da República Eletrónico, legislação consolidada. Código sob licença MIT; o texto legislativo não é abrangido por ela.',
            'Source: Diário da República Eletrónico, consolidated legislation. Code under the MIT licence; the legislative text is not covered by it.')}</p>
  <p><a href="{REPO}">GitHub</a> · <a href="{GUIDE}">{both('Como contribuir', 'How to contribute')}</a> · <a href="candidates.json">candidates.json</a></p>
</footer>
<script>{LANG_JS}{script}</script>
</body>
</html>
"""


def index(nine: dict, full: dict | None, read: dict) -> str:
    counts, coverage, defects = nine["counts"], nine["coverage"], nine["defects"]
    lines = theorem_lines()
    checked = sum(inst["lean"]["references_checked"] or 0 for inst in coverage["instruments"])
    per_instrument = Counter(d["source"]["provision"].split("#")[0] for d in defects)
    codes = sorted({d["source"]["instrument"].split(" - ")[0] for d in defects})
    tiles = [
        (counts["instruments"], "diplomas lidos à mão", "instruments checked by hand"),
        (counts["provisions"], "disposições com identificador", "provisions with an identifier"),
        (counts["references"], "remissões extraídas", "cross-references extracted"),
        (checked, "verificadas pelo kernel do Lean", "checked by the Lean kernel"),
        (counts["defect_candidates"], "remetem para norma inexistente ou revogada", "point at a missing or repealed provision"),
        (counts["verified_structural_defects"], "confirmam-se nos diplomas publicados", "hold up in the acts as published"),
    ]
    rows = "".join(
        f"""<tr><td><a href="{e(inst['url'])}">{e(inst['name'].split(' - ')[0])}</a></td><td>{number(inst['articles'])}</td>
<td>{number(inst['provisions'])}</td><td>{number(inst['references'])}</td><td>{number(inst['lean']['references_checked'] or 0)}</td>
<td>{number(per_instrument[inst['id']])}</td></tr>"""
        for inst in coverage["instruments"]
    )
    chips = "".join(f'<button class="chip" data-filter="code:{e(code)}">{e(code)}</button>' for code in codes)
    steps = [
        ("Ler", "Read", "O texto consolidado de cada diploma é descarregado do Diário da República Eletrónico e guardado tal como veio.",
         "The consolidated text of each act is downloaded from the Diário da República Eletrónico and kept as received."),
        ("Identificar", "Identify", "Cada artigo, número e alínea recebe um identificador estável. O texto nunca é alterado.",
         "Every artigo, número and alínea gets a stable identifier. The text is never changed."),
        ("Resolver", "Resolve", "Uma gramática encontra as remissões e diz para onde apontam. Na dúvida, a resposta é «ambíguo», não «erro».",
         "A grammar finds the cross-references and says where they point. When in doubt the answer is “ambiguous”, not “error”."),
        ("Provar e comparar", "Prove and compare", "O kernel do Lean confirma cada facto sobre os dados; depois cada caso é lido nos diplomas tal como foram publicados.",
         "The Lean kernel confirms each fact about the data; then each case is read in the acts as they were published."),
    ]
    read_here = [read.get(d["id"], []) for d in defects]
    by_ai = sum(1 for reviews in read_here if any(r[0] == "ai" for r in reviews))
    by_lawyers = sum(1 for reviews in read_here if any(r[0] == "lawyer" for r in reviews))

    corpus = ""
    if full:
        all_counts, all_defects = full["counts"], full["defects"]
        unread = sum(1 for d in all_defects if not read.get(d["id"]))
        corpus_tiles = [
            (all_counts["instruments"], "diplomas consolidados", "consolidated acts"),
            (all_counts["provisions"], "disposições", "provisions"),
            (all_counts["references"], "remissões extraídas", "cross-references extracted"),
            (full["lean"]["theorems_audited"], "teoremas verificados pelo Lean", "theorems checked by Lean"),
            (all_counts["defect_candidates"], "candidatos", "candidates"),
            (unread, "ainda não lidos por ninguém", "not yet read by anyone"),
        ]
        corpus = f"""
<section id="corpus">
  <h2>{both('Todo o Diário da República', 'The whole Diário da República')}</h2>
  <p>{both('O mesmo programa correu sobre todos os diplomas consolidados. Aqui a maior parte não foi lida: são candidatos, e parte deles vai revelar-se falso alarme. Cada um precisa de alguém que abra o diploma e diga se é verdade.',
            'The same program ran over every consolidated act. Most of these results have not been read: they are candidates, and some will turn out to be false alarms. Each one needs someone to open the act and say whether it is true.')}</p>
  <div class="tiles">{''.join(f'<div class="tile"><b>{number(value)}</b><span>{both(pt, en)}</span></div>' for value, pt, en in corpus_tiles)}</div>
  <p class="actions"><a class="button" href="quadro.html">{both('Abrir o quadro de candidatos', 'Open the candidate board')}</a></p>
</section>"""

    people = Counter()
    for reviews in read.values():
        for tier, _verdict, by, _note in reviews:
            people[(tier, by)] += 1
    tier_names = {"ai": ("IA", "AI"), "lawyer": ("Jurista", "Lawyer"), "person": ("Pessoa", "Person")}
    reviewers = "".join(
        f"<tr><td>{e(by)}</td><td>{both(*tier_names[tier])}</td><td>{number(total)}</td></tr>"
        for (tier, by), total in sorted(people.items(), key=lambda item: (-item[1], item[0]))
    )

    body = f"""
<section class="hero">
  <p class="kicker">{both(f'Instantâneo de {e(nine["snapshot"])}', f'Snapshot of {e(nine["snapshot"])}')}</p>
  <h1>{both('As remissões da lei portuguesa, verificadas em Lean.', 'The cross-references of Portuguese law, checked in Lean.')}</h1>
  <p class="lede">{both('Quando um artigo remete para outro, esse outro existe e está em vigor? Um programa lê os diplomas, segue cada remissão e o Lean confirma o resultado. O que falha é mostrado aqui, com a frase, o diploma e a prova, para que qualquer pessoa o possa verificar.',
                         'When one article points to another, does that other one exist, and is it in force? A program reads the acts and follows every reference, and Lean confirms the result. What fails is shown here with the sentence, the act and the proof, so that anyone can check it.')}</p>
  <p class="actions"><a class="button" href="quadro.html">{both('Rever um candidato', 'Review a candidate')}</a> <a class="button ghost" href="#participar">{both('Como participar', 'How to take part')}</a></p>
  <a class="reader" href="lei/"><span class="title">{both('Ler os códigos →', 'Read the codes →')}</span>
    <span class="what">{both(f'Os nove códigos, artigo a artigo. Cada remissão é uma ligação para o número ou a alínea que cita, cada artigo mostra o que o cita, e um documento pode ser conferido contra eles. Texto do DRE a {e(nine["snapshot"])}, sem atualização diária.',
                            f'The nine codes, article by article. Every cross-reference links to the número or alínea it cites, every article shows what cites it, and a document can be checked against them. DRE\'s text as of {e(nine["snapshot"])}, not updated daily.')}</span></a>
</section>

<section id="resultados">
  <h2>{both('Nove códigos, lidos um a um', 'Nine codes, read one by one')}</h2>
  <div class="tiles">{''.join(f'<div class="tile"><b>{number(value)}</b><span>{both(pt, en)}</span></div>' for value, pt, en in tiles)}</div>
  <div class="progress">
    <div><b>{number(len(defects))}</b> {both('candidatos', 'candidates')}</div>
    <div><b>{number(by_ai)}</b> {both('lidos por IA nos diplomas publicados', 'read by an AI in the acts as published')}</div>
    <div class="{'' if by_lawyers else 'missing'}"><b>{number(by_lawyers)}</b> {both('lidos por um jurista', 'read by a lawyer')}</div>
  </div>
  <p>{both('São factos sobre o texto, não conclusões jurídicas: a maior parte são remissões desatualizadas que um jurista lê sem tropeçar. A comparação com os diplomas publicados foi feita por IA. Falta a leitura de quem sabe: se é jurista, escolha um e diga se concorda.',
            'These are facts about the text, not legal conclusions: most are stale references a practitioner reads past. The comparison with the published acts was made by an AI. What is missing is a reading by someone who knows the law: if that is you, pick one and say whether you agree.')}</p>
  <p class="chips"><button class="chip on" data-filter="all">{both('Todos', 'All')}</button><button class="chip" data-filter="state:verified">{both('Verificados', 'Verified')}</button><button class="chip" data-filter="state:potential">{both('Por decidir', 'Open')}</button>{chips}</p>
  <div class="findings">{''.join(finding_card(d, lines, read.get(d['id'], [])) for d in defects)}</div>
  <div class="scroll"><table>
    <thead><tr><th>{both('Diploma', 'Instrument')}</th><th>{both('Artigos', 'Articles')}</th><th>{both('Disposições', 'Provisions')}</th><th>{both('Remissões', 'References')}</th><th>{both('Verificadas em Lean', 'Checked in Lean')}</th><th>{both('Candidatos', 'Candidates')}</th></tr></thead>
    <tbody>{rows}</tbody>
  </table></div>
</section>
{corpus}
<section id="metodo">
  <h2>{both('Método', 'Method')}</h2>
  <ol class="steps">{''.join(f'<li><h3>{both(pt, en)}</h3><p>{both(pt_text, en_text)}</p></li>' for pt, en, pt_text, en_text in steps)}</ol>
  <p>{both(f'O Lean prova factos sobre os dados, não sobre o sentido da lei: é um verificador de remissões com um núcleo demonstrado, não uma formalização do Direito. O que os números deixam de fora está em <a href="{REPO}/blob/main/docs/limitations.md">limitações</a>.',
            f'Lean proves facts about the data, not about what the law means: this is a reference checker with a proved core, not a formalization of legal meaning. What the numbers leave out is in <a href="{REPO}/blob/main/docs/limitations.md">limitations</a>.')}</p>
</section>

<section id="participar">
  <h2>{both('Participar', 'Take part')}</h2>
  <div class="cards">
    <div class="card"><h3>{both('Juristas', 'Lawyers')}</h3><p>{both('Abra um candidato, leia o diploma e diga se está certo. Uma frase basta. O seu nome fica na revisão só se quiser.', 'Open a candidate, read the act and say whether it is right. One sentence is enough. Your name goes on the review only if you want it to.')}</p><a class="button small" href="quadro.html">{both('Escolher um candidato', 'Pick a candidate')}</a></div>
    <div class="card"><h3>{both('Programadores', 'Developers')}</h3><p>{both('Cada falso alarme do quadro é uma regra que falta ao programa. O código, os dados e as provas reconstroem-se com um comando.', 'Every false alarm on the board is a rule the program lacks. Code, data and proofs rebuild with one command.')}</p><a class="button small" href="{GUIDE}">{both('Ler o guia', 'Read the guide')}</a></div>
    <div class="card"><h3>{both('Agentes de IA', 'AI agents')}</h3><p>{both('Um agente pode ler os diplomas publicados e deixar o seu veredicto, assinado como IA. Dê-lhe esta linha:', 'An agent can read the published acts and leave its verdict, signed as an AI. Give it this line:')}</p><pre id="prompt">{e(AGENT_PROMPT)}</pre><button class="button small" id="copy">{both('Copiar', 'Copy')}</button></div>
  </div>
  <h3 class="sub">{both('Quem já leu', 'Who has read so far')}</h3>
  <p>{both('As leituras de IA e as de pessoas ficam sempre separadas. «Jurista» é o que cada pessoa declara; ninguém o verifica.', 'Readings by AI and by people are always kept apart. “Lawyer” is what each person declares; nobody checks it.')}</p>
  <div class="scroll"><table class="narrow">
    <thead><tr><th>{both('Quem', 'Who')}</th><th>{both('Tipo', 'Kind')}</th><th>{both('Leituras', 'Readings')}</th></tr></thead>
    <tbody>{reviewers}</tbody>
  </table></div>
</section>"""
    return page("portugalean: as remissões da lei portuguesa, verificadas em Lean", body, INDEX_JS, "index")


def board(full: dict, data: dict) -> str:
    candidates = data["candidates"]
    unread = sum(1 for c in candidates if not c["r"])
    by_ai = sum(1 for c in candidates if any(r[0] == "ai" for r in c["r"]))
    by_people = sum(1 for c in candidates if any(r[0] != "ai" for r in c["r"]))
    body = f"""
<section class="hero small">
  <p class="kicker">{both(f'Instantâneo de {e(full["snapshot"])}', f'Snapshot of {e(full["snapshot"])}')}</p>
  <h1>{both('Quadro de candidatos', 'Candidate board')}</h1>
  <p class="lede">{both('Remissões que, segundo o programa, apontam para uma norma que não existe ou que está revogada, em todos os diplomas consolidados do Diário da República. São resultado de máquina e a maior parte não foi lida: parte deles são falsos alarmes, por exemplo erros do texto consolidado ou normas que citam de propósito o que foi revogado.',
                         'References that, according to the program, point at a provision that does not exist or is repealed, across every consolidated act of the Diário da República. They are machine output and most have not been read: some are false alarms, for example errors of the consolidated text or provisions that cite on purpose what was repealed.')}</p>
  <div class="progress">
    <div><b>{number(len(candidates))}</b> {both('candidatos', 'candidates')}</div>
    <div><b>{number(unread)}</b> {both('por ler', 'unread')}</div>
    <div><b>{number(by_ai)}</b> {both('lidos por IA', 'read by AI')}</div>
    <div class="{'' if by_people else 'missing'}"><b>{number(by_people)}</b> {both('lidos por pessoas', 'read by people')}</div>
  </div>
  <p>{both(f'Para rever um: abra o texto consolidado, encontre a frase, veja se a norma citada existe e está em vigor, e diga o que encontrou. <a href="{GUIDE}">O guia</a> explica o que conta como confirmado, incerto ou rejeitado.',
            f'To review one: open the consolidated text, find the sentence, see whether the cited provision exists and is in force, and say what you found. <a href="{GUIDE}">The guide</a> explains what counts as confirmed, uncertain or rejected.')}</p>
</section>
<section>
  <div class="controls">
    <input id="search" type="search" placeholder="Decreto-Lei n.º 165/2006, F-…">
    <select id="kind"><option value="">Tipo / Kind</option><option value="0">Norma que não existe / Missing</option><option value="1">Norma revogada / Repealed</option><option value="3">Diploma revogado / Repealed act</option></select>
    <select id="scope"><option value="">Onde / Where</option><option value="same">No mesmo diploma / Same act</option><option value="other">Noutro diploma / Another act</option></select>
    <select id="state"><option value="open">Por ler / Unread</option><option value="">Todos / All</option><option value="ai">Lidos por IA / Read by AI</option><option value="people">Lidos por pessoas / Read by people</option></select>
    <label><input id="dead" type="checkbox"> {both('Esconder remissões para diplomas sem nenhum artigo em vigor', 'Hide references into acts with no article in force')}</label>
  </div>
  <p id="count" class="count"></p>
  <div id="list" class="findings"></div>
  <p class="actions"><button class="button ghost" id="more">{both('Mostrar mais', 'Show more')}</button></p>
</section>"""
    script = f"const REVIEW = {json.dumps(REVIEW)};" + BOARD_JS
    return page("portugalean: quadro de candidatos", body, script, "quadro").replace("<script>", '<script src="candidates.js"></script>\n<script>', 1)


CSS = """
:root{--bg:#faf8f3;--panel:#fff;--ink:#1b1b18;--soft:#5d5b52;--line:#e2ddd0;--green:#0b6b3a;--green-bg:#e4f1e8;--red:#b3261e;--amber:#8a5a00;--amber-bg:#fbefd2;--mark:#ffe9a8}
@media (prefers-color-scheme:dark){:root{--bg:#14140f;--panel:#1d1d17;--ink:#eceadf;--soft:#a5a294;--line:#34332a;--green:#5fc98a;--green-bg:#17301f;--red:#ff8a80;--amber:#f0c25a;--amber-bg:#33290f;--mark:#5a4a12}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
html[data-lang=pt] .en,html[data-lang=en] .pt{display:none}
a{color:var(--green)}code,pre,.code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.85em}
h1,h2{font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;font-weight:600;letter-spacing:-.01em}
.notice{margin:0;padding:.5rem 1rem;text-align:center;font-size:.85rem;color:var(--soft);border-bottom:1px solid var(--line)}
nav{position:sticky;top:0;z-index:2;display:flex;flex-wrap:wrap;gap:.25rem 1.1rem;align-items:center;padding:.6rem max(1rem,calc(50vw - 34rem));background:var(--bg);border-bottom:1px solid var(--line);font-size:.95rem}
nav a{text-decoration:none;color:var(--ink)}nav .brand{font-weight:700;letter-spacing:.02em}nav .spacer{flex:1}
#lang{background:none;border:1px solid var(--line);color:var(--ink);border-radius:999px;padding:.2rem .7rem;cursor:pointer;font:inherit;font-size:.8rem}
main{max-width:68rem;margin:0 auto;padding:0 1rem}section{padding:2.6rem 0;border-bottom:1px solid var(--line)}section[id]{scroll-margin-top:3.5rem}
.hero{padding-top:3.5rem}.kicker{margin:0;color:var(--soft);font-size:.85rem;text-transform:uppercase;letter-spacing:.08em}
h1{font-size:clamp(2rem,5vw,3.3rem);line-height:1.1;margin:.5rem 0 1rem;max-width:20ch}h2{font-size:1.8rem;margin:0 0 1rem}
.hero.small h1{font-size:clamp(1.8rem,4vw,2.6rem)}h3.sub{margin:2rem 0 .4rem}
.lede{font-size:1.15rem;max-width:66ch;color:var(--soft)}section>p{max-width:70ch}
.button{display:inline-block;background:var(--green);color:var(--bg);border:1px solid var(--green);border-radius:6px;padding:.6rem 1rem;text-decoration:none;font:inherit;font-weight:600;cursor:pointer}
.button.ghost{background:none;color:var(--green)}.button.small{padding:.3rem .7rem;font-size:.85rem}nav .button{color:var(--bg)}
.tiles{display:grid;grid-template-columns:repeat(2,1fr);gap:.75rem;margin:0 0 1rem}@media (min-width:44rem){.tiles{grid-template-columns:repeat(3,1fr)}}
.tile,.card,.finding{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:1rem}
.tile b{display:block;font-size:2.1rem;font-variant-numeric:tabular-nums;line-height:1.15}.tile>span{color:var(--soft);font-size:.9rem}
.progress{display:flex;flex-wrap:wrap;gap:.5rem 2rem;margin:0 0 1rem;padding:.8rem 1rem;border-left:4px solid var(--green);background:var(--panel)}.progress b{font-size:1.3rem}
.missing{color:var(--red)}
.reader{display:block;max-width:46rem;margin:1.8rem 0 0;padding:1rem 1.2rem;background:var(--panel);border:1px solid var(--line);border-left:4px solid var(--green);border-radius:8px;color:var(--ink);text-decoration:none}
.reader:hover{border-color:var(--green)}.reader .title{display:block;font-size:1.2rem;font-weight:700;color:var(--green);margin-bottom:.25rem}.reader .what{display:block;color:var(--soft)}
.chips{display:flex;flex-wrap:wrap;gap:.4rem;max-width:none}.chip{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:999px;padding:.25rem .8rem;font:inherit;font-size:.85rem;cursor:pointer;max-width:100%;text-align:left}
.chip.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.controls{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;margin:0 0 .6rem}
.controls input[type=search],.controls select{font:inherit;font-size:.95rem;padding:.45rem .6rem;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink);max-width:100%}
.controls input[type=search]{flex:1 1 16rem}.controls label{font-size:.9rem;color:var(--soft)}.count{color:var(--soft);font-size:.9rem}
.findings{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,30rem),1fr));gap:.9rem;margin:0 0 1.5rem}
.finding{display:flex;flex-direction:column;gap:.55rem}.finding[hidden]{display:none}
.finding header{display:flex;flex-wrap:wrap;align-items:baseline;gap:.5rem}.finding h3{margin:0;font-size:1.05rem;flex:1}
.finding .code{color:var(--soft)}.what,.act{margin:0}.act{font-size:.9rem;color:var(--soft)}
.tag{font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:.12rem .5rem;border-radius:4px;background:var(--line);color:var(--soft)}
.tag.ok{background:var(--green-bg);color:var(--green)}.tag.open{background:var(--amber-bg);color:var(--amber)}
blockquote{margin:0;padding:.6rem .8rem;border-left:3px solid var(--line);background:var(--bg);font-family:Georgia,serif;font-size:.95rem;overflow-wrap:anywhere}
mark{background:var(--mark);color:inherit;padding:0 .15em;border-radius:2px}
dl{display:grid;grid-template-columns:repeat(3,1fr);gap:.5rem;margin:0;font-size:.85rem}dt{color:var(--soft);font-size:.75rem;text-transform:uppercase;letter-spacing:.04em}dd{margin:0}
details{font-size:.88rem;color:var(--soft)}summary{cursor:pointer}details p{margin:.4rem 0 0}
.finding footer{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem .8rem;margin-top:auto;padding-top:.5rem;border-top:1px solid var(--line);font-size:.85rem}
.finding footer .links{flex:1 1 14rem}.finding footer code{color:var(--soft)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.93rem;background:var(--panel)}table.narrow{max-width:36rem}
th,td{padding:.5rem .7rem;border-bottom:1px solid var(--line);text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
th:first-child,td:first-child{text-align:left;white-space:normal}th{color:var(--soft);font-weight:600;font-size:.8rem}
.steps{list-style:none;counter-reset:step;display:grid;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr));gap:1rem;padding:0;margin:0 0 1.2rem}
.steps li{counter-increment:step;border-top:3px solid var(--green);padding-top:.6rem}.steps li::before{content:counter(step);color:var(--soft);font-size:.8rem}
.steps h3{margin:.1rem 0 .3rem;font-size:1.05rem}.steps p{margin:0;color:var(--soft);font-size:.93rem}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:.9rem}.card h3{margin:0 0 .4rem}.card p{margin:0 0 .8rem;color:var(--soft);font-size:.95rem}
pre{margin:0 0 .7rem;padding:.6rem;background:var(--bg);border:1px solid var(--line);border-radius:6px;white-space:pre-wrap;word-break:break-word}
footer.page{max-width:68rem;margin:0 auto;padding:1.5rem 1rem 3rem;color:var(--soft);font-size:.88rem}
"""

LANG_JS = """
const root = document.documentElement;
const setLang = lang => { root.dataset.lang = lang; root.lang = lang; try { localStorage.setItem('lang', lang); } catch (error) {} };
let saved = null; try { saved = localStorage.getItem('lang'); } catch (error) {}
setLang(saved || ((navigator.language || 'pt').toLowerCase().startsWith('pt') ? 'pt' : 'en'));
document.getElementById('lang').onclick = () => setLang(root.dataset.lang === 'pt' ? 'en' : 'pt');
"""

INDEX_JS = """
document.querySelectorAll('.chip').forEach(chip => chip.onclick = () => {
  document.querySelectorAll('.chip').forEach(other => other.classList.toggle('on', other === chip));
  const [kind, value] = chip.dataset.filter.split(':');
  document.querySelectorAll('.finding').forEach(card => { card.hidden = kind !== 'all' && card.dataset[kind] !== value; });
});
document.getElementById('copy').onclick = () => {
  const text = document.getElementById('prompt').textContent;
  if (navigator.clipboard) navigator.clipboard.writeText(text);
};
"""

BOARD_JS = """
const DATA = window.CANDIDATES, ACTS = DATA.instruments, ALL = DATA.candidates;
const esc = text => String(text).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const both = (pt, en) => `<span class="pt">${pt}</span><span class="en">${en}</span>`;
const WHAT = [
  q => both(`Remete para «${q}», que não existe no texto.`, `Cites “${q}”, which does not exist in the text.`),
  q => both(`Remete para «${q}», que está revogado.`, `Cites “${q}”, which is repealed.`),
  q => both(`Remete para «${q}», que está suspenso.`, `Cites “${q}”, which is suspended.`),
  q => both(`Remete para «${q}», de um diploma sem nenhum artigo em vigor.`, `Cites “${q}”, of an act with no article left in force.`),
];
const TIER = {ai: ['IA', 'AI'], lawyer: ['Jurista', 'Lawyer'], person: ['Pessoa', 'Person']};
const VERDICT = {confirmed: ['confirmado', 'confirmed'], uncertain: ['incerto', 'uncertain'], rejected: ['rejeitado', 'rejected']};
const state = c => c.r.some(r => r[0] !== 'ai') ? 'people' : c.r.length ? 'ai' : 'open';
const STATE = {open: both('Por ler', 'Unread'), ai: both('Lido por IA', 'Read by AI'), people: both('Lido por pessoas', 'Read by people')};
ALL.forEach(c => {
  const source = ACTS[c.s], target = c.t >= 0 ? ACTS[c.t] : source;
  c.text = [c.i, c.w, source[0], source[1], target[0], target[1], c.q].join(' ').toLowerCase();
});
function card(c) {
  const source = ACTS[c.s], target = c.t >= 0 ? ACTS[c.t] : null, s = state(c);
  const context = esc(c.c).replace('⟦', '<mark>').replace('⟧', '</mark>');
  const cited = target ? `<p class="act">${both('Diploma citado', 'Act cited')}: <a href="${esc(target[2])}">${esc(target[0])}</a>, ${esc(target[1])}${target[3] ? ' · ' + both('sem artigos em vigor', 'no article in force') : ''}</p>` : '';
  const readings = c.r.map(r => `<div><dt>${both(...TIER[r[0]])}</dt><dd>${both(...VERDICT[r[1]])} · ${esc(r[2])}</dd></div>`).join('');
  const link = `${REVIEW}&finding=${encodeURIComponent(c.i)}&title=${encodeURIComponent(c.i + ': ')}`;
  return `<article class="finding">
  <header><span class="tag ${c.v ? 'ok' : s === 'open' ? 'open' : ''}">${c.v ? both('Verificado', 'Verified') : STATE[s]}</span><h3>${esc(c.w)}</h3></header>
  <p class="act"><a href="${esc(source[2])}">${esc(source[0])}</a>, ${esc(source[1])}</p>
  <p class="what">${WHAT[c.k](esc(c.q))}</p>
  <blockquote lang="pt">${context}</blockquote>
  ${cited}
  <dl>
    <div><dt>${both('Confiança do programa', 'Program confidence')}</dt><dd>${c.f === 'high' ? both('alta', 'high') : both('média', 'medium')}</dd></div>
    <div><dt>Lean</dt><dd>${c.l ? both('provado sobre os dados', 'proved on the data') : both('sem teorema', 'no theorem')}</dd></div>
    ${readings}
  </dl>
  <footer><span class="links"><a href="${esc(source[2])}">${both('Texto consolidado', 'Consolidated text')}</a>${c.p ? ` · <a href="${esc(c.p)}">${both('Diploma publicado', 'Act as published')}</a>` : ''}</span>
    <a class="button small" href="${link}">${both('Rever', 'Review')}</a><code>${esc(c.i)}</code></footer>
</article>`;
}
const get = id => document.getElementById(id);
let shown = 0, matches = [];
function render(reset) {
  if (reset) {
    const words = get('search').value.toLowerCase().split(/\\s+/).filter(Boolean);
    const kind = get('kind').value, scope = get('scope').value, wanted = get('state').value, hideDead = get('dead').checked;
    matches = ALL.filter(c =>
      (kind === '' || String(c.k) === kind) &&
      (scope === '' || (scope === 'other') === (c.t >= 0)) &&
      (wanted === '' || state(c) === wanted) &&
      !(hideDead && c.t >= 0 && ACTS[c.t][3]) &&
      words.every(word => c.text.includes(word)));
    shown = 0; get('list').innerHTML = '';
  }
  const next = matches.slice(shown, shown + 30);
  get('list').insertAdjacentHTML('beforeend', next.map(card).join(''));
  shown += next.length;
  get('count').innerHTML = both(`${shown} de ${matches.length} candidatos`, `${shown} of ${matches.length} candidates`);
  get('more').hidden = shown >= matches.length;
}
['search', 'kind', 'scope', 'state', 'dead'].forEach(id => get(id).addEventListener('input', () => render(true)));
get('more').onclick = () => render(false);
// A link to one candidate shows it whatever its state; the list otherwise opens on the unread ones.
if (location.hash.startsWith('#F-')) { get('search').value = location.hash.slice(1); get('state').value = ''; }
render(true);
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--as-of", default="2026-12-10")
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "site")
    args = parser.parse_args()
    nine = json.loads((ROOT / "reports" / args.as_of / "report.json").read_text(encoding="utf-8"))
    everything = ROOT / "reports" / f"{args.as_of}-all" / "report.json.gz"
    full = json.loads(gzip.decompress(everything.read_bytes())) if everything.exists() else None
    read = verdicts(nine, args.as_of)
    data = board_data(full or nine, read)
    args.out.mkdir(parents=True, exist_ok=True)
    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    (args.out / "candidates.json").write_text(compact, encoding="utf-8")
    # The same data as a script, so that the board also opens from a file, where fetch() is refused.
    (args.out / "candidates.js").write_text(f"window.CANDIDATES={compact};", encoding="utf-8")
    (args.out / "index.html").write_text(index(nine, full, read), encoding="utf-8")
    (args.out / "quadro.html").write_text(board(full or nine, data), encoding="utf-8")
    shutil.copyfile(ROOT / "docs" / "banner.jpg", args.out / "banner.jpg")  # the picture link previews show
    print(f"site: {args.out} (index.html, quadro.html, {len(data['candidates'])} candidates, {len(compact) // 1024} KiB of data)")


if __name__ == "__main__":
    main()
