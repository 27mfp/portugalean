"""The site around the articles: what Lean checked for each article (a one-line badge), the
page on method and limits, the page on the JSON files and the MCP tools.

Every number on these pages is computed here from the database, the committed Lean manifest
and the committed report; the copy around them is the only thing typed by hand. The Lean
claims are shown only when the manifest was generated from the same data the pages show
(the content hash of each code, written into its Lean file) and the committed report says
the build and audit of that manifest passed. Otherwise the badge says the check does not
apply to these data, rather than borrow a proof made for other data.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import build as core
import features as F

# Where the Lean manifest, its files and the report that records their check are read from.
# Tests point it at a workspace.
LEAN_ROOT: Path | None = None

# What each reference status means, for a lawyer. Shown with its count; the statuses come
# from ptlaw/analysis/model.py.
STATUS_HELP = {
    "resolved": ("em vigor", "A disposição citada existe e está em vigor. Ligação azul."),
    "resolved_revoked": ("revogada", "A disposição citada existe e está revogada. Ligação a vermelho."),
    "resolved_suspended": ("suspensa", "A disposição citada existe e está suspensa. Ligação a vermelho."),
    "target_missing": ("não existe", "O código citado está aqui, mas a disposição citada não existe nele. Sublinhado a vermelho, sem ligação."),
    "ambiguous": ("ambígua", "O texto admite mais de uma leitura. O programa não escolhe, e não liga."),
    "historical": ("histórica", "Fala de um texto do passado: uma norma revogatória, uma redação anterior, o orçamento de um ano. Não é verificada contra o texto de hoje."),
    "not_ingested": ("outro diploma", "Um diploma numerado fora dos códigos deste site (por exemplo, uma lei avulsa)."),
    "external_named": ("outro diploma, pelo nome", "Um diploma citado pelo nome, fora dos códigos deste site."),
    "eu": ("direito da UE", "Um ato da União Europeia."),
    "unsupported": ("não analisada", "Uma forma reconhecida e deliberadamente não resolvida: texto citado entre aspas (a nova redação de outro diploma), conjuntos abertos como «números anteriores»."),
    "unverifiable_structure": ("estrutura incerta", "O artigo citado não pôde ser dividido com segurança em números e alíneas."),
    "parser_error": ("erro do programa", "O programa falhou ao ler o artigo."),
}

# The MCP tools, in Portuguese; the names and parameters come from portal/mcp_server.py.
TOOL_HELP = {
    "search_law": "Procura artigos pelo número («1937 CC», «art. 463 do Código do Trabalho») ou por palavras da epígrafe («arrendamento»).",
    "get_article": "O texto de um artigo em vigor na data dos dados, com o estado, as divisões, o que cita e o que o cita.",
    "check_citation": "Diz se uma citação existe e está em vigor: código, artigo e, se quiser, número e alínea.",
}


# ---- what Lean checked, matched to these data ------------------------------------------

_lean: dict[int, dict] = {}


# In a generated Lean file: `def refs : List Ref := [⟨0x<uid>, key⟩, …]` and
# `def expected : List (Nat × Option Status) := [(0x<uid>, …), …]`.
LEAN_REF = re.compile(r"⟨0x([0-9a-f]+),")
LEAN_EXPECTED = re.compile(r"\(0x([0-9a-f]+),")
# A relative citation without a target key has its own theorem at the source.
LEAN_SOURCE = re.compile(r"^theorem (\w+_([0-9a-f]+)) : tree\.\w+ ⟨([0-9, ]+)⟩ :=", re.M)


def _section(text: str, name: str) -> str:
    """The body of `def <name> … :=` up to the next blank line."""
    m = re.search(rf"^def {name}\b[^\n]*:=(.*?)(?:\n\s*\n|\Z)", text, re.S | re.M)
    return m.group(1) if m else ""


def lean(c) -> dict:
    """What the Lean files say about these data. A code counts only when its Lean file was
    generated from the data on these pages (the content hash in the file's header); the
    references counted are those the file actually lists. `ok` is set when the committed
    report says the manifest built and passed the audit."""
    if id(c) in _lean:
        return _lean[id(c)]
    root = LEAN_ROOT or core.ROOT
    path = root / "verification" / "manifest.json"
    info = {"ok": False, "codes": {}, "not_encoded": set(), "findings": {}, "toolchain": "", "audited": 0, "report": {},
            "uids": set(), "exceptions": set()}
    if path.exists():
        raw = path.read_bytes()
        manifest = json.loads(raw)
        report_path = root / "reports" / c.as_of / "report.json"
        report = json.loads(report_path.read_text(encoding="utf-8")).get("lean", {}) if report_path.exists() else {}
        info["report"] = report
        info["toolchain"] = manifest.get("toolchain", "")
        info["not_encoded"] = {r["uid"] for r in manifest.get("not_encoded", [])}
        info["findings"] = manifest.get("findings", {})
        info["audited"] = report.get("theorems_audited", 0)
        info["ok"] = bool(report.get("build_and_audit_passed")) and report.get("manifest_sha256") == hashlib.sha256(raw).hexdigest()
        for slug, entry in manifest.get("instruments", {}).items():
            inst = c.by_slug.get(slug)
            lean_file = root / entry.get("file", "")
            if not inst or inst["id"] != entry.get("id") or not lean_file.is_file():
                continue
            text = lean_file.read_text(encoding="utf-8")
            # The generator writes the data's content hash into the file's header.
            m = re.search(r"content hash ([0-9a-f]{16})", text[:2000])
            if not (m and (inst.get("content_hash") or "").startswith(m.group(1))):
                continue
            refs = set(LEAN_REF.findall(_section(text, "refs")))
            exceptions = set(LEAN_EXPECTED.findall(_section(text, "expected")))
            # CIRC art. 51.º n.º 1 b): the manifest counts this proof in both
            # totals, but neither list contains a fictitious n.º 0.
            for name, uid, key in LEAN_SOURCE.findall(text):
                finding = info["findings"].get(uid, {})
                if (finding.get("file") == entry["file"] and name in entry["theorems"]
                        and finding.get("theorem") == f"{entry['namespace']}.{name}"
                        and key == ", ".join(map(str, finding.get("source_key", [])))):
                    refs.add(uid)
                    exceptions.add(uid)
            if len(refs) != entry.get("references") or len(exceptions) != entry.get("exceptions"):
                continue  # the file does not hold what the manifest says: claim nothing
            info["codes"][slug] = entry
            info["uids"] |= refs
            info["exceptions"] |= exceptions
    _lean[id(c)] = info
    return info


def expected_refs(c, article: dict) -> list[dict]:
    """References in the matching codes checked by target key or at the source."""
    info = lean(c)
    ids = {c.by_slug[s]["id"] for s in info["codes"]}
    return [
        r for r in c.outgoing.get(article["id"], [])
        if r["status"] in core.LINKED and r["target_instrument"] in ids and r["uid"] not in info["not_encoded"]
    ]


def checked_refs(c, article: dict) -> list[dict]:
    """Those of them the Lean files actually list."""
    uids = lean(c)["uids"]
    return [r for r in expected_refs(c, article) if r["uid"] in uids]


@F.article("head", order=90)
def badge(c, article: dict, base: str) -> str:
    """One line under the properties: what Lean checked in this article's data. It says what
    was checked (each cited provision exists in the data, with the status the page shows), not
    that the citation was read right: the kernel checks the data's consistency, not a reading."""
    info = lean(c)
    inst = c.instruments[article["instrument_id"]]
    how = f'<a class="how" href="{base}metodo.html#lean">'
    off = f'<p class="lean off">{how}Sem verificação Lean · porquê?</a> <span>Os ficheiros Lean publicados não correspondem a estes dados.</span></p>'
    if not (info["ok"] and inst["slug"] in info["codes"]):
        return off
    if "#frag-" in article["id"]:
        return f'<p class="lean off">{how}Fora da verificação Lean · porquê?</a> <span>O DRE não dá a este artigo um número que se possa ler.</span></p>'
    expected = expected_refs(c, article)
    refs = checked_refs(c, article)
    if len(refs) != len(expected):
        return off
    theorems = ["refs_resolve", "exceptions_eq"] if refs else ["keys_unique", "parents_exist"]
    if refs and all("source_key" in info["findings"].get(r["uid"], {}) for r in refs):
        theorems = ["sources_exist"]
    own = [info["findings"][r["uid"]]["theorem"].rsplit(".", 1)[-1] for r in refs if r["uid"] in info["findings"]]
    code = core.code_name(inst)
    if not refs:
        units = len(c.units.get(article["id"], []))
        what = "este artigo" + (f" e as suas {core.count(units)} divisões" if units > 1 else " e a sua divisão" if units == 1 else "")
        line = f"Nos dados, {what} {'existem' if units else 'existe'} {'na' if code.startswith('Constitui') else 'no'} {core.e(code)}, com endereço único."
    else:
        n = len(refs)
        missing = sum(1 for r in refs if r["status"] == "target_missing")
        there = n - missing
        if n == 1:
            line = ("Nos dados, a disposição para que a remissão deste artigo aponta existe, com o estado que a página indica." if not missing
                    else "Nos dados, a disposição para que a remissão deste artigo aponta não existe.")
        elif not missing:
            line = f"Nos dados, as {core.count(n)} remissões deste artigo para os códigos apontam para disposições que existem, com o estado que a página indica."
        else:
            line = (f"Nos dados, {core.count(there)} das {core.count(n)} remissões deste artigo para os códigos {'aponta' if there == 1 else 'apontam'} para "
                    f"{'uma disposição que existe' if there == 1 else 'disposições que existem'}, com o estado que a página indica; "
                    f"{core.count(missing)} para {'uma que não existe' if missing == 1 else 'disposições que não existem'}.")
        line += " Não confere se a remissão foi bem lida." if n == 1 else " Não confere se cada remissão foi bem lida."
    # Only flag references for which neither type of proof was generated.
    skipped = sum(1 for r in c.outgoing.get(article["id"], []) if r["uid"] in info["not_encoded"])
    if skipped:
        line += f" {'Uma remissão' if skipped == 1 else f'{core.count(skipped)} remissões'} sem prova no Lean."
    title = "Teoremas: " + ", ".join(theorems + own)
    return f'<p class="lean">{how}Dados conferidos pelo Lean · o que isto quer dizer</a> <span title="{core.e(title)}">{line}</span></p>'


@F.home(order=90)
def home_links(c) -> str:
    """The method and API pages, linked from the home page only while this module exists."""
    return '<p class="meta home-foot"><a href="metodo.html">Método e limites</a> · <a href="api.html">API e MCP</a></p>'


# ---- pages ------------------------------------------------------------------------------

@F.page(order=90)
def write(c, out: Path) -> None:
    (out / "metodo.html").write_text(method_page(c), encoding="utf-8")
    (out / "api.html").write_text(api_page(c, out), encoding="utf-8")


def report(c) -> dict:
    path = core.ROOT / "reports" / c.as_of / "report.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def method_page(c) -> str:
    e, n = core.e, core.count
    info = lean(c)
    rep = report(c)
    anomalies = (rep.get("counts") or {}).get("data_anomalies", {})
    statuses = Counter(r["status"] for r in c.refs)
    articles = sum(len(v) for v in c.articles.values())
    units = len(c.provisions) - articles
    defects = c.all_defects()
    lawyers = sum(1 for d in defects if core.lawyer_readings(d))
    verdicts = Counter(core.ai_verdict(d) for d in defects if core.ai_verdict(d))
    outside = statuses["not_ingested"] + statuses["external_named"] + statuses["eu"]
    codes = ", ".join(e(core.code_name(c.by_slug[s])) for s in c.slugs)

    rows = "".join(
        f'<tr><th scope="row">{e(STATUS_HELP.get(s, (s, ""))[0])}</th><td class="num">{n(k)}</td><td>{e(STATUS_HELP.get(s, ("", ""))[1])}</td></tr>'
        for s, k in sorted(statuses.items(), key=lambda x: -x[1])
    )

    # Lean: what the committed manifest holds for these data.
    matched = info["codes"]
    if info["ok"] and matched:
        provisions = sum(m["provisions"] for m in matched.values())
        checked = sum(m["references"] for m in matched.values())
        exceptions = sum(m["exceptions"] for m in matched.values())
        theorems = sum(len(m["theorems"]) for m in matched.values())
        version = re.sub(r"^.*:v?", "", info["toolchain"])
        lean_state = (
            f"<p>Para estes dados, os ficheiros Lean descrevem {n(provisions)} disposições de {len(matched)} códigos e "
            f"{n(checked)} remissões entre elas, das quais {n(exceptions)} não chegam a uma norma em vigor. "
            f"São {n(theorems)} teoremas sobre os dados"
            + (f"; com os teoremas gerais do modelo, {n(info['audited'])} foram auditados" if info["audited"] else "")
            + f". A construção com Lean {e(version)} e a auditoria passaram para estes ficheiros.</p>"
        )
    else:
        lean_state = "<p><b>Atenção:</b> a verificação Lean publicada no repositório não corresponde aos dados destas páginas. Nenhuma página afirma, por isso, que algo foi verificado.</p>"

    counts_html = counts_section(c, info, defects, statuses)

    review_line = (
        f"Um programa encontrou {n(len(defects))} remissões para normas que não existem ou estão revogadas. "
        f"Um agente de IA leu cada uma nos atos publicados no Diário da República: "
        f"{n(verdicts['confirmed'])} confirmadas, {n(verdicts['uncertain'])} incertas"
        + (f", {n(verdicts['rejected'])} rejeitadas" if verdicts["rejected"] else "")
        + f". Juristas: {n(lawyers)} de {n(len(defects))} lidas."
    )
    left = len(info["not_encoded"])
    unnamed = f" ({n(left)} sem prova)" if left else ""
    sample = (rep.get("review") or {}).get("resolved_sample") or {}
    sample_line = (
        f"<li><b>Uma remissão resolvida não é por isso certa.</b> Uma citação do artigo 12.º onde se queria o 13.º passa. "
        f"Numa amostra de {n(sample['checked'])} remissões resolvidas, lida por um agente de IA, {n(sample['correct'])} apontavam para a disposição que a frase quer dizer.</li>"
        if sample.get("checked") else
        "<li><b>Uma remissão resolvida não é por isso certa.</b> Uma citação do artigo 12.º onde se queria o 13.º passa.</li>"
    )
    conflicts = anomalies.get("status_text_conflict", 0) + anomalies.get("status_note_conflict", 0)
    future = anomalies.get("not_yet_in_force", 0)

    body = f"""<div class="read method">
  <h1>Método e limites</h1>
  <p class="epi">O que estes dados são, o que o programa faz com eles, o que o Lean prova e o que fica por provar.</p>
  <nav class="toc-mini" aria-label="Nesta página"><a href="#dados">Os dados</a> · <a href="#programa">O programa</a> · <a href="#estados">Estados</a> · <a href="#lean">O que o Lean prova</a> · <a href="#contagens">Contagens</a> · <a href="#limites">Limites</a> · <a href="#contribuir">Contribuir</a></nav>

  <section id="dados">
  <h2>Os dados</h2>
  <p>O texto consolidado de {len(c.slugs)} códigos ({codes}), como o Diário da República Eletrónico (DRE) o publica, em vigor a <b>{e(core.day(c.as_of))}</b>: {n(articles)} artigos e {n(units)} números, alíneas e outras divisões. Cada disposição tem um endereço estável, por exemplo <code>pt/dec-lei/47344/1966#b1/art-1083/n-2</code>.</p>
  <p>O texto consolidado <b>não tem valor legal</b> (Decreto-Lei n.º 83/2016, art. 2.º): é um produto editorial da INCM. Um erro de consolidação aparece aqui como um erro da lei. A versão oficial é a do Diário da República. O texto nunca é alterado neste site: as ligações e os realces envolvem-no, não o reescrevem.</p>
  <p>Dos restantes diplomas consolidados do DRE (o catálogo tem {n(len(c.catalog))}) só estão, por agora, o título, o número, o sumário e o endereço. O seu texto ainda não foi carregado; quando for, as mesmas verificações passam a cobri-los.</p>
  </section>

  <section id="programa">
  <h2>O programa</h2>
  <p>Um programa lê cada artigo e encontra as remissões com uma gramática escrita à mão para a forma como a lei portuguesa cita («alínea b) do n.º 3 do artigo 15.º do Código do Trabalho», «número anterior», «artigos 240.º a 242.º»). Depois decide para onde cada uma aponta. A regra é não adivinhar: se o texto admite outra leitura, a remissão fica ambígua e não é ligada.</p>
  <p><b>Nenhum modelo de linguagem lê o texto nem decide uma ligação.</b> A gramática, o resolvedor e a construção destas páginas são determinísticos: os mesmos dados dão sempre as mesmas páginas. Encontrou {n(len(c.refs))} remissões nos {len(c.slugs)} códigos.</p>
  <p>Depois, um agente de IA leu as remissões partidas nos atos publicados no Diário da República e deu uma opinião sobre cada uma. Essas leituras aparecem sempre marcadas como de IA, em Rever e em cada artigo, e nunca entram nos dados, nas ligações nem nas provas.</p>
  </section>

  <section id="estados">
  <h2>Estados</h2>
  <p>Um artigo, número ou alínea está <span class="chip ok">em vigor</span>, <span class="chip bad">revogado</span> ou <span class="chip bad">suspenso</span>, segundo o DRE. Cada remissão termina num destes estados:</p>
  <div class="tbl"><table><thead><tr><th scope="col">Estado</th><th scope="col" class="num">Remissões</th><th scope="col">O que quer dizer</th></tr></thead><tbody>{rows}</tbody></table></div>
  <p class="meta">Só as remissões para os códigos deste site podem ficar «não existe» ou «revogada». Uma remissão para um diploma que não está aqui nunca é dada como partida.</p>
  </section>

  <section id="lean">
  <h2>O que o Lean prova</h2>
  <p>O Lean é um verificador de demonstrações matemáticas: um programa pequeno (o núcleo) que só aceita uma afirmação se a prova estiver completa. Para cada código, o programa escreve os dados num ficheiro Lean (cada disposição com o seu estado e cada remissão para um dos códigos) e o núcleo verifica:</p>
  <ul>
    <li>que não há duas disposições com o mesmo endereço;</li>
    <li>que cada número, alínea e subalínea pertence a uma disposição que existe;</li>
    <li>que cada disposição que contém uma remissão existe;</li>
    <li>para as remissões com endereço de destino, se a lista das que não chegam a uma norma em vigor, <b>recalculada pelo Lean a partir dos dados</b>, coincide com a do programa e se as restantes chegam a disposições em vigor.</li>
    <li>para certas remissões relativas, o que a estrutura permite concluir na origem. Por exemplo, no n.º 1 não há «número anterior» dentro do artigo.</li>
    <li>para cada remissão partida, um teorema sobre a ausência ou revogação da disposição citada{unnamed}.</li>
  </ul>
  <p>Se a lista de exceções não coincidir com o que o Lean calcula para os destinos codificados, a verificação falha. A auditoria recusa atalhos (provas por completar, axiomas novos) e lista os axiomas de que cada teorema depende.</p>
  {lean_state}
  <h3>O que o Lean não prova</h3>
  <p>O Lean prova que o que este site diz é <b>coerente com os dados</b>. Não prova que os dados sejam a lei. Ficam fora da prova, e dependem de confiança:</p>
  <ul>
    <li>que os dados correspondem ao texto consolidado do DRE (depende do programa que o lê e o divide em números e alíneas);</li>
    <li>que o texto consolidado corresponde ao Diário da República (foi comparado com os atos publicados só para as remissões partidas);</li>
    <li>que cada remissão foi lida como a frase quer dizer;</li>
    <li>qualquer coisa sobre o efeito jurídico. «Remete para uma norma revogada» é uma afirmação sobre o texto: a norma revogada pode continuar a aplicar-se a factos anteriores, e muitas destas remissões são lapsos que qualquer jurista lê sem tropeçar.</li>
  </ul>
  <p>Em cada artigo, a linha «Dados conferidos pelo Lean» diz o que o Lean conferiu nos dados desse artigo: que cada disposição citada existe nos dados com o estado que a página mostra (ou que não existe). Não diz que a citação foi lida como a frase quer dizer. Os nomes dos teoremas aparecem ao passar o rato.</p>
  </section>

  {counts_html}

  <section id="limites">
  <h2>Limites</h2>
  <ul class="limits">
    <li><b>Uma fotografia de um dia.</b> O texto em vigor a {e(core.day(c.as_of))}. As redações anteriores não estão aqui; uma norma transitória que fala da «redação anterior à Lei X» não pode ser conferida.{f" Há {n(future)} redações já publicadas que ainda não estavam em vigor nesse dia; estão incluídas e assinaladas." if future else ""}</li>
    <li><b>Só {len(c.slugs)} códigos.</b> {n(outside)} remissões citam outros diplomas ou o direito da UE; não se sabe aqui se o que citam existe.</li>
    <li><b>O DRE nem sempre é coerente.</b>{f" Em {n(conflicts)} artigos, o estado que o DRE indica contradiz o próprio texto ou a última nota de alteração; em regra, o programa segue o texto ou a nota, e assinala-os." if conflicts else ""} As datas de revogação só existem para artigos: um número ou uma alínea revogados são reconhecidos pelo texto «(Revogado.)».</li>
    <li><b>Os números e alíneas são deduzidos.</b> O DRE guarda o artigo inteiro; o programa corta-o pela numeração. Onde a numeração falha, o artigo nunca é apontado como tendo uma divisão em falta.</li>
    <li><b>O que a gramática não vê não conta.</b> Uma citação escrita de forma que o programa não reconhece não aparece em lado nenhum; quantas são não está medido. {n(statuses['ambiguous'])} remissões ficaram ambíguas e {n(statuses['unsupported'])} não foram analisadas.</li>
    {sample_line}
    <li><b>Uma remissão pode ser ligada ao código errado.</b> No Código de Processo Penal, art. 187.º, n.º 2, alínea e), «artigos 262.º, 264.º, na parte em que remete para o artigo 262.º, e 267.º, […] do Código Penal»: o nome do código só vem no fim, e o programa ligava os primeiros artigos ao próprio Código de Processo Penal. O Lean não o detetou, porque esses artigos existem. Depois de assinalado, o programa foi corrigido e essas remissões ficam agora ambíguas. Quem encontrar outro caso destes pode assinalá-lo em «Melhorar esta página», no fim de cada artigo; é assim que o programa é corrigido.</li>
    <li><b>Listas julgadas item a item.</b> Em «n.os 3, 4, 6 e 10 do artigo 72.º» só o número que falta é assinalado, mesmo que o artigo tenha sido renumerado e os outros apontem agora para outro conteúdo.</li>
    <li><b>Quem leu.</b> {e(review_line)}</li>
  </ul>
  <p class="meta">A lista completa, em inglês: <a href="{core.REPO}/blob/main/docs/limitations.md">docs/limitations.md</a>. O método em pormenor: <a href="{core.REPO}/blob/main/docs/methodology.md">docs/methodology.md</a>.</p>
  </section>

  <section id="contribuir">
  <h2>Contribuir</h2>
  <p>O que mais falta é a leitura de quem conhece a lei. Em <a href="rever.html">Rever</a>, cada remissão partida tem um formulário: Sim, está partida · Incerto · Não é defeito, e uma frase com o porquê. Enviar abre o formulário do projeto no GitHub já preenchido; nada sai deste site sem que o submeta lá. Cada leitura fica publicada ao lado da remissão, com a indicação de quem a fez (jurista, outra pessoa, ou agente de IA); os tipos nunca se somam.</p>
  <p>Erros do site, remissões em falta ou mal lidas: <a href="{core.REPO}/issues">issues no GitHub</a>. Como ler um candidato com método: <a href="{core.REPO}/blob/main/CONTRIBUTING.md">CONTRIBUTING.md</a>. Os dados, para quem quiser usá-los noutro programa: <a href="api.html">API e MCP</a>.</p>
  </section>
</div>"""
    return core.frame("Método e limites", body, "", here="metodo.html", kind="method")


def counts_section(c, info: dict, defects: list, statuses: Counter) -> str:
    """Why the numbers a reader meets on different pages differ: what each one counts, computed."""
    n = core.count
    items = []
    cand = {d["id"][2:] for d in defects}
    items.append(f"<li><b>{n(len(defects))} remissões partidas</b> (Início, Rever): remissões de uma disposição dos códigos para uma disposição que não existe ou está revogada, que o programa aponta como candidatas; cada uma conta uma vez.</li>")
    linked = sum(statuses[s] for s in core.LINKED)
    if info["ok"] and info["codes"]:
        lean_refs, exc = len(info["uids"]), info["exceptions"]
        no_key = len(cand - info["uids"])
        extra = exc - cand
        by = {r["uid"]: r for r in c.refs}
        suspended = sum(1 for u in extra if u in by and (c.provisions.get(by[u]["target_id"] or "") or {}).get("status") == "suspended")
        parts = [f"as {n(len(exc & cand))} remissões partidas com prova"]
        if suspended:
            parts.append(f"{n(suspended)} para disposições suspensas, que o programa não aponta como partidas")
        if len(extra) - suspended:
            parts.append(f"{n(len(extra) - suspended)} outras que o programa não aponta como candidatas")
        items.append(f"<li><b>{n(len(exc))} no Lean</b> (O que o Lean prova): as remissões que não chegam a uma norma em vigor: {', '.join(parts)}"
                     + (f". Há {n(no_key)} {'remissão partida' if no_key == 1 else 'remissões partidas'} sem prova" if no_key else "") + ".</li>")
        if lean_refs != linked:
            gap = linked - lean_refs
            items.append(f"<li><b>{n(lean_refs)} remissões no Lean, {n(linked)} na tabela de estados</b>. A tabela inclui {n(gap)} {'remissão sem prova' if gap == 1 else 'remissões sem prova'} no Lean.</li>")
    try:
        from features import graph as G
        g = G.graph(c)
        bad = sum(1 for st, _ in g.edges.values() if st != "ok")
        items.append(f"<li><b>{n(bad)} no mapa de Ligações</b>: pares de artigos, não remissões. Várias remissões entre os mesmos dois artigos contam uma vez; as remissões dentro do mesmo artigo e as do diploma de aprovação não são linhas do mapa.</li>")
    except Exception:  # the map is another feature; without it there is no such number
        g = None
    ex = _example_key(c)
    if ex:
        inst = c.by_slug[ex[0]]
        art = next(a for a in c.articles[inst["id"]] if core.article_key(inst, a["id"]) == ex[1])
        badge_n = len(checked_refs(c, art))
        targets = {r["target_id"] for r in c.outgoing.get(art["id"], []) if r["status"] in core.LINKED and c.article_of(r["target_id"]) and c.article_of(r["target_id"]) != art["id"]}
        arts = len(g.out.get(art["id"], ())) if g else None
        label = f"{core.fix_label(art['label'])} do {core.code_name(inst)}"
        items.append(
            f"<li><b>Num artigo</b>, por exemplo o <a href=\"{core.e(ex[0])}/{core.e(ex[1])}.html\">{core.e(label)}</a>: a linha do Lean conta cada remissão ({n(badge_n)}), também as repetidas e as que apontam para o próprio artigo; "
            f"«Remete para» lista cada disposição citada uma vez, fora do próprio artigo ({n(len(targets))})"
            + (f"; o bloco Ligações conta artigos ({n(arts)})" if arts is not None else "") + ".</li>")
    return f"""<section id="contagens">
  <h2>Contagens</h2>
  <p>Os números de páginas diferentes contam coisas diferentes:</p>
  <ul class="limits">{"".join(items)}</ul>
  </section>"""


# ---- API page ---------------------------------------------------------------------------

def _example_key(c) -> tuple[str, str] | None:
    """A real article for the examples: Código Civil, art. 1083.º when present (the article
    lawyers tested with), else the first article that cites something."""
    if "cc" in c.by_slug:
        inst = c.by_slug["cc"]
        for a in c.articles[inst["id"]]:
            if core.article_key(inst, a["id"]) == "1083":
                return "cc", "1083"
    for slug in c.slugs:
        inst = c.by_slug[slug]
        for a in c.articles[inst["id"]]:
            if a["body"] == inst["principal_body"] and c.outgoing.get(a["id"]):
                return slug, core.article_key(inst, a["id"])
    return None


def _trim(value, depth: int = 0):
    """An example small enough to read: long strings cut, lists of records and long maps
    shortened; a short row of plain values is kept whole, since its order is its meaning."""
    if isinstance(value, str):
        return value if len(value) <= 100 else value[:97] + "…"
    if isinstance(value, list):
        if all(not isinstance(v, (list, dict)) for v in value) and len(value) <= 8:
            return [_trim(v, depth + 1) for v in value]
        return [_trim(v, depth + 1) for v in value[:2]] + (["…"] if len(value) > 2 else [])
    if isinstance(value, dict):
        limit = 99 if depth == 0 else 4
        keys = list(value)
        out = {k: _trim(value[k], depth + 1) for k in keys[:limit]}
        if len(keys) > limit:
            out["…"] = f"mais {len(keys) - limit}"
        return out
    return value


def _show(value, compact: bool = False) -> str:
    text = json.dumps(_trim(value), ensure_ascii=False, separators=(", ", ": ")) if compact else json.dumps(_trim(value), ensure_ascii=False, indent=1)
    return f'<pre><code>{core.e(text)}</code></pre>'


def api_page(c, out: Path) -> str:
    """Examples are read back from the files this build wrote, so they show what is served."""
    e = core.e
    data = out / "data"
    load = lambda p: json.loads((data / p).read_text(encoding="utf-8")) if (data / p).exists() else None  # noqa: E731
    example = _example_key(c)
    slug, key = example if example else (c.slugs[0], "")
    codes = load("codes.json") or {}
    search = load("search.json") or []
    units = load(f"units/{slug}.json") or {}
    record = load(f"a/{slug}/{key}.json") if key else None
    files = []

    files.append(("data/codes.json", "Os códigos: nome, nomes por que são citados, identificador.",
                  _show({k: codes[k] for k in list(codes)[:1]}) if codes else ""))
    rows = [r for r in search if r[0] == slug and r[1] == key][:1] or search[:1]
    files.append(("data/search.json", "Todos os artigos, para procurar: <code>[código, artigo, rótulo, epígrafe, estado, 1 se do código / 0 se do diploma de aprovação]</code>.",
                  _show(rows[0], compact=True) if rows else ""))
    if key and key in units:
        files.append((f"data/units/{slug}.json", "Por código: para cada artigo, <code>[estado, data da redação, epígrafe, ato da última redação, {divisão: estado}]</code> e, só quando a redação mostrada produz efeitos depois da data dos dados, um sexto campo com essa data. É o que a verificação de documentos usa.",
                      _show({key: units[key]}, compact=True)))
    if record:
        files.append((f"data/a/{slug}/{key}.json", "Por artigo: texto (sem marcação), estado, divisões, o que cita, o que o cita, endereço da página.",
                      _show(record)))
    file_html = "".join(
        f'<section class="file"><h3><a href="{e(path)}"><code>{e(path)}</code></a></h3><p>{what}</p>{ex}</section>'
        for path, what, ex in files
    )

    # The MCP tools, from the server itself.
    try:
        import mcp_server
        tools = mcp_server.TOOLS
    except Exception:  # the page still says how to run it
        tools = []
    tool_rows = []
    for t in tools:
        props = t.get("inputSchema", {}).get("properties", {})
        required = set(t.get("inputSchema", {}).get("required", []))
        params = ", ".join(f"<code>{e(p)}</code>{'' if p in required else ' (opcional)'}" for p in props)
        tool_rows.append(f'<tr><th scope="row" class="nowrap"><code>{e(t["name"])}</code></th><td>{params}</td><td>{e(TOOL_HELP.get(t["name"], t.get("description", "")))}</td></tr>')
    tool_table = f'<div class="tbl"><table><thead><tr><th scope="col">Ferramenta</th><th scope="col">Parâmetros</th><th scope="col">O que faz</th></tr></thead><tbody>{"".join(tool_rows)}</tbody></table></div>' if tool_rows else ""

    config = json.dumps({"mcpServers": {"portugalean": {"command": "python3", "args": ["/caminho/para/portugalean/portal/mcp_server.py"]}}}, indent=2)
    call = None
    if record:
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "check_citation", "arguments": {"code": slug, "article": key}}}
    call_html = ""
    if call and record:
        answer = {"exists": True, "status": record["status"], "version_date": record["version_date"], "label": record["label"]}
        call_html = f"<p>Um pedido, e o que devolve para {e(record['label'])} ({e(slug.upper())}):</p>{_show(call, compact=True)}{_show(answer, compact=True)}"

    page = f"{slug}/{key}.html#n-1" if key else ""
    body = f"""<div class="read api">
  <h1>API e MCP</h1>
  <p class="epi">Tudo o que o site mostra está em ficheiros JSON estáticos, gerados com as páginas. Sem chave, sem registo, sem limites.</p>

  <section>
  <h2>Endereços</h2>
  <p>Cada artigo tem uma página, <code>&lt;código&gt;/&lt;artigo&gt;.html</code>, e cada número ou alínea uma âncora{f": <a href=\"{e(page)}\"><code>{e(page)}</code></a>" if page else ""}. Os códigos são <code>{e(", ".join(c.slugs))}</code>. Os endereços abaixo são relativos a esta página. Dados de {e(core.day(c.as_of))}.</p>
  </section>

  <section>
  <h2>Ficheiros</h2>
  {file_html}
  <p class="meta">Estados: <code>in_force</code>, <code>revoked</code>, <code>suspended</code>; nas remissões, <code>resolved</code>, <code>resolved_revoked</code>, <code>resolved_suspended</code>, <code>target_missing</code> (ver <a href="metodo.html#estados">Método</a>). Outros ficheiros em <code>data/</code> servem páginas concretas e podem mudar sem aviso; os quatro acima são os estáveis.</p>
  </section>

  <section id="mcp">
  <h2>MCP: o seu assistente lê os códigos</h2>
  <p>O MCP é a forma como assistentes como o Claude usam ferramentas externas. Com estas, o assistente procura, lê e confere artigos nestes dados, em vez de os citar de memória.</p>
  {tool_table}
  <h3>No seu computador</h3>
  <p>Com Python 3.12 e o repositório, depois de <code>make import references</code>:</p>
  <pre><code>python3 portal/mcp_server.py</code></pre>
  <p>No Claude Desktop, em <code>claude_desktop_config.json</code>:</p>
  <pre><code>{e(config)}</code></pre>
  <p class="meta">Corre no seu computador e não fala com nenhum servidor: as perguntas não saem dele.</p>
  <h3>Sem instalar nada</h3>
  <p>O mesmo, num serviço na internet (<code>POST /mcp</code>), que se adiciona ao assistente como conector personalizado. Quando o serviço está publicado, o endereço está em <a href="perguntar.html">Perguntar</a>. O serviço só lê estes ficheiros; o custo do modelo é o do seu assistente.</p>
  {call_html}
  </section>

  <p class="meta">O código: <a href="{core.REPO}/tree/main/portal">portal/</a> no GitHub. O que os dados são e não são: <a href="metodo.html">Método e limites</a>.</p>
</div>"""
    return core.frame("API e MCP", body, "", here="api.html", kind="api")
