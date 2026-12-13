"""Offline stand-ins for the model, vector store, database and PDF renderer."""
from __future__ import annotations

from docs_assistant.db import QueryResult
from docs_assistant.llm import ChatResult, ToolCall
from docs_assistant.vectorstore import Document


class ScriptedModel:
    """Returns the scripted ChatResults in order and records what it was sent."""

    def __init__(self, *results: ChatResult | str):
        self.results = [r if isinstance(r, ChatResult) else ChatResult(r) for r in results]
        self.calls: list[dict] = []

    def chat(self, messages, tools=None, response_format=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": [t.name for t in (tools or [])],
                           "response_format": response_format})
        if not self.results:
            raise AssertionError("ScriptedModel ran out of scripted results")
        return self.results.pop(0)


def call(name: str, **arguments) -> ChatResult:
    return ChatResult("", [ToolCall(name=name, arguments=arguments)])


class FakeStore:
    def __init__(self, docs: list[Document] | None = None, distances: list[float] | None = None):
        self.docs = docs or []
        self.distances = distances or [0.0] * len(self.docs)
        self.queries: list[tuple[str, int]] = []
        self.added: list[Document] = []

    def similarity_search(self, query, k=4):
        self.queries.append((query, k))
        return self.docs[:k]

    def similarity_search_with_scores(self, query, k=4):
        self.queries.append((query, k))
        return list(zip(self.docs, self.distances))[:k]

    def add_documents(self, docs, batch_size=5000, key="source"):
        # Like ChromaStore: documents with the same `key` value replace the earlier ones.
        names = {d.metadata.get(key) for d in docs} - {None}
        self.added = [d for d in self.added if d.metadata.get(key) not in names] + list(docs)
        return len(docs)


class FakeDb:
    def __init__(self, rows=None, columns=None, error: Exception | None = None):
        self.rows = rows or []
        self.columns = columns if columns is not None else (list(self.rows[0]) if self.rows else [])
        self.error = error
        self.queries: list[tuple[str, int | None]] = []

    def query(self, sql, max_rows=None):
        self.queries.append((sql, max_rows))
        if self.error:
            raise self.error
        rows = self.rows if max_rows is None else self.rows[:max_rows]
        return QueryResult(self.columns, rows, max_rows is not None and len(self.rows) > max_rows)
