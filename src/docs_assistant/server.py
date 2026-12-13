"""HTTP entry points (the workflow's triggers).

| n8n trigger                  | Route                                   |
|------------------------------|-----------------------------------------|
| Webhook (chat querying)      | POST /webhook/{ASK_WEBHOOK_PATH}        |
| When chat message received   | POST /chat                              |
| On form submission           | GET/POST /form/user-guide               |
| Report Webhook               | POST /webhook/{REPORT_WEBHOOK_PATH}     |
| When clicking 'Execute...'   | CLI: docs-assistant ingest-schema       |

New, not part of the n8n port: POST /settings/assist (settings walkthroughs).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from .config import Settings
from .container import Container
from .ingest.documents import UploadedFile, ingest_files
from .pipelines.chat import ask_webhook, chat_message
from .pipelines.report import run_report
from .pipelines.settings import assist

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UPLOAD_REQUEST_BYTES = 200 * 1024 * 1024  # all files of one upload together
MAX_JSON_BYTES = 64 * 1024  # questions are short; chat memory keeps whole exchanges, so this bounds it too
MAX_CONCURRENT_REPORTS = 4  # shortcut: fixed limit, make it a setting if reports need more parallelism

FORM_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>User Guide</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;max-width:560px;margin:40px auto">
<h1>User Guide</h1><p>Upload User Guide</p>
<form method="post" enctype="multipart/form-data">
<label>Upload <input type="file" name="files" accept="application/pdf" multiple required></label>
<p><button type="submit">Submit</button></p></form></body></html>"""


def create_app(settings: Settings | None = None, container: Any = None) -> FastAPI:
    settings = settings or Settings.from_env()
    container = container or Container(settings)
    app = FastAPI(title="iSEM.ai docs assistant (n8n port)")
    app.state.container = container
    if not settings.api_key:
        log.warning("API_KEY is not set: all routes (upload, report, chat) are unauthenticated")
    if not settings.settings_user_secret:
        log.warning("SETTINGS_USER_SECRET is not set: /settings/assist trusts every caller and applies no role filter")

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        # shortcut: trusts Content-Length, so a chunked body with no length passes; enforce at the proxy if that matters.
        limit = MAX_UPLOAD_REQUEST_BYTES if request.url.path.startswith("/form/") else MAX_JSON_BYTES
        if int(request.headers.get("content-length") or 0) > limit:
            return JSONResponse({"detail": "Request body is too large"}, status_code=413)
        return await call_next(request)

    def check_key(request: Request) -> None:
        if settings.api_key:
            given = request.headers.get("x-api-key", "")
            if not hmac.compare_digest(given.encode(), settings.api_key.encode()):
                raise HTTPException(status_code=401, detail="Invalid or missing API key")

    auth = [Depends(check_key)]

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    async def json_body(request: Request) -> dict:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Body must be JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Body must be a JSON object")
        return body

    def ask(body: dict = Depends(json_body)) -> dict:
        question = str(body.get("question") or "")
        if not question.strip():
            raise HTTPException(status_code=400, detail='Missing "question"')
        s = settings
        return ask_webhook(
            question, body.get("id"),
            agent_model=container.model("ASK_AGENT"), qa_model=container.model("ASK_QA"),
            doc_store=container.doc_store, memory=container.ask_memory,
            qa_top_k=s.qa_top_k, max_iterations=s.agent_max_iterations,
        )

    def chat(body: dict = Depends(json_body)) -> dict:
        chat_input = str(body.get("chatInput") or "")
        if not chat_input.strip():
            raise HTTPException(status_code=400, detail='Missing "chatInput"')
        s = settings
        return chat_message(
            chat_input, body.get("sessionId"),
            agent_model=container.model("CHAT_AGENT"), qa_model=container.model("CHAT_QA"),
            doc_store=container.doc_store, tables_store=container.schema_store, db=container.db,
            memory=container.chat_memory, qa_top_k=s.qa_top_k, tables_top_k=s.chat_tables_top_k,
            sql_max_rows=s.chat_sql_max_rows, max_iterations=s.agent_max_iterations,
        )

    def user_roles(user: Any) -> set[str] | None:
        """Roles from the user context the gateway signs (plan 6.1). No secret set: no filter (plan B2)."""
        secret = settings.settings_user_secret
        if not secret:
            return None
        if not isinstance(user, dict) or not isinstance(user.get("sig"), str):
            raise HTTPException(status_code=401, detail="Invalid or expired user context")
        fields = {k: v for k, v in user.items() if k != "sig"}
        canonical = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
        want = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
        exp, roles = fields.get("exp"), fields.get("roles")
        if not (hmac.compare_digest(want.encode(), user["sig"].encode())
                and type(exp) in (int, float) and exp > time.time()
                and isinstance(roles, list) and all(isinstance(r, str) for r in roles)):
            raise HTTPException(status_code=401, detail="Invalid or expired user context")
        return set(roles)

    def settings_assist(body: dict = Depends(json_body)) -> dict:
        question, choose, session_id = body.get("question"), body.get("choose"), body.get("sessionId")
        if isinstance(choose, str) and choose:  # a clarify button: its options were filtered when offered
            return assist(container.settings_deps(), None, session_id, choose=choose)
        if not isinstance(question, str) or not question.strip():
            raise HTTPException(status_code=400, detail='Missing "question" or "choose"')
        return assist(container.settings_deps(), question, session_id, user_roles(body.get("user")))

    report_slots = threading.BoundedSemaphore(MAX_CONCURRENT_REPORTS)

    def report(body: dict = Depends(json_body)) -> JSONResponse:
        if not report_slots.acquire(blocking=False):  # reports take minutes; don't let them fill the thread pool
            raise HTTPException(status_code=429, detail="Too many reports running, try again shortly")
        try:
            return JSONResponse(run_report(body.get("question"), container.report_deps()), status_code=200)
        finally:
            report_slots.release()

    def form_page() -> HTMLResponse:
        return HTMLResponse(FORM_HTML)

    async def form_submit(files: list[UploadFile] = File(...)) -> dict:
        uploaded = []
        for f in files:
            data = await f.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"{f.filename}: file is larger than 50 MB")
            uploaded.append(UploadedFile(f.filename or "upload.pdf", f.content_type or "", data))
        from starlette.concurrency import run_in_threadpool

        results = await run_in_threadpool(ingest_files, uploaded, container.doc_store, container.doc_splitter)
        return {"files": results}

    app.add_api_route(f"/webhook/{settings.ask_webhook_path}", ask, methods=["POST"], dependencies=auth)
    app.add_api_route("/chat", chat, methods=["POST"], dependencies=auth)
    app.add_api_route(f"/webhook/{settings.report_webhook_path}", report, methods=["POST"], dependencies=auth)
    app.add_api_route("/form/user-guide", form_page, methods=["GET"], dependencies=auth)
    app.add_api_route("/form/user-guide", form_submit, methods=["POST"], dependencies=auth)
    app.add_api_route("/settings/assist", settings_assist, methods=["POST"], dependencies=auth)
    return app


def get_app() -> FastAPI:  # for `uvicorn docs_assistant.server:get_app --factory`
    return create_app()
