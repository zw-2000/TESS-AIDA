"""Builds the clients each pipeline needs, lazily, from Settings."""
from __future__ import annotations

from functools import cached_property

from .config import Settings
from .db import MsSqlDatabase
from .embeddings import OllamaEmbeddings
from .llm import ChatModel, make_chat_model
from .memory import WindowMemory
from .pipelines.report import ReportDeps
from .pipelines.settings import SettingsDeps
from .report.pdf import GotenbergRenderer
from .splitter import RecursiveCharacterTextSplitter
from .tools import answer_from_store
from .vectorstore import ChromaStore, make_chroma_client
from .walkthroughs.labels import Labels, load_labels


class Container:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._models: dict[str, ChatModel] = {}
        # Two separate memories, like the two memory nodes ("Cache" and "Simple Memory1").
        self.ask_memory = WindowMemory(settings.memory_window)
        self.chat_memory = WindowMemory(settings.memory_window)
        self.settings_memory = WindowMemory(1)  # the last clarify offer per session, apart from chat history

    def model(self, role: str) -> ChatModel:
        if role not in self._models:
            self._models[role] = make_chat_model(self.settings.role(role), self.settings)
        return self._models[role]

    @cached_property
    def chroma(self):
        return make_chroma_client(self.settings)

    @cached_property
    def doc_store(self) -> ChromaStore:
        s = self.settings
        s.require("doc_collection", "doc_embed_model")
        return ChromaStore(self.chroma, s.doc_collection, OllamaEmbeddings(s.doc_embed_model, s.ollama_host, timeout=s.ollama_timeout))

    @cached_property
    def schema_store(self) -> ChromaStore:
        s = self.settings
        s.require("schema_collection", "schema_embed_model")
        return ChromaStore(self.chroma, s.schema_collection, OllamaEmbeddings(s.schema_embed_model, s.ollama_host, timeout=s.ollama_timeout))

    @cached_property
    def walkthrough_store(self) -> ChromaStore:
        s = self.settings
        s.require("walkthrough_collection", "walkthrough_embed_model")
        return ChromaStore(self.chroma, s.walkthrough_collection,
                           OllamaEmbeddings(s.walkthrough_embed_model, s.ollama_host, timeout=s.ollama_timeout))

    @cached_property
    def ui_labels(self) -> Labels:
        return load_labels(self.settings.ui_labels_path)

    @cached_property
    def db(self) -> MsSqlDatabase:
        return MsSqlDatabase(self.settings)

    @cached_property
    def doc_splitter(self) -> RecursiveCharacterTextSplitter:
        return RecursiveCharacterTextSplitter(self.settings.doc_chunk_size, self.settings.doc_chunk_overlap)

    @cached_property
    def schema_splitter(self) -> RecursiveCharacterTextSplitter:
        return RecursiveCharacterTextSplitter(self.settings.schema_chunk_size, self.settings.schema_chunk_overlap)

    @cached_property
    def pdf_renderer(self) -> GotenbergRenderer:
        self.settings.require("gotenberg_url")
        return GotenbergRenderer(self.settings.gotenberg_url, self.settings.gotenberg_timeout)

    def report_deps(self) -> ReportDeps:
        s = self.settings
        return ReportDeps(
            agent_model=self.model("REPORT_AGENT"),
            explanation_model=self.model("EXPLANATION"),
            db=self.db,
            tables_store=self.schema_store,
            render_pdf=self.pdf_renderer,
            max_rows=s.report_max_rows,
            tables_top_k=s.report_tables_top_k,
            max_iterations=s.agent_max_iterations,
        )

    def settings_deps(self) -> SettingsDeps:
        s = self.settings
        return SettingsDeps(
            store=self.walkthrough_store,
            router=self.model("SETTINGS_ROUTER"),
            memory=self.settings_memory,
            root=s.walkthrough_dir,
            # Lazy: only "what does this setting do" questions need the doc store and the QA model.
            explain=lambda q: answer_from_store(q, self.doc_store, self.model("ASK_QA"), s.qa_top_k),
            max_distance=s.settings_max_distance,
            margin=s.settings_ambiguity_margin,
        )
