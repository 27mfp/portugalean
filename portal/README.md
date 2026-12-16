# Portal

A reading site for the codes in the corpus, for people who do not read Lean or SQL. It is
built from the same database the pipeline writes and adds no claim of its own: every link,
status and candidate on it comes from `build/ptlaw.sqlite` and the committed reports. Why it
exists and what could come next: [docs/portal-proposal.md](../docs/portal-proposal.md).

```
make import references        # the committed snapshot, citations resolved (a few seconds)
make portal                   # build/site/lei
python3 -m http.server -d build/site   # http://localhost:8000/lei/
```

The pages workflow does the same on every push and publishes the portal under `/lei/`.

## What is on it

| Page | What it does |
|---|---|
| `lei/<code>/<article>.html` | The article as DRE consolidates it, unchanged. Every citation the resolver settled is a link to the unit it names, with a preview; a citation of a repealed or missing provision is marked. Status, wording date, amendment history, what it cites, what cites it, and the defect candidates found in it. |
| `lei/<code>/index.html` | Table of contents from DRE's structure. |
| `lei/index.html` | Search by number (`art. 1937 CC`, `463 código do trabalho`) or by heading words. |
| `lei/verificar.html` | Checks the citations of a document (pasted text, `.docx`, `.txt`) against the text in force and the document's date. Runs in the browser; the file is not uploaded. |
| `lei/rever.html` | The candidates of the nine codes, with a Concordo / Discordo / Não sei form that opens the project's issue form prefilled (`.github/ISSUE_TEMPLATE/contest-finding.yml`). Readings arrive the way they do today. |
| `lei/perguntar.html` | Questions in plain Portuguese: through the reader's own assistant (MCP), or, when the service below has a model, in a box on the page. |
| `lei/data/` | The JSON the pages and the service read: `search.json`, `codes.json`, `units/<code>.json`, `a/<code>/<article>.json`. |

Every page says in its footer which day its text is from, and carries `noindex`: until the
snapshot is refreshed daily the text ages, and search engines should not keep copies of it.
`make portal PORTAL_ARGS=--index` lifts that.

Nothing on the pages is typed by hand except the copy. No language model is used to build
them; the only model anywhere is the optional one behind the question box.

## Asking questions

Three ways, from free to paid:

1. **Local MCP server**, `portal/mcp_server.py`: stdio, standard library, reads the database.
   For Claude Desktop, in `claude_desktop_config.json`:
   `{"mcpServers": {"portugalean": {"command": "python3", "args": ["/path/to/portal/mcp_server.py"]}}}`
2. **Hosted MCP endpoint**, `POST /mcp` on the service in `portal/worker/`. People add it to
   their assistant as a custom connector; their assistant reads the codes through it and pays
   for its own model. The service only serves static data: it costs the project nothing.
3. **Question box**, `POST /ask` on the same service, with a model the project pays for.

Tools in both servers: `search_law`, `get_article`, `check_citation`.

## The service (`portal/worker/`)

A Cloudflare Worker, one file, no dependencies. `wrangler.toml.example` lists its settings.

- **Any model.** `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` point at any OpenAI-compatible chat
  API with tool calls: DeepSeek, Mistral (EU), OpenAI, OpenRouter, a local server.
- **Citations are checked.** The model must cite as `[[cc/1937#al-d]]`; before the answer is
  returned, every such citation is looked up in the published data. The page links the ones
  that exist, marks repealed ones, and strikes out the ones that do not exist.
- **Personal data stays in the browser.** `assets/privacy.js` replaces names, NIF, NISS, NIB,
  IBAN, BI and Cartão de Cidadão numbers, e-mail, phones, addresses, postal codes, plates,
  case numbers and company names with placeholders such as `[PESSOA_1]` before the question is
  sent, and puts them back in the answer. Before sending, the page shows the masked text; the
  reader can hide more names or leave a value visible, and nothing is sent while an original
  value is still in it. The table that maps placeholders never leaves the page. Patterns with
  check digits and a list of common first names, no model: it misses unusual names on their own.
