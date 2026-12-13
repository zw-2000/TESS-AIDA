# PR Review & Code Quality Guidelines

Apply when **writing**, **reviewing** or **modifying** code here. Focus on substantive issues, not style.

---

## 1. Tests (blocking)

- Every change needs a test that failed before the change and passes after. Bug fix: a test reproducing the bug. Feature: a test of the new behaviour.
- A new feature must land with its tests in the `tests/` suite, in the matching `tests/test_*.py` file (or a new one if none fits).
- Tests run offline with scripted models and fakes (`tests/fakes.py`); never add a test that needs Ollama, Chroma, SQL Server, Gotenberg or the network.
- Do not weaken or delete an existing assertion to make a change pass.
- Parity code (splitter, report stats/HTML/Excel) is checked against fixtures generated from the original JS; change the fixtures only by regenerating them with `scripts/js_golden.js`.

## 2. PR title & description

- Title is imperative and names the component and concrete change. Reject "Update", "WIP", "Misc", "Changes".
- Description says what and why, and calls out changes to HTTP routes, response shapes, CLI commands or env settings.
- Link related issues ("Fixes #123").

## 3. SQL safety (security-critical)

- LLM-written SQL must always pass through `sql_guard.py` (read-only check, row cap) before `db.py` runs it. No path may execute model SQL without it.
- Guard changes need tests for bypass attempts: multiple statements, comments, `EXEC`, `INTO`, write keywords inside strings or identifiers.
- Never interpolate user or model text into SQL outside the guarded path.
- `db.py` must stay read-only in intent; the DB login is expected to be `db_datareader`.

## 4. HTTP API & response contracts

- The report response shape (`pipelines/responses.py`) and the `/webhook/...`, `/chat` and `/form/user-guide` bodies must stay compatible with the iSEM.ai backend. Flag any change to field names, types or status codes.
- `X-API-Key` checks must not be bypassed on any new route.
- Keep upload size limit, report concurrency limit (HTTP 429) and session cap behaviour intact.

## 5. Prompts & agent behaviour

- Prompts in `prompts.py` are verbatim from the workflow. Edits need a reason and must stay consistent with `docs/workflow-map.md`.
- Tool-routing rules (the webhook agent must call doc QA; chat agent routes docs vs SQL) need a routing test when changed.
- Provider-specific code stays in `llm.py`; `anthropic` and `pyodbc` are optional extras, so import them lazily.

## 6. Vector stores & embeddings

- A Chroma collection is bound to one embedding model (`all-minilm:l6-v2` for docs, `nomic-embed-text` for schema). Changing a model or chunking parameters requires re-ingestion; call it out.
- Re-uploading a file with the same name must replace its old chunks, not duplicate them.

## 7. Config & secrets

- New settings go in `config.py` and `config/.env.example` together, with a safe default.
- No credentials, tokens or connection strings in code, tests, logs or error messages.

## 8. Errors & robustness

- Pipelines return the documented invalid/error response; they must not leak stack traces or SQL credentials to the caller.
- Do not swallow exceptions silently; keep error handling when moving code.
- Report generation is bounded (row cap, concurrency); changes must not remove those bounds.

## 9. Scope & simplicity

- Keep the diff to what the task needs. No new dependency for a few lines of code.
- Update `README.md` and `docs/workflow-map.md` when behaviour, routes or settings change.
