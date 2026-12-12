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
