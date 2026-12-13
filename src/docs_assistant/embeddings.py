"""Ollama embeddings (the workflow's "Embeddings Ollama" nodes)."""
from __future__ import annotations

from typing import Any, Protocol


class Embeddings(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class OllamaEmbeddings:
    def __init__(self, model: str, host: str | None = None, batch_size: int = 64, client: Any = None,
                 timeout: float | None = None) -> None:
        self.model = model
        self.batch_size = batch_size
        if client is None:
            import ollama

            client = ollama.Client(host=host, timeout=timeout)  # the library default is no timeout at all
        self.client = client

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            resp = self.client.embed(model=self.model, input=texts[i : i + self.batch_size])
            out.extend(list(v) for v in resp["embeddings"])
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]
