# n8n workflow map: "UserGuide, FSD, and ReportGeneration"

Source: the n8n export `UserGuide_FSD_ReportGeneration.n8n.json` (58 nodes, tag `Beta`,
`executionOrder: v1`, `binaryMode: separate`). Credential ids, webhook UUIDs and internal
hosts from the export are intentionally **not** reproduced here or anywhere in the repo.

The canvas is divided by five sticky notes into five independent pipelines:

| # | Sticky note | Trigger | What it does | Python module |
|---|-------------|---------|--------------|---------------|
| 1 | Upload Document Pipeline | `On form submission` (form trigger) | PDF user guides / FSDs → chunks → Chroma `user_guide_collection` | `ingest/documents.py`, `server.py` (`/form/user-guide`), `cli.py ingest-docs` |
| 2 | Chat Querying Pipeline | `Webhook` (POST, respond with last node) | Doc Q&A agent on Anthropic Claude Haiku with a vector-store QA tool | `pipelines/chat.py::ask_webhook`, `server.py` (`/webhook/{ask path}`) |
| 3 | Schema Retrieval Pipeline | `When clicking 'Execute workflow'` (manual) | Reads the MS SQL schema, writes one "table card" per table into Chroma `isem_schema` | `ingest/schema.py`, `cli.py ingest-schema` |
| 4 | Testing Chat Querying Pipeline | `When chat message received` (public chat trigger) | Ollama agent that routes between doc Q&A and text-to-SQL | `pipelines/chat.py::chat_message`, `server.py` (`/chat`) |
| 5 | Report Generation Pipeline | `Report Webhook` (POST `isem-report`, respond via Respond nodes) | Agent writes + tests SQL; rows are pulled outside the LLM; output is Excel or an explained PDF (Gotenberg) | `pipelines/report.py`, `report/*`, `server.py` (`/webhook/{report path}`) |

Note that, by position on the canvas, the **Webhook + Anthropic** path is the one labelled
"Chat Querying Pipeline" and the **chat trigger + Ollama + SQL** path is labelled "Testing".

---

## 1. Upload Document Pipeline

```
On form submission ──► Split Files ──► Extract from File ──► Chroma Vector Store: Document Insert
                                                              ▲ ai_document        ▲ ai_embedding
                                              Default Document Loader      Embeddings Document
                                                     ▲ ai_textSplitter
                                       Recursive Character Text Splitter
```

| Node | Type | Settings |
|------|------|----------|
| On form submission | formTrigger v2.5 | Title "User Guide", description "Upload User Guide", one required file field `files` (label "Upload") |
| Split Files | code (JS) | Emits one item per uploaded binary: `json = {filename, mimetype, size}`, `binary.data = file` |
| Extract from File | extractFromFile v1.1 | `operation: pdf`, binary property `data`. Output JSON is pdf-parse style (`text`, `numpages`, `info`, …) |
| Default Document Loader | documentDefaultDataLoader v1.1 | Default JSON mode ("all input data"), custom splitting (uses the splitter below), no extra metadata |
| Recursive Character Text Splitter | textSplitterRecursiveCharacterTextSplitter v1 | `chunkSize` default (1000), `chunkOverlap: 200` |
| Embeddings Document | embeddingsOllama | model `all-minilm:l6-v2` |
| Chroma Vector Store: Document Insert | vectorStoreChromaDB v1.3 | `mode: insert`, collection `user_guide_collection`, `clearCollection: false` |

Python: `ingest/documents.py::ingest_pdf` extracts text with pypdf, splits with a port of
LangChain's `RecursiveCharacterTextSplitter` (1000/200), embeds with the configured
document embedding model and adds to the documents collection. Metadata added per chunk:
`source` (file name), `chunk` index, `loc_lines_from/to` is not reproduced.

## 2. Chat Querying Pipeline (Webhook)

```
Webhook ──► AI Agent ──(last node output returned to caller)
             ▲ ai_languageModel  Anthropic Chat Model (claude-haiku-5-5)
             ▲ ai_memory         Cache (window memory, key = body.id)
             ▲ ai_tool           Vector DB Crawler (vector-store QA tool, topK 6)
                                   ▲ ai_languageModel  Anthropic Chat Model1 (claude-haiku-5-5)
                                   ▲ ai_vectorStore    Chroma Vector Store (user_guide_collection)
                                                         ▲ ai_embedding  Embeddings Ollama (all-minilm:l6-v2)
```

