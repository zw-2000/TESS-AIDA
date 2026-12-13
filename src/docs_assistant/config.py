"""Settings, read from environment variables (and config/.env if present).

Hosts, credentials, database names and model names come only from the environment.
Code defaults exist only for tuning values that were plain parameters in the workflow
(chunk sizes, topK, row caps).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def load_env_file(path: str | os.PathLike | None = None) -> None:
    """Load config/.env (or the given file) into os.environ without overriding real env vars."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    if path is None:
        path = os.environ.get("DOCS_ASSISTANT_ENV", Path(__file__).resolve().parents[2] / "config" / ".env")
    if Path(path).exists():
        load_dotenv(path, override=False)


def _get(env: dict, key: str, default: str | None = None) -> str | None:
    val = env.get(key)
    if val is None or val == "":
        return default
    return val


def _bool(val: str | None, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _opt_float(val: str | None) -> float | None:
    return None if val in (None, "") else float(val)


def _opt_int(val: str | None) -> int | None:
    return None if val in (None, "") else int(val)


@dataclass
class ModelRole:
    """One chat-model node of the workflow (provider + model + options)."""

    provider: str
    model: str
    temperature: float | None = None
    num_ctx: int | None = None


@dataclass
class Settings:
    # server
    host: str = "0.0.0.0"
    port: int = 8080
    api_key: str | None = None
    ask_webhook_path: str = "ask"
    report_webhook_path: str = "isem-report"

    # providers
    ollama_host: str | None = None
    ollama_timeout: float = 300.0  # seconds per Ollama call, so a stalled server cannot hold request threads forever
    anthropic_api_key: str | None = None
    anthropic_max_tokens: int = 4096

    # chroma
    chroma_host: str | None = None
    chroma_port: int = 8000
    chroma_ssl: bool = False
    chroma_auth_token: str | None = None
    doc_collection: str | None = None
    schema_collection: str | None = None
    walkthrough_collection: str | None = None

    # embeddings
    doc_embed_model: str | None = None
    schema_embed_model: str | None = None
    walkthrough_embed_model: str | None = None

    # settings walkthroughs (new, not part of the n8n port)
    ui_labels_path: str = "walkthroughs/ui_labels.yaml"
    walkthrough_dir: str = "walkthroughs"
    # Chroma L2 distance, lower is closer. Placeholder values, tuned with the evaluation file.
    settings_max_distance: float = 0.5
    settings_ambiguity_margin: float = 0.05
    settings_user_secret: str | None = None  # unset: no user signature, no permission filter (plan B2)

    # chat model roles
    roles: dict[str, ModelRole] = field(default_factory=dict)

    # mssql
    mssql_driver: str | None = None
    mssql_server: str | None = None
    mssql_port: int = 1433
    mssql_database: str | None = None
    mssql_user: str | None = None
    mssql_password: str | None = None
    mssql_encrypt: str = "yes"
    mssql_trust_server_certificate: str = "no"
    mssql_timeout: int = 60
    chat_sql_max_rows: int = 100

    # gotenberg
    gotenberg_url: str | None = None
    gotenberg_timeout: float = 120.0

    # workflow parameters
    doc_chunk_size: int = 1000  # n8n splitter default
    doc_chunk_overlap: int = 200
    schema_chunk_size: int = 5000
    schema_chunk_overlap: int = 500
    qa_top_k: int = 6  # "Vector DB Crawler" / "Answer questions with a vector store1"
    chat_tables_top_k: int = 4  # findRelevantTables (n8n default)
    report_tables_top_k: int = 8  # Report findRelevantTables
    memory_window: int = 5
    agent_max_iterations: int = 10
    report_max_rows: int = 5000
    report_sample_rows: int = 15
    report_table_rows: int = 200

    ROLE_NAMES = ("ASK_AGENT", "ASK_QA", "CHAT_AGENT", "CHAT_QA", "REPORT_AGENT", "EXPLANATION",
                  "WALKTHROUGH_EXTRACT", "SETTINGS_ROUTER")

    def role(self, name: str) -> ModelRole:
        try:
            return self.roles[name]
        except KeyError:
            raise RuntimeError(
                f"Model role {name} is not configured. Set {name}_PROVIDER and {name}_MODEL in config/.env."
            ) from None

    def require(self, *attrs: str) -> None:
        missing = [a for a in attrs if getattr(self, a) in (None, "")]
        if missing:
            raise RuntimeError("Missing settings: " + ", ".join(a.upper() for a in missing))

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        if env is None:
            load_env_file()
            env = dict(os.environ)
        roles: dict[str, ModelRole] = {}
        for name in cls.ROLE_NAMES:
            provider = _get(env, f"{name}_PROVIDER")
            model = _get(env, f"{name}_MODEL")
            if provider and model:
                roles[name] = ModelRole(
                    provider=provider.strip().lower(),
                    model=model,
                    temperature=_opt_float(_get(env, f"{name}_TEMPERATURE")),
                    num_ctx=_opt_int(_get(env, f"{name}_NUM_CTX")),
                )
        return cls(
            host=_get(env, "HOST", "0.0.0.0"),
            port=int(_get(env, "PORT", "8080")),
            api_key=_get(env, "API_KEY"),
            ask_webhook_path=_get(env, "ASK_WEBHOOK_PATH", "ask").strip("/"),
            report_webhook_path=_get(env, "REPORT_WEBHOOK_PATH", "isem-report").strip("/"),
            ollama_host=_get(env, "OLLAMA_HOST"),
            ollama_timeout=float(_get(env, "OLLAMA_TIMEOUT", "300")),
            anthropic_api_key=_get(env, "ANTHROPIC_API_KEY"),
            anthropic_max_tokens=int(_get(env, "ANTHROPIC_MAX_TOKENS", "4096")),
            chroma_host=_get(env, "CHROMA_HOST"),
            chroma_port=int(_get(env, "CHROMA_PORT", "8000")),
            chroma_ssl=_bool(_get(env, "CHROMA_SSL")),
            chroma_auth_token=_get(env, "CHROMA_AUTH_TOKEN"),
            doc_collection=_get(env, "DOC_COLLECTION"),
            schema_collection=_get(env, "SCHEMA_COLLECTION"),
            doc_embed_model=_get(env, "DOC_EMBED_MODEL"),
            schema_embed_model=_get(env, "SCHEMA_EMBED_MODEL"),
            walkthrough_collection=_get(env, "WALKTHROUGH_COLLECTION"),
            walkthrough_embed_model=_get(env, "WALKTHROUGH_EMBED_MODEL"),
            ui_labels_path=_get(env, "UI_LABELS_PATH", "walkthroughs/ui_labels.yaml"),
            walkthrough_dir=_get(env, "WALKTHROUGH_DIR", "walkthroughs"),
            settings_max_distance=float(_get(env, "SETTINGS_MAX_DISTANCE", "0.5")),
            settings_ambiguity_margin=float(_get(env, "SETTINGS_AMBIGUITY_MARGIN", "0.05")),
            settings_user_secret=_get(env, "SETTINGS_USER_SECRET"),
            roles=roles,
            mssql_driver=_get(env, "MSSQL_DRIVER"),
            mssql_server=_get(env, "MSSQL_SERVER"),
            mssql_port=int(_get(env, "MSSQL_PORT", "1433")),
            mssql_database=_get(env, "MSSQL_DATABASE"),
            mssql_user=_get(env, "MSSQL_USER"),
            mssql_password=_get(env, "MSSQL_PASSWORD"),
            mssql_encrypt=_get(env, "MSSQL_ENCRYPT", "yes"),
            mssql_trust_server_certificate=_get(env, "MSSQL_TRUST_SERVER_CERTIFICATE", "no"),
            mssql_timeout=int(_get(env, "MSSQL_TIMEOUT", "60")),
            chat_sql_max_rows=int(_get(env, "CHAT_SQL_MAX_ROWS", "100")),
            gotenberg_url=_get(env, "GOTENBERG_URL"),
            gotenberg_timeout=float(_get(env, "GOTENBERG_TIMEOUT", "120")),
            memory_window=int(_get(env, "MEMORY_WINDOW", "5")),
            agent_max_iterations=int(_get(env, "AGENT_MAX_ITERATIONS", "10")),
            report_max_rows=int(_get(env, "REPORT_MAX_ROWS", "5000")),
        )
