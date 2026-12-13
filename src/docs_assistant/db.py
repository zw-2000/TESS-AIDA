"""Microsoft SQL Server access (the workflow's "Microsoft SQL" nodes), via pyodbc."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import Settings
from .jsonutil import normalize_row


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict]
    truncated: bool = False


class Database(Protocol):
    def query(self, sql: str, max_rows: int | None = None) -> QueryResult: ...


def build_connection_string(settings: Settings) -> str:
    settings.require("mssql_driver", "mssql_server", "mssql_database", "mssql_user", "mssql_password")
    return (
        f"DRIVER={{{settings.mssql_driver}}};"
        f"SERVER={settings.mssql_server},{settings.mssql_port};"
        f"DATABASE={settings.mssql_database};"
        f"UID={settings.mssql_user};PWD={{{settings.mssql_password.replace('}', '}}')}}};"
        f"Encrypt={settings.mssql_encrypt};TrustServerCertificate={settings.mssql_trust_server_certificate};"
        "ApplicationIntent=ReadOnly;"
    )


def _unique(names: list[str]) -> list[str]:
    """Rename repeated column names (a.Id, b.Id -> Id, Id_2) so a row dict keeps every column."""
    seen: dict[str, int] = {}
    out = []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    return out


class MsSqlDatabase:
    def __init__(self, settings: Settings, connect: Any = None) -> None:
        self.settings = settings
        self._connect = connect

    def _connection(self):
        if self._connect is not None:
            return self._connect()
        import pyodbc

        return pyodbc.connect(build_connection_string(self.settings), timeout=self.settings.mssql_timeout,
                              readonly=True)

    def query(self, sql: str, max_rows: int | None = None) -> QueryResult:
        conn = self._connection()
        try:
            try:
                conn.timeout = self.settings.mssql_timeout
            except Exception:
                pass
            cur = conn.cursor()
            cur.execute(sql)
            columns = _unique([c[0] for c in (cur.description or [])])
            if not columns:
                return QueryResult([], [])
            if max_rows is None:
                raw = cur.fetchall()
                truncated = False
            else:
                raw = cur.fetchmany(max_rows + 1)
                truncated = len(raw) > max_rows
                raw = raw[:max_rows]
            rows = [normalize_row(dict(zip(columns, r))) for r in raw]
            return QueryResult(columns, rows, truncated)
        finally:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.close()
