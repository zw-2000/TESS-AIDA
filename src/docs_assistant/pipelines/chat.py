"""Chat Querying Pipeline (webhook) and Testing Chat Querying Pipeline (chat trigger)."""
from __future__ import annotations

from ..agent import run_agent
from ..db import Database
from ..llm import ChatModel
from ..memory import WindowMemory
from ..prompts import (CHAT_AGENT_SYSTEM, CHAT_SQL_ARG_DESCRIPTION, CHAT_SQL_TOOL_DESCRIPTION,
                       CHAT_TABLES_TOOL_DESCRIPTION, DOC_QA_TOOL_DESCRIPTION, WEBHOOK_AGENT_SYSTEM)
from ..tools import CHAT_SQL_TOOL_NAME, doc_qa_tool, retrieve_tool, sql_tool
from ..vectorstore import ChromaStore


def ask_webhook(question: str, session_id: str | None, *, agent_model: ChatModel, qa_model: ChatModel,
                doc_store: ChromaStore, memory: WindowMemory, qa_top_k: int = 6,
                max_iterations: int = 10) -> dict:
    """Webhook -> "AI Agent" (doc Q&A only). Returns {"output": ...} like responseMode lastNode."""
    tools = [doc_qa_tool(doc_store, qa_model, DOC_QA_TOOL_DESCRIPTION, top_k=qa_top_k)]
    result = run_agent(agent_model, WEBHOOK_AGENT_SYSTEM, question, tools, memory=memory,
                       session_id=session_id, max_iterations=max_iterations)
    return {"output": result.output}


def chat_message(chat_input: str, session_id: str | None, *, agent_model: ChatModel, qa_model: ChatModel,
                 doc_store: ChromaStore, tables_store: ChromaStore, db: Database, memory: WindowMemory,
                 qa_top_k: int = 6, tables_top_k: int = 4, sql_max_rows: int = 100,
                 max_iterations: int = 10) -> dict:
    """Chat trigger -> "AI Agent1" (routes between doc Q&A and text-to-SQL)."""
    tools = [
        doc_qa_tool(doc_store, qa_model, DOC_QA_TOOL_DESCRIPTION, top_k=qa_top_k),
        retrieve_tool(tables_store, CHAT_TABLES_TOOL_DESCRIPTION, top_k=tables_top_k),
        sql_tool(db, CHAT_SQL_TOOL_NAME, CHAT_SQL_TOOL_DESCRIPTION, CHAT_SQL_ARG_DESCRIPTION,
                 max_rows=sql_max_rows),
    ]
    result = run_agent(agent_model, CHAT_AGENT_SYSTEM, chat_input, tools, memory=memory,
                       session_id=session_id, max_iterations=max_iterations)
    return {"output": result.output}