| Node | Settings |
|------|----------|
| Webhook | `POST`, path = a random UUID (not copied), `responseMode: lastNode` → caller gets the agent item, i.e. `{"output": "..."}` |
| AI Agent | Tools agent v3.1. Input text `{{$json.body.question}}`. System prompt: `prompts.WEBHOOK_AGENT_SYSTEM` (verbatim) |
| Cache | memoryBufferWindow v1.3, `sessionKey = {{$json.body.id}}`, window length default (5) |
| Vector DB Crawler | toolVectorStore v1.1, description "use this tool to answer the user's question based on the data from the user guide document which have been vectorized in chroma DB", `topK: 6` |
| Anthropic Chat Model / Model1 | `claude-haiku-5-5`, default options |
| Chroma Vector Store | collection `user_guide_collection` (load mode) |
| Embeddings Ollama | `all-minilm:l6-v2` |

Request body: `{"question": "...", "id": "<session id>"}`.

## 3. Schema Retrieval Pipeline

```
When clicking 'Execute workflow' ──► Microsoft SQL:getSchema ──► Code in JavaScript ──► Chroma Vector Store: Schema Insert
                                                                                          ▲ ai_document   Default Schema Loader
                                                                                          │                 ▲ ai_textSplitter  Recursive Character Text Splitter1 (5000/500)
                                                                                          ▲ ai_embedding  Embeddings Schema (nomic-embed-text:latest)
```

| Node | Settings |
|------|----------|
| Microsoft SQL:getSchema | `executeQuery` with the INFORMATION_SCHEMA + sys.foreign_keys query (verbatim in `ingest/schema.py::SCHEMA_QUERY`). Returns `table` (schema.table), `table_name`, `columns` ("NAME type [NOT NULL], …"), `relations` ("col -> RefTable.col; …"). Excludes tables whose name contains `log` and the tables `_ACCOUNTS`, `_CUSTOMERS`, `_TXN` |
| Code in JavaScript | Builds one text "table card" per row using a hand-written `knowledge` map (purpose, example questions, joins, column meanings) and an optional `skip` set. Output `{pageContent, metadata:{table, table_name, documented}}` |
| Default Schema Loader | JSON mode "expression", data = `{{$json.pageContent}}`, custom splitting |
| Recursive Character Text Splitter1 | `chunkSize: 5000`, `chunkOverlap: 500` |
| Embeddings Schema | `nomic-embed-text:latest` |
| Chroma Vector Store: Schema Insert | `mode: insert`, collection `isem_schema`, `embeddingBatchSize: 5000` |

Card format (one line each, optional lines omitted when empty):

```
Table: dbo.AW_FDS
Purpose: ...
Answers questions like: q1; q2
Joins: ...
Foreign keys: ...
Columns: ...
Column meanings: COL = meaning; ...
```

Quirk kept as data: the `knowledge` map documents `_CUSTOMERS`, but the SQL query excludes
`_CUSTOMERS`, so that entry never reaches Chroma. The Python port keeps both as they are and
logs a warning for documented tables that the query did not return.

## 4. Testing Chat Querying Pipeline (chat trigger)

```
When chat message received ──► AI Agent1
   ▲ ai_languageModel  Ollama Chat Model: ministral-3:128000context-length (ministral-3:latest, numCtx 128000)
   ▲ ai_memory         Simple Memory1 (window memory, key = sessionId)
   ▲ ai_tool           Answer questions with a vector store1 (QA tool, topK 6)
   │                     ▲ ai_languageModel  Ollama Chat Model: ministral-3 (ministral-3:latest)
   │                     ▲ ai_vectorStore    Chroma Vector Store: getDocument (user_guide_collection)
   │                                           ▲ ai_embedding  Embeddings Ollama: all-minilm:l6-v2
   ▲ ai_tool           Chroma Vector Store: findRelevantTables (retrieve-as-tool, isem_schema, topK default 4)
   │                     ▲ ai_embedding  Embeddings Ollama: nomic-embed-text
   ▲ ai_tool           MSSQL: runSelectQuery (SQL tool)
```

