"""Chroma (self-hosted) vector store, embeddings computed by us like the n8n nodes do."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .embeddings import Embeddings


@dataclass
class Document:
    page_content: str
    metadata: dict

    def as_n8n(self) -> dict:
        return {"pageContent": self.page_content, "metadata": self.metadata}


def make_chroma_client(settings: Settings) -> Any:
    import chromadb

    settings.require("chroma_host")
    headers = {"Authorization": f"Bearer {settings.chroma_auth_token}"} if settings.chroma_auth_token else None
    return chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port,
                               ssl=settings.chroma_ssl, headers=headers)


def _clean_metadata(meta: dict) -> dict:
    """Chroma only stores str/int/float/bool values."""
    out = {}
    for k, v in meta.items():
        if v is None:
            continue
        out[k] = v if isinstance(v, (str, int, float, bool)) else str(v)
    return out


class ChromaStore:
    def __init__(self, client: Any, collection: str, embeddings: Embeddings) -> None:
        self.client = client
        self.collection_name = collection
        self.embeddings = embeddings
        self._collection = None

    @property
    def collection(self):
        if self._collection is None:
            self._collection = self.client.get_or_create_collection(name=self.collection_name,
                                                                    embedding_function=None)
        return self._collection

    def add_documents(self, docs: list[Document], batch_size: int = 5000, key: str = "source") -> int:
        """Embed and insert. Chunks of the same ``key`` value (file, table) replace the old ones,
        so re-uploading does not duplicate. New chunks go in first; leftovers of the old upload are deleted after."""
        # Embed everything first: if the embedder fails, the old chunks must still be there.
        vectors = self.embeddings.embed_documents([d.page_content for d in docs])
        names = sorted({d.metadata[key] for d in docs if d.metadata.get(key)})
        ids = [f"{d.metadata[key]}:{d.metadata['chunk']}" if d.metadata.get(key) and "chunk" in d.metadata
               else str(uuid.uuid4()) for d in docs]
        old = self.collection.get(where={key: {"$in": names}}, include=[])["ids"] if names else []
        added = 0
        for i in range(0, len(docs), batch_size):
            batch = docs[i : i + batch_size]
            self.collection.upsert(
                ids=ids[i : i + batch_size],
                embeddings=vectors[i : i + batch_size],
                documents=[d.page_content for d in batch],
                metadatas=[_clean_metadata(d.metadata) or {"source": "n8n-docs-assistant"} for d in batch],
            )
            added += len(batch)
        # Only now drop what the new upload no longer has: a failed upsert leaves the old chunks in place.
        stale = sorted(set(old) - set(ids))
        if stale:
            self.collection.delete(ids=stale)
        return added

    def similarity_search(self, query: str, k: int = 4) -> list[Document]:
        vector = self.embeddings.embed_query(query)
        res = self.collection.query(query_embeddings=[vector], n_results=k,
                                    include=["documents", "metadatas", "distances"])
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        return [Document(page_content=d or "", metadata=dict(m or {})) for d, m in zip(docs, metas)]

    def similarity_search_with_scores(self, query: str, k: int = 4) -> list[tuple[Document, float]]:
        """Like similarity_search, with Chroma's distance per document (lower is closer)."""
        vector = self.embeddings.embed_query(query)
        res = self.collection.query(query_embeddings=[vector], n_results=k,
                                    include=["documents", "metadatas", "distances"])
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        return [(Document(page_content=d or "", metadata=dict(m or {})), dist)
                for d, m, dist in zip(docs, metas, dists)]