- **Costs are capped, atomically.** A Durable Object (`Ledger`) keeps the day's counters. Each
  question first reserves the most it may cost (`MAX_COST_PER_QUESTION_USD`, by default worked
  out from the prices); the model loop stops before passing it; the real cost is charged
  afterwards, answer or not. A failed answer does not count against the visitor's quota. Free
  daily quota per visitor (`FREE_DAILY`, counted on a keyed hash of address and day with the
  `IP_SALT` secret; no address is stored), higher quotas for access codes, and a hard daily
  budget (`DAILY_BUDGET_USD`). Without the ledger, the salt or valid prices, `/ask` stays
  closed. Prepaid credit at the provider is the last cap.
- **Access codes.** `node portal/worker/new-token.mjs 200 "note"` prints a code, a link that
  stores it in the reader's browser, and the command that stores its hash in the `TOKENS` KV
  namespace. A payment page that issues them is not built.

Rough cost with DeepSeek's flash model at peak prices ($0.3 in, $1.2 out per million tokens):
a question reads two or three articles, about 10–15k tokens in and 1k out, so about $0.004.
Off-peak is half. Check the provider's page before relying on these numbers.

Deploy:

```
cd portal/worker
cp wrangler.toml.example wrangler.toml        # fill in the KV namespace id
npx wrangler kv namespace create TOKENS
npx wrangler secret put LLM_API_KEY
npx wrangler secret put IP_SALT               # any long random string
npx wrangler deploy                           # creates the Ledger Durable Object
```

Then build the portal with `make portal PORTAL_ARGS="--service-url https://<worker>.workers.dev --ask"`
(without `--ask` the page offers only the MCP endpoint).

Locally, without a key: `MOCK_MODEL=1 node portal/worker/dev.mjs` serves the service on port
8787 with a scripted model and an in-memory ledger, reading the data from a portal served on
port 8765.

## Features

Each feature is a module in `portal/features/` that registers what it adds (see the
docstring of `portal/features/__init__.py`); deleting the module removes the feature.

### Site (`features/site.py`)

- **Home**: the codes as a table (articles, references, candidates without a lawyer's reading,
  linking to the review queue for that code) and the tools in four groups, Ler · Verificar ·
  Acompanhar · Contribuir. A feature picks its group with `features.tool(..., group="Ler")`.
- **Verificado · como?** on every article: one line on what Lean checked for that article's
  data, with the theorem names on hover. Shown only when the Lean file of the code carries the
  content hash of the data on the page and the committed report says that manifest passed
  its build and audit; otherwise the line says the check does not apply.
- **`metodo.html`**: the data, the program, the statuses (with their counts), what Lean proves
  and does not, the limits, how to contribute. Every number is computed.
- **`api.html`**: the four stable JSON files with examples read back from the files the build
  wrote, the MCP tools as `mcp_server.py` declares them, and how to run the local server.
- **`rever.html`** is a queue: one candidate at a time, those no lawyer has read first;
  Saltar, the next three, who has read each one, progress. Skipped and sent items are kept in
  the visitor's browser only.
- **Document check export**: copy the report as text, download CSV (semicolons, formula
  guard), print view with the dates it was checked against.

### Ligações (`features/graph.py`, `assets/graph.js`, `assets/ligacoes.js`)