| Node | Settings |
|------|----------|
| When chat message received | chatTrigger v1.4, `public: true` (no auth). Input `{sessionId, chatInput}` |
| AI Agent1 | Input `{{$json.chatInput}}`, system prompt `prompts.CHAT_AGENT_SYSTEM` (verbatim) |
| Simple Memory1 | window memory, `sessionKey = {{$json.sessionId}}` |
| Answer questions with a vector store1 | same description as "Vector DB Crawler", `topK: 6` |
| findRelevantTables | description "Finds the database tables relevant to a data question. Returns each table's name, purpose, joins, and columns. Call this FIRST for any data question." |
| MSSQL: runSelectQuery | description "Runs a read-only T-SQL SELECT on Microsoft SQL Server. Always use SELECT TOP 100. Never use INSERT, UPDATE, DELETE, DROP, or EXEC."; one AI-filled argument `sql_query` ("A single T-SQL SELECT statement with TOP 100"). **No code-level guard in n8n**: only the prompt and description keep it read-only |

## 5. Report Generation Pipeline

```
Report Webhook ──► Report Agent ──► Validate Report Request ──► Is Valid? ─true─► Run Report Query ─ok──► Excel or PDF? ─excel─► Convert to Excel ─────────────────────────────► Encode Report File ──► Respond Report
                     ▲ LM  Ollama: Report Agent                               │                     └error─► Respond Query Error   └pdf───► Compute Report Stats ──► Write Explanation ──► Build Report HTML ──► Gotenberg: HTML to PDF ─┘
                     ▲ tool Report findRelevantTables (isem_schema, topK 8)    └false─► Respond Invalid Request                                         ▲ LM Ollama: Explanation
                     │        ▲ embedding Report Embeddings: nomic-embed-text
                     ▲ tool testReportQuery (SQL tool, TOP 5)
```

