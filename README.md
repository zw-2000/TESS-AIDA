# iSEM.ai docs assistant

A plain-Python build of the **"UserGuide, FSD, and ReportGeneration"**: the
iSEM.ai assistant that answers questions from the user guide and functional spec documents,
answers data questions with text-to-SQL over MS SQL Server, and generates PDF or Excel reports.

No LangChain and no n8n. Small, well-known libraries only: `ollama`, `chromadb-client`,
`pyodbc`, `fastapi`/`uvicorn`, `httpx`, `pypdf`, `openpyxl`, and optionally `anthropic`.

## What the workflow does

| Pipeline | Trigger | In plain words |
|----------|---------|----------------|
| Upload Document | Upload form | Takes PDF user guides / FSDs, splits them into 1,000-character chunks (200 overlap), embeds them with `all-minilm:l6-v2` and stores them in Chroma (`user_guide_collection`). |
| Chat Querying | Webhook `{question, id}` | A Claude Haiku agent answers "how do I…" questions. It must call a vector-store QA tool, which retrieves the 6 best chunks and answers from them only. Remembers the last 5 exchanges per `id`. |
| Schema Retrieval | Manual run | Reads every table's columns and foreign keys from SQL Server, writes one "table card" per table (with hand-written purpose, example questions, joins, column meanings), embeds with `nomic-embed-text` into Chroma (`isem_schema`). |
| Testing Chat Querying | Chat `{sessionId, chatInput}` | An Ollama `ministral-3` agent that routes: how-to questions go to the doc QA tool; data questions go to `findRelevantTables` then a read-only SQL tool. |
| Report Generation | Webhook `{question}` | An agent finds tables, writes and test-runs a SELECT, and picks PDF or Excel. Code then checks the SQL is read-only, caps it at 5,000 rows and runs it. Excel: the rows as an `.xlsx`. PDF: column statistics + an LLM-written explanation + the first 200 rows, rendered by Gotenberg. The file comes back as a base64 data URI in JSON. |

The full node-by-node map, with every prompt and parameter, is in
[`docs/workflow-map.md`](docs/workflow-map.md).

## Layout

```
config/.env.example          every host, credential, DB and model name (copy to config/.env)
docs/workflow-map.md         node-by-node map of the n8n workflow
src/docs_assistant/
  config.py                  Settings from env; one block per chat-model node ("role")
  prompts.py                 system prompts and tool descriptions, verbatim from the workflow
  llm.py                     Ollama / Anthropic chat with tool calling, one message format
  agent.py                   tools agent loop (stands in for n8n "AI Agent")
  tools.py                   doc QA tool, findRelevantTables, SQL tools
  memory.py                  window memory per session ("Simple Memory" / "Cache")
  embeddings.py              Ollama embeddings
  vectorstore.py             Chroma (HTTP) store
  splitter.py                LangChain JS RecursiveCharacterTextSplitter, ported
  sql_guard.py               read-only guard, row cap, "Validate Report Request"
  db.py                      SQL Server via pyodbc (read-only intent)
  ingest/documents.py        Upload Document Pipeline
  ingest/schema.py           Schema Retrieval Pipeline (edit KNOWLEDGE here)
  pipelines/chat.py          Chat Querying + Testing Chat Querying pipelines
  pipelines/report.py        Report Generation Pipeline
  pipelines/responses.py     webhook response bodies
  report/stats.py            "Compute Report Stats"
  report/html.py             "Build Report HTML"
  report/excel.py            "Convert to Excel"
  report/pdf.py              "Gotenberg: HTML to PDF"
  container.py               builds clients lazily from settings
  server.py                  FastAPI routes (the triggers)
  cli.py                     serve / ingest / ask / chat / report from a terminal
scripts/js_golden.js         runs the workflow's own JS nodes to make test fixtures
tests/                       offline unit tests
```

## Setup

Requirements: Python 3.10+, and reachable Ollama, Chroma, SQL Server and Gotenberg services
(the same ones the n8n workflow used).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[anthropic,mssql,dev]"      # or: pip install -r requirements.txt
cp config/.env.example config/.env           # then fill it in
```

* **SQL Server**: install Microsoft's ODBC driver (e.g. "ODBC Driver 18 for SQL Server") for
  `pyodbc`. Use a login that only has `db_datareader`; the code guard is a second line of
  defence, not the first.
* **Ollama**: `ollama pull ministral-3`, `ollama pull all-minilm:l6-v2`, `ollama pull nomic-embed-text`.
* **Gotenberg** (PDF reports): e.g. `docker run --rm -p 3000:3000 gotenberg/gotenberg:8`, and
  set `GOTENBERG_URL`.
* **Anthropic**: only if a role's provider is `anthropic` (the workflow's webhook chat path
  used Claude Haiku). Set any role to `ollama` to run fully local.

Existing Chroma collections built by n8n can be reused as long as the embedding model per
collection stays the same (`all-minilm:l6-v2` for documents, `nomic-embed-text` for schema).

## Run

```bash
docs-assistant serve                                   # HTTP server on HOST:PORT
docs-assistant ingest-schema                           # the manual "Execute workflow" trigger
docs-assistant ingest-docs UserGuide.pdf FSD.pdf       # same as the upload form
docs-assistant ask "How do I add a false positive?"    # webhook chat path
docs-assistant chat "How many cases are open?"         # chat-trigger path (docs + SQL)
docs-assistant report "Export all open cases" --out reports_out
```

HTTP routes (send `X-API-Key` if `API_KEY` is set):

| Route | Body | Response |
|-------|------|----------|
| `POST /webhook/{ASK_WEBHOOK_PATH}` | `{"question": "...", "id": "session"}` | `{"output": "..."}` |
| `POST /chat` | `{"sessionId": "...", "chatInput": "..."}` | `{"output": "..."}` |
| `GET/POST /form/user-guide` | multipart field `files` (PDFs) | per-file chunk counts |
| `POST /webhook/{REPORT_WEBHOOK_PATH}` | `{"question": "..."}` | `[{"valid", "errors", "question", "sql", "format", "title", "fileBase", "notes", "agentRaw", "file"?}]` |

With `API_KEY` set, a browser cannot use the upload form (it cannot send the header): upload with
`curl -H "X-API-Key: ..." -F files=@guide.pdf http://host:8080/form/user-guide` or `docs-assistant ingest-docs`.
Uploads are limited to 50 MB per file, at most 4 reports run at once (more get HTTP 429), and the
chat memory keeps the 1,000 most recent sessions (it is per process, so run one worker).
Re-uploading a file with the same name replaces its old chunks.

The report response keeps the exact shape the iSEM.ai backend gets from n8n today.

## Tests

```bash
pytest
```

Everything runs offline with scripted models and fake stores. Covered: SQL guard and row cap,
the splitter, routing in both chat agents, every branch of the report pipeline, report stats,
HTML, Excel and data-URI encoding, schema cards, provider message conversion and the HTTP
routes.
