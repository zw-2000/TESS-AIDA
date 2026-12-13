"""The agent tools wired into the n8n agents (sub-nodes on the ai_tool inputs)."""
from __future__ import annotations

import json
import logging

from .agent import Tool, single_input_tool
from .db import Database
from .jsonutil import to_jsonable
from .llm import ChatModel
from .prompts import QA_SYSTEM
from .sql_guard import SqlGuardError, apply_row_cap, guard_select
from .vectorstore import ChromaStore

log = logging.getLogger(__name__)

DOC_QA_TOOL_NAME = "Answer_questions_with_a_vector_store"
TABLES_TOOL_NAME = "findRelevantTables"
CHAT_SQL_TOOL_NAME = "MSSQL_runSelectQuery"
REPORT_SQL_TOOL_NAME = "testReportQuery"


def answer_from_store(question: str, store: ChromaStore, qa_model: ChatModel, top_k: int) -> str:
    """n8n "Answer questions with a vector store": retrieve top_k chunks, answer with its own LLM."""
    docs = store.similarity_search(question, k=top_k)
    context = "\n\n".join(d.page_content for d in docs)
    messages = [
        {"role": "system", "content": QA_SYSTEM.replace("{context}", context)},
        {"role": "user", "content": question},
    ]
    return qa_model.chat(messages).content


def doc_qa_tool(store: ChromaStore, qa_model: ChatModel, description: str, top_k: int = 6,
                name: str = DOC_QA_TOOL_NAME) -> Tool:
    return single_input_tool(name, description, lambda q: answer_from_store(q, store, qa_model, top_k))


def retrieve_tool(store: ChromaStore, description: str, top_k: int = 4, name: str = TABLES_TOOL_NAME) -> Tool:
    """n8n Chroma node in "retrieve-as-tool" mode: return matching documents as JSON."""

    def run(query: str) -> str:
        docs = store.similarity_search(query, k=top_k)
        return json.dumps([d.as_n8n() for d in docs], ensure_ascii=False)

    return single_input_tool(name, description, run)


def run_guarded_sql(db: Database, sql: str, max_rows: int, flag_cap: bool = True) -> str:
    """Guard, run, and return rows as JSON (or the error text, so the agent can fix its SQL)."""
    try:
        clean = apply_row_cap(guard_select(sql), max_rows)  # so the server stops early, not only the fetch
    except SqlGuardError as exc:
        return "Error: query rejected: " + "; ".join(exc.errors)
    try:
        result = db.query(clean, max_rows=max_rows)
    except Exception as exc:
        log.warning("SQL tool failed: %s", exc)
        # Keep the driver's own message (the agent needs it to fix its SQL), drop the "[08001][Microsoft]..." prefix.
        return "Error: " + str(exc).rsplit("]", 1)[-1].strip()[:300]
    # The row cap already limits the query to max_rows, so a full page means "maybe cut off".
    rows = to_jsonable(result.rows)
    if flag_cap and len(result.rows) >= max_rows:
        return json.dumps({
            "rows": rows,
            "truncated": True,
            "note": f"The result is capped at {max_rows} rows and may be incomplete. "
                    "Use COUNT/aggregates or add filters for accurate totals.",
        }, ensure_ascii=False)
    return json.dumps(rows, ensure_ascii=False)


def sql_tool(db: Database, name: str, description: str, arg_description: str, max_rows: int,
             flag_cap: bool = True) -> Tool:
    return single_input_tool(name, description, lambda sql: run_guarded_sql(db, sql, max_rows, flag_cap),
                             arg="sql_query", arg_description=arg_description)