| Node | Settings / logic |
|------|------------------|
| Report Webhook | `POST`, path `isem-report`, `responseMode: responseNode` |
| Report Agent | Input `{{$json.body.question}}`, system prompt `prompts.REPORT_AGENT_SYSTEM` (verbatim), `maxIterations: 10`, `onError: continueRegularOutput` (an agent failure flows on with no `output`) |
| Ollama: Report Agent | `ministral-3:latest`, `temperature 0.1`, `numCtx 32768` |
| Report findRelevantTables | retrieve-as-tool, `isem_schema`, `topK: 8`, description "Finds the database tables relevant to a report request. Returns each table's name, purpose, joins, and columns. Call this FIRST." |
| testReportQuery | SQL tool, description "Test-runs a read-only T-SQL SELECT (use TOP 5) and returns the rows or the SQL error. Never use INSERT, UPDATE, DELETE, DROP, or EXEC."; argument `sql_query` ("A single T-SQL SELECT statement with TOP 5 for testing") |
| Validate Report Request | JS: parse first `{...}` in agent output (lenient retry with newlines collapsed), fallback to a ```` ```sql ```` block; strip trailing `;`; errors for missing question / missing SQL / not starting with SELECT or WITH / containing `;` / forbidden keyword (`INSERT UPDATE DELETE DROP ALTER TRUNCATE EXEC EXECUTE MERGE CREATE GRANT REVOKE INTO`); row cap: existing `TOP n` → `min(n, 5000)`, otherwise inject `TOP 5000` after `SELECT [DISTINCT]`; format = agent's (`xlsx`/`xls` → `excel`) or keyword fallback; `title` ≤ 80 chars; `fileBase` = sanitized title ≤ 60 chars + `_YYYYMMDDHHMM` (UTC) |
| Is Valid? | `valid == true` |
| Run Report Query | `executeQuery {{$json.sql}}`, `onError: continueErrorOutput` |
| Excel or PDF? | `format == "excel"` (case-insensitive) |
| Convert to Excel | xlsx, sheet `Report`, header row, file `<fileBase>.xlsx` |
| Compute Report Stats | JS: per-column profile over all rows — numeric (sum/avg/min/max, skipping id-like columns and numeric strings with a leading 0), date (earliest/latest), text (distinct + top 5 values when there are repeats); `rowCount`, `truncated = rowCount >= 5000`, `sample` = first 15 rows, `tableRows` = first 200 rows |
| Write Explanation | chainLlm with the explanation prompt (`prompts.explanation_prompt`, verbatim) |
| Ollama: Explanation | `ministral-3:latest`, `temperature 0.2`, `numCtx 32768` |
| Build Report HTML | JS: cleans the LLM HTML (drops code fences, `<script>`, and every tag other than h2 h3 p ul ol li strong em b i br), builds an A4-landscape HTML report (title, meta line, request box, explanation, column overview table, data table, SQL) and hands it on as `index.html` |
| Gotenberg: HTML to PDF | multipart POST to `<gotenberg>/forms/chromium/convert/html` with `files=index.html`, `preferCssPageSize=true`, `printBackground=true`, 120 s timeout |
| Encode Report File | JS: body `[ {valid:true, errors:[], question, sql:"", format, title, fileBase, notes, agentRaw: notes or "Your report is ready.", file:"data:<mime>;base64,..."} ]` |
| Respond Report | 200, JSON body above |
| Respond Invalid Request | 200, `[ {valid:false, errors, question, sql:"", format, title, fileBase, notes, agentRaw} ]` where `agentRaw` = notes, else the agent's raw text if it does not look like JSON/SQL/tool-call text, else "Sorry, I could not generate that report. Please try rephrasing your request." |
| Respond Query Error | 200, same shape with `errors: ["The report query failed: <message>"]` and the "Sorry…" text |

---

## Things n8n does implicitly, and how the port handles them

* **Tool names.** n8n names agent tools after their node names. The prompts call the doc tool
  `Answer_questions_with_a_vector_store`, but the nodes are named "Vector DB Crawler" and
  "Answer questions with a vector store1", so in n8n the names do not quite match the prompts.
  The port names the tools exactly as the prompts reference them
  (`Answer_questions_with_a_vector_store`, `findRelevantTables`, `MSSQL_runSelectQuery`,
  `testReportQuery`).
* **Vector-store QA tool.** n8n's "Answer questions with a vector store" runs a LangChain
  retrieval QA ("stuff") chain: retrieve `topK` chunks, then ask its own LLM to answer from them.
  The port reproduces that with LangChain's default chat QA prompt (`prompts.QA_SYSTEM`).
  That prompt is reproduced from LangChain's public source as best known; verify against your
  n8n version if exact wording matters.
* **Retrieve-as-tool.** Returns the matching documents (`pageContent` + `metadata`) as JSON text.
* **Window memory.** n8n's default window is 5 exchanges; configurable (`MEMORY_WINDOW`).
  Memory is in-process, like n8n's Simple Memory.
* **Document loader.** n8n's default loader in "all input data" mode also turns small string
  fields from the PDF extraction (e.g. PDF producer/title) into their own tiny chunks. The port
  embeds the extracted text only.
* **Schema loader metadata.** n8n's loader does not carry the Code node's `metadata` object into
  Chroma. The port stores it (`table`, `table_name`, `documented`), which is harmless and helps
  debugging.

---

## Not in the workflow: settings walkthroughs

This flow is new and has no n8n node behind it. `POST /settings/assist`
(`pipelines/settings.py`, `pipelines/settings_responses.py`) and the CLI commands
`build-walkthroughs`, `review-walkthroughs`, `publish-walkthroughs` and `settings` serve
step-by-step walkthroughs that a person approved, from the Chroma collection
`WALKTHROUGH_COLLECTION`. `eval-settings` (`walkthroughs/evaluate.py`) scores that route on a
labelled question file. Its prompts live in `prompts_settings.py`, apart from the verbatim
workflow prompts in `prompts.py`. Only one existing piece is reused: for "what does this setting
do" questions, the doc Q&A answer (`tools.answer_from_store` with the `ASK_QA` role). None of the
five pipelines above changed. See `README.md`, section "Settings walkthroughs".
