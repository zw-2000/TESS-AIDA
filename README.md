# iSEM.ai docs assistant (Python port of the n8n workflow)

A plain-Python rebuild of the n8n workflow **"UserGuide, FSD, and ReportGeneration"**: the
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

The report response keeps the exact shape the iSEM.ai backend gets from n8n today.

## n8n node → Python

| n8n node(s) | Python |
|-------------|--------|
| On form submission, Split Files | `server.py` `/form/user-guide`, `ingest/documents.py::UploadedFile` |
| Extract from File | `ingest/documents.py::extract_pdf_text` (pypdf) |
| Default Document Loader, Recursive Character Text Splitter (1000/200) | `splitter.py`, `ingest/documents.py::ingest_pdf` |
| Embeddings Document / Embeddings Ollama / …all-minilm:l6-v2 | `embeddings.py::OllamaEmbeddings` (`DOC_EMBED_MODEL`) |
| Chroma Vector Store: Document Insert / Chroma Vector Store / getDocument | `vectorstore.py::ChromaStore` (`DOC_COLLECTION`) |
| Webhook | `server.py` `/webhook/{ASK_WEBHOOK_PATH}` |
| AI Agent, Anthropic Chat Model, Cache | `pipelines/chat.py::ask_webhook` (role `ASK_AGENT`), `memory.py` |
| Vector DB Crawler, Anthropic Chat Model1 | `tools.py::doc_qa_tool` (role `ASK_QA`) |
| When clicking 'Execute workflow' | `cli.py ingest-schema` |
| Microsoft SQL:getSchema | `ingest/schema.py::SCHEMA_QUERY` |
| Code in JavaScript | `ingest/schema.py::KNOWLEDGE`, `build_table_docs` |
| Default Schema Loader, Recursive Character Text Splitter1 (5000/500), Embeddings Schema, Chroma Vector Store: Schema Insert | `ingest/schema.py::ingest_schema` |
| When chat message received | `server.py` `/chat` |
| AI Agent1, Ollama Chat Model: ministral-3:128000context-length, Simple Memory1 | `pipelines/chat.py::chat_message` (role `CHAT_AGENT`) |
| Answer questions with a vector store1, Ollama Chat Model: ministral-3 | `tools.py::doc_qa_tool` (role `CHAT_QA`) |
| Chroma Vector Store: findRelevantTables, Embeddings Ollama: nomic-embed-text | `tools.py::retrieve_tool` (top 4) |
| MSSQL: runSelectQuery | `tools.py::sql_tool` + `sql_guard.guard_select` |
| Report Webhook | `server.py` `/webhook/{REPORT_WEBHOOK_PATH}` |
| Report Agent, Ollama: Report Agent | `pipelines/report.py::generate_report_sql` (role `REPORT_AGENT`) |
| Report findRelevantTables, Report Embeddings | `tools.py::retrieve_tool` (top 8) |
| testReportQuery | `tools.py::sql_tool` (5 rows) |
| Validate Report Request, Is Valid? | `sql_guard.py::validate_report_request` |
| Run Report Query | `db.py::MsSqlDatabase.query` |
| Excel or PDF?, Convert to Excel | `pipelines/report.py::run_report`, `report/excel.py` |
| Compute Report Stats | `report/stats.py` |
| Write Explanation, Ollama: Explanation | `prompts.py::explanation_prompt` (role `EXPLANATION`) |
| Build Report HTML | `report/html.py` |
| Gotenberg: HTML to PDF | `report/pdf.py` |
| Encode Report File, Respond Report, Respond Invalid Request, Respond Query Error | `pipelines/responses.py` |

## Where the port differs from n8n

Kept the same: every prompt and tool description, chunk sizes, topK values, model options,
the validation rules and messages, the stats, the HTML report and the response shapes.
The JS code nodes and LangChain JS's splitter were run on test inputs and the Python output
is checked against theirs (`tests/fixtures`).

Changed on purpose (safer, or n8n behaviour that has no direct equivalent):

1. **SQL guard is stricter and applies everywhere.** Comments are removed and string
   literals masked before checking, more keywords are blocked (OPENROWSET, OPENQUERY, BULK,
   DBCC, WAITFOR, DECLARE, …), and the chat agent's SQL tool and `testReportQuery` are now
   guarded too (in n8n only the report's final query was checked in code).
2. **Row caps are enforced when fetching**, not only by rewriting `TOP`. In n8n, `WITH …`
   queries and `TOP n PERCENT` slipped past the 5,000-row cap; the chat SQL tool now returns at
   most `CHAT_SQL_MAX_ROWS` (100) rows.
3. **The LLM's HTML has its attributes removed**, so it cannot add styles or URLs that
   Gotenberg's browser would load.
4. **Report file failures return the error JSON** (`"The report file could not be built: …"`)
   instead of an HTTP 500.
5. **Tool names follow the prompts** (`Answer_questions_with_a_vector_store`, …). n8n named
   tools after nodes ("Vector DB Crawler"), which did not match what the prompts asked for.
6. Optional `API_KEY` header check (the n8n chat trigger was public). Off by default.
7. Memory is skipped when a request has no session id (n8n would error).
8. Excel/PDF columns come from the query's column list, so an empty result still has headers.

Not reproducible exactly, see `docs/workflow-map.md`: the QA prompt inside n8n's vector-store
tool (LangChain's default, reproduced from LangChain's source), small string fields from the
PDF extraction that n8n's loader also embedded, and n8n's hosted chat page.

## Tests

```bash
pytest
```

Everything runs offline with scripted models and fake stores. Covered: SQL guard and row cap,
the splitter, routing in both chat agents, every branch of the report pipeline, report stats,
HTML, Excel and data-URI encoding, schema cards, provider message conversion and the HTTP
routes.