`lei/ligacoes.html` is a map of every article of the codes that cites or is cited by another
(principal bodies only), with an edge per cited article in the direction of the citation. The
layout is computed at build time, without randomness: each code is a disk, articles start at
their place in the code along a Hilbert curve (so a book of the code is a patch of the disk),
then a few rounds of grid-limited forces pull cited articles closer. The page draws it on a
canvas (zoom, pan, hover card, filters, search, `#cc/1083` opens an article's neighbourhood).
Data: `data/graph/map.json` (the map) and `data/graph/<code>.json` (every edge touching the code,
for the "Ligações" block on article pages, loaded when it scrolls into view).

`assets/graph.js` is loaded on article, map and subject pages (kinds `article`, `graph`,
`materia`, `materias`) and exposes `window.PortalGraph.mount(el, data, opts)` and
auto-mounts `<div class="pgraph" data-graph="PATH" data-focus="ID" data-height="420">`, reading
`data/PATH` as `{"nodes": [{id, label, sub, href, kind: article|act|section, code, status:
in_force|revoked|missing|outside, group}], "edges": [{source, target, status: ok|revoked|missing,
n}]}`. `href` is relative to the portal, or absolute for acts on DRE. Optional node fields:
`short` (label without the code, used when `opts.code` is the node's code), `cites`, `cited`.
Without a focus, nodes cluster by `group` (named once), `outside` nodes (or the group "Fora desta
matéria") sit pale on a ring around them and acts in a column on the right; in large graphs only
the most connected nodes carry a label, the rest show it on hover or keyboard focus. A legend in
words lists what the drawing has (revoked, missing, between codes, acts, outside).

### Matérias and contributions (`features/materias.py`, `features/contribute.py`)

`lei/materias/<slug>.html` gathers the law of one subject. It leads with the core a person
proposed in the subject's definition (`datasets/subjects/definitions/<slug>.json`,
`schemas/subject_definition.schema.json`): acts by number with a role, each checked against
DRE's catalog by number and by words its summary must contain, and code sections and article
ranges, checked against the database; the run stops on anything it cannot verify. Then come
what rules found automatically (articles by heading words, acts cited by or that amended the
articles, State Budget laws among them), acts whose summaries only contain a keyword (apart,
folded), a graph of the citations (`data/materias/<slug>.graph.json`, at most 80 nodes, always
also as a list), what changed in the last 12 months, and what the page does not cover. Every
entry says where it came from: "Proposta na definição", "Automático: <rule>", or a lawyer's name
and date. The generated `datasets/subjects/<slug>.json` (`schemas/subject.schema.json`) holds no
counts; the page computes them from the database.

```
python3 portal/subjects_seed.py            # regenerate; keeps lawyers' confirmations and withdrawals
python3 portal/subjects_seed.py --check    # fail if the committed files differ (also a test, when the database is built)
python3 portal/subjects_seed.py apply issue.md --by "Nome" --date 2026-12-12 [--act KEY --role "regime geral"]
```

Article pages end with "Melhorar esta página" (wrong citation, missing citation, related act)
and subject pages with confirm / withdraw / suggest links. Each opens a prefilled issue form
(`.github/ISSUE_TEMPLATE/remissao.yml`, `materia.yml`) whose `data` field carries a block
matching `schemas/contribution.schema.json`; `apply` merges a subject block into its file.
The site sends nothing itself.

### Acts and chains (`features/acts.py`)

- `lei/diplomas.html`: every act in DRE's catalog of consolidated acts, searched in the
  browser by number (`dl 262/86`) or words, filtered by kind. The list is
  `data/diplomas.json.gz` (about 0.3 MB), read only by that page and unpacked by the browser.
- `lei/diplomas/<tipo>-<key>.html`: a page per act the codes cite or a subject file
  (`datasets/subjects/`) names, with every citing article and what the act changed in the codes.
  `diplomas.html?q=DL 160/2006&tipo=decreto-lei` opens with that search.
- `lei/revogados.html`: the whole-corpus report's acts repealed and still cited, and the
  repeals published that take effect later.
- On article pages, "Outros diplomas citados" (each act the article cites outside the nine
  codes, with its state) and "Normas citadas que deixaram de vigorar" (the act that repealed
  a cited provision, the date of effect, and that act's state).

An act is matched by the number the text gives, or by a name equal to the catalog's name of
exactly one act (accents, pre-1990 spelling, hyphens and function words aside). A name that
several acts carry lists them all; a name that matches none is not linked; a name whose act
is younger than the citing wording is flagged. The state comes from the catalog and from
`reports/<as-of>-all/report.json.gz` (articles in force per act); the text of acts outside
the codes is not loaded yet, and the pages say what that leaves unknown.

### Tools (`features/tools.py`)

- **Pesquisar** (`pesquisa.html`): full-text search of every article. Words must all appear;
  `"…"` or `«…»` is an exact phrase; `arrend*` a prefix. Accents, case, plural/singular and the
  spelling before the 1990 agreement (`acção`/`ação`, `efectivo`/`efetivo`) are folded the same
  way at build time (`tools.norm`) and in the browser (`assets/search-text.js`); a test checks
  they agree. Ranked with BM25, headings count more. Each code's index is
  `data/text/<code>.json` (the text as the page shows it, where each unit starts, and word ->
  articles), fetched only when that code is searched: 7.1 MB for all nine, 1.9 MB gzipped.
- **Citar** on every article (slot `head`): the citation in Portuguese legal style
  ("artigo 1083.º, n.º 2, alínea a), do Código Civil"; the approving decree and other annexes
  name the act: "artigo 1.º do Decreto-Lei n.º 47344, de 25 de novembro de 1966"), optionally
  "na redação dada pela Lei n.º …" when the act of the present wording is known (article only),
  the stable id and the link. A `§` in the margin of each número and alínea does the same for
  the unit (`assets/cite.js`).
- **Pasta** (`pasta.html`, `assets/dossier.js`): saved articles and units with the visitor's own
  notes, reordered, copied as text (or HTML) for a parecer with the as-of date, or downloaded
  as .txt. Kept in localStorage; nothing is sent.
- **Palette** (`assets/palette.js`): Ctrl-K / ⌘K, or `/` when not typing, on every page: an
  article ("1083 cc"), a code, any page in the top bar or the home tool list
  (`data/palette.json`), or the words in the full-text search.
  It reads queries with the top bar's parser (`window.portalQuery` in `app.js`): an act outside
  the codes ("art. 9 NRAU", "Lei n.º 6/2006", "CSC"; acronyms and names in `data/outside.json`,
  from the catalog plus LGT, EBF, RGIT, CIMI, CIMT in `tools.OUTSIDE_EXTRA`) goes to Diplomas,
  never to a code article with the same number; words with no heading match go to Pesquisar.

### Amending acts (`features/amendments.py`, `assets/amendments.js`, `assets/css/amendments.css`)

`lei/alteracoes/<act>.html`, one page per file in `datasets/amendments/` (written by
`python -m ptlaw left-behind --act "Lei n.º 29/2026"`, schema `schemas/amendment_check.schema.json`).
The page leads with an "Importante" box of the citations the act left behind, each with the
sentence, what happened to the cited text and a suggested new number marked "sugestão
automática — por verificar"; then every changed article as a redline, with a side-by-side view
(script) and moved units marked. Units that did not change, or changed only in spelling
(1990 Acordo Ortográfico), are folded and dimmed. `alteracoes.html` gets a section linking the
pages; the feature adds it after the changes page is written, so it edits no other module.
Without files in `datasets/amendments/` the feature writes nothing, and deleting the module
leaves the build as it was.

### Lawyer tools (`features/lawyer.py`)

- **Linha do tempo** on article pages: every amendment, newest first, with the act, the day it
  was published, the day it took effect and a link to DRE; the act that gave the wording shown
  is marked, and so is one that takes effect after the data's date.
- **`alteracoes.html`**: amendments of the last 12 months before the data's date, by month and
  act, and those already published with a later effect, plus the full report's pending repeals.
- **Feeds**: `feeds/<code>.xml` and `feeds/todos.xml`, Atom 1.0, the 100 newest entries (one per
  act and code). Links are relative to the feed unless `PORTAL_SITE_URL` (e.g.
  `https://microchipgnu.github.io/portugalean/lei/`) is set when building.
- **`definicoes.html`** and **`prazos.html`** (`prazos/<code>.html`): terms defined and time limits
  stated in the text, found by fixed rules that prefer leaving one out to showing a wrong one.
- **Ver também** on article pages: up to six articles sharing citations with this one
  (co-citation and bibliographic coupling, weighted by Adamic–Adar), none linked to it directly.

## Tests

```
python3 -m unittest tests.test_portal       # links, anchors, unchanged text, MCP, masking, document check
node --test portal/worker/worker.test.mjs   # the service: MCP, quotas under concurrency, budget (needs `make portal`)
```

## Limits

- The portal shows what the pipeline knows: the nine codes, as consolidated by DRE on the
  snapshot date. Consolidated text has no legal value.
- The document check finds citations with a grammar much smaller than the pipeline's. It
  reads `artigo`, `art.`, lists and ranges, `n.º`/`n.ºs`, `alínea(s)`, and the act named right
  after the article; articles of other acts (`da Lei n.º 6/2006`, `do CSC`, `do presente
  contrato`) and a contract's own headings are skipped. When the document names no code, the
  code its other citations name most is used, and the row says so; if it names none, the row
  asks. Reads .docx and .txt; .doc, .odt and .pdf must be pasted.
- Readings still go through GitHub. A form that does not need an account needs a small
  service that opens the issue for the reader; the worker is the natural place for it.
- No alerts yet: they need a snapshot every day (PROGRESS.md, milestone 8).
