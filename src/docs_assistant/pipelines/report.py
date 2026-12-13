"""Report Generation Pipeline (POST {"question": "..."} -> PDF or Excel as a data URI)."""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from typing import Callable

from ..agent import run_agent
from ..db import Database
from ..llm import ChatModel, complete
from ..prompts import (REPORT_AGENT_SYSTEM, REPORT_SQL_ARG_DESCRIPTION, REPORT_SQL_TOOL_DESCRIPTION,
                       REPORT_TABLES_TOOL_DESCRIPTION, explanation_prompt)
from ..report.excel import XLSX_MIME, rows_to_xlsx
from ..report.html import build_report_html
from ..report.pdf import PDF_MIME
from ..report.stats import compute_report_stats
from ..sql_guard import validate_report_request
from ..tools import REPORT_SQL_TOOL_NAME, retrieve_tool, sql_tool
from ..vectorstore import ChromaStore
from .responses import encode_report_file, respond_error, respond_invalid

log = logging.getLogger(__name__)


@dataclass
class ReportDeps:
    agent_model: ChatModel
    explanation_model: ChatModel
    db: Database
    tables_store: ChromaStore
    render_pdf: Callable[[str], bytes]
    max_rows: int = 5000
    tables_top_k: int = 8
    max_iterations: int = 10
    test_rows: int = 5


def generate_report_sql(question: str, deps: ReportDeps) -> str:
    """"Report Agent". Errors become an empty output (onError: continueRegularOutput)."""
    tools = [
        retrieve_tool(deps.tables_store, REPORT_TABLES_TOOL_DESCRIPTION, top_k=deps.tables_top_k),
        sql_tool(deps.db, REPORT_SQL_TOOL_NAME, REPORT_SQL_TOOL_DESCRIPTION, REPORT_SQL_ARG_DESCRIPTION,
                 max_rows=deps.test_rows, flag_cap=False),
    ]
    try:
        return run_agent(deps.agent_model, REPORT_AGENT_SYSTEM, question, tools,
                         max_iterations=deps.max_iterations).output
    except Exception:
        log.exception("Report agent failed")
        return ""


def run_report(question: str | None, deps: ReportDeps, now: dt.datetime | None = None) -> list[dict]:
    question = str(question or "")
    agent_output = generate_report_sql(question, deps) if question.strip() else ""
    req = validate_report_request(agent_output, question, max_rows=deps.max_rows, now=now)
    if not req.valid:  # "Is Valid?" false branch
        return respond_invalid(req)

    try:  # "Run Report Query" (error output -> "Respond Query Error")
        result = deps.db.query(req.sql, max_rows=deps.max_rows)
    except Exception as exc:
        log.warning("Report query failed: %s", exc)
        return respond_error(req, "see the server log")

    if len(result.rows) >= deps.max_rows:  # the SQL is capped at max_rows, so a full page may be cut off
        req.notes = (req.notes + " " if req.notes else "") + f"Capped at {deps.max_rows:,} rows; the data may be incomplete."
    try:
        if req.format == "excel":  # "Excel or PDF?" true branch
            return encode_report_file(req, rows_to_xlsx(result.columns, result.rows), XLSX_MIME)
        stats = compute_report_stats(req.as_dict(), result.rows, result.columns, max_rows=deps.max_rows)
        try:
            explanation = complete(deps.explanation_model, explanation_prompt(stats))
        except Exception:  # the data and stats are complete: ship the report without the prose
            log.exception("Explanation failed, building the report without it")
            explanation = ""
        html = build_report_html(stats, explanation, now=now)
        return encode_report_file(req, deps.render_pdf(html), PDF_MIME)
    except Exception as exc:
        log.exception("Report file could not be built")
        return respond_error(req, "see the server log", prefix="The report file could not be built: ")
