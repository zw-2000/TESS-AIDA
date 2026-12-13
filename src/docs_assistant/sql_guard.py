"""Read-only SQL guard and row cap.

Ported from the "Validate Report Request" code node and strengthened:

* Comments are removed and string literals / quoted identifiers are masked before the
  keyword scan, so a value like ``'DELETE'`` or a column ``[Update]`` is not a false alarm,
  and a ``/* ... */`` or ``--`` comment cannot hide anything or dodge the row cap.
* More forbidden keywords (OPENROWSET, OPENQUERY, OPENDATASOURCE, BULK, DBCC, SHUTDOWN,
  KILL, BACKUP, RESTORE, RECONFIGURE, DENY, DECLARE, WAITFOR, USE).
* The guard is applied to every SQL tool (the chat agent's ``MSSQL_runSelectQuery`` had
  no code-level guard in n8n), and the row cap is also enforced when rows are fetched.

The database login should still be read-only (db_datareader); this guard is a second line.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field

# Keywords from the n8n node, then the extra ones.
N8N_FORBIDDEN = (
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "EXEC", "EXECUTE",
    "MERGE", "CREATE", "GRANT", "REVOKE", "INTO",
)
EXTRA_FORBIDDEN = (
    "OPENROWSET", "OPENQUERY", "OPENDATASOURCE", "BULK", "DBCC", "SHUTDOWN", "KILL",
    "BACKUP", "RESTORE", "RECONFIGURE", "DENY", "DECLARE", "WAITFOR", "USE",
)
FORBIDDEN = N8N_FORBIDDEN + EXTRA_FORBIDDEN
_FORBIDDEN_RE = re.compile(r"\b(" + "|".join(FORBIDDEN) + r")\b", re.ASCII)

MSG_MISSING_QUESTION = 'Missing "question" in request body.'
MSG_NO_SQL = "The agent did not return a SQL query."
MSG_ONLY_SELECT = "Only SELECT queries are allowed."
MSG_MULTI = "Multiple statements are not allowed."
MSG_FORBIDDEN = "Query contains a forbidden keyword."
MSG_UNTERMINATED = "Query has an unterminated string, identifier or comment."

EXCEL_KEYWORDS_RE = re.compile(
    r"\b(excel|xlsx|spreadsheet|csv|export|extract|download|raw data|list all|full list|dump)\b",
    re.IGNORECASE | re.ASCII,
)


class SqlGuardError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class _Scan:
    no_comments: str  # SQL with comments replaced by a space, literals intact
    masked: str  # comments removed AND literal/identifier contents blanked out
    unterminated: bool = False


def _scan(sql: str) -> _Scan:
    """Single pass over T-SQL: drop comments, mask literals and quoted identifiers."""
    out_plain: list[str] = []
    out_mask: list[str] = []
    i, n = 0, len(sql)
    unterminated = False
    while i < n:
        c = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if c == "-" and nxt == "-":  # line comment
            j = sql.find("\n", i)
            j = n if j == -1 else j
            out_plain.append(" ")
            out_mask.append(" ")
            i = j
        elif c == "/" and nxt == "*":  # block comment (T-SQL allows nesting)
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if depth:
                unterminated = True
            out_plain.append(" ")
            out_mask.append(" ")
            i = j
        elif c in "'[\"":
            close = {"'": "'", "[": "]", '"': '"'}[c]
            j = i + 1
            while True:
                k = sql.find(close, j)
                if k == -1:
                    unterminated = True
                    j = n
                    break
                if sql[k + 1 : k + 2] == close:  # doubled quote = escaped
                    j = k + 2
                    continue
                j = k + 1
                break
            token = sql[i:j]
            out_plain.append(token)
            out_mask.append(c + " " * max(len(token) - 2, 0) + (close if len(token) > 1 else ""))
            i = j
        else:
            out_plain.append(c)
            out_mask.append(c)
            i += 1
    return _Scan("".join(out_plain), "".join(out_mask), unterminated)


def strip_comments(sql: str) -> str:
    return _scan(sql).no_comments


def read_only_errors(sql: str) -> list[str]:
    """Errors for a single, read-only SELECT/WITH statement (empty list = allowed)."""
    scan = _scan(sql)
    errors: list[str] = []
    if scan.unterminated:
        errors.append(MSG_UNTERMINATED)
    masked = scan.masked.strip()
    masked = re.sub(r";\s*$", "", masked)
    upper = masked.upper()
    if not re.match(r"^(SELECT|WITH)\b", upper, re.ASCII):
        errors.append(MSG_ONLY_SELECT)
    if ";" in masked:
        errors.append(MSG_MULTI)
    if _FORBIDDEN_RE.search(upper):
        errors.append(MSG_FORBIDDEN)
    return errors


def clean_sql(sql: str) -> str:
    """Drop comments, surrounding whitespace and one trailing semicolon."""
    sql = strip_comments(sql).strip()
    return re.sub(r";\s*$", "", sql).strip()


def guard_select(sql: str) -> str:
    """Return the cleaned SQL, or raise SqlGuardError if it is not a single read-only SELECT."""
    if not sql or not sql.strip():
        raise SqlGuardError([MSG_NO_SQL])
    errors = read_only_errors(sql)
    if errors:
        raise SqlGuardError(errors)
    return clean_sql(sql)


_TOP_RE = re.compile(r"^SELECT\s+(DISTINCT\s+)?TOP\s*(?:\(\s*(\d+)\s*\)|(\d+)\s*)(\s*PERCENT\b)?(?![.+\-*/(])", re.IGNORECASE)
_ANY_TOP_RE = re.compile(r"^SELECT\s+(DISTINCT\s+|ALL\s+)?TOP\b", re.IGNORECASE)
_SELECT_RE = re.compile(r"^SELECT\s+(DISTINCT\s+)?", re.IGNORECASE)


def apply_row_cap(sql: str, max_rows: int) -> str:
    """Same rule as the n8n node: keep a smaller TOP n, otherwise put TOP <max_rows>.

    As in n8n, ``TOP n PERCENT``, non-literal TOP and WITH queries pass through unchanged; the fetch step
    (``Database.query(max_rows=...)``) caps those, which the n8n workflow did not.
    """
    if not sql or not re.match(r"^SELECT\b", sql, re.IGNORECASE):
        return sql
    m = _TOP_RE.match(sql)
    if m and m.group(4):  # TOP n PERCENT: leave alone, the fetch cap applies
        return sql
    if not m and _ANY_TOP_RE.match(sql):  # TOP (expr) / TOP @n: don't add a second TOP
        return sql
    if m:
        d = m.group(1) or ""
        return f"SELECT {d}TOP {min(int(m.group(2) or m.group(3)), max_rows)} " + sql[m.end():]
    m = _SELECT_RE.match(sql)
    d = m.group(1) or ""
    return f"SELECT {d}TOP {max_rows} " + sql[m.end():]


# ---------------------------------------------------------------------------
# "Validate Report Request"
# ---------------------------------------------------------------------------
@dataclass
class ReportRequest:
    valid: bool
    errors: list[str]
    question: str
    sql: str
    format: str
    title: str
    fileBase: str
    notes: str
    agentRaw: str | None = None
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        d = {
            "valid": self.valid,
            "errors": self.errors,
            "question": self.question,
            "sql": self.sql,
            "format": self.format,
            "title": self.title,
            "fileBase": self.fileBase,
            "notes": self.notes,
        }
        if self.agentRaw is not None:
            d["agentRaw"] = self.agentRaw
        return d


def _parse_agent_json(raw: str) -> dict:
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        return {}
    for candidate in (m.group(0), re.sub(r"[\r\n\t]+", " ", m.group(0))):
        try:
            parsed = json.loads(candidate)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            continue
    return {}


def _s(v) -> str:
    """JS String(v || '')."""
    if not v:
        return ""
    if v is True:
        return "true"
    return str(v)


def make_file_base(title: str, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    stamp = now.astimezone(dt.timezone.utc).strftime("%Y%m%d%H%M")
    base = re.sub(r"[^\w\- ]+", "", title, flags=re.ASCII).strip()
    base = re.sub(r"\s+", "_", base)[:60] or "iSEM_Report"
    return f"{base}_{stamp}"


def validate_report_request(
    agent_output: str | None,
    question: str | None,
    max_rows: int = 5000,
    now: dt.datetime | None = None,
) -> ReportRequest:
    raw = str(agent_output or "")
    question = str(question or "").strip()
    parsed = _parse_agent_json(raw)

    sql = _s(parsed.get("sql")).strip()
    if not sql:
        sm = re.search(r"```sql\s*([\s\S]*?)```", raw, re.IGNORECASE)
        if sm:
            sql = sm.group(1).strip()
    sql = clean_sql(sql) if sql else ""

    errors: list[str] = []
    if not question:
        errors.append(MSG_MISSING_QUESTION)
    if not sql:
        errors.append(MSG_NO_SQL)
    else:
        errors.extend(read_only_errors(sql))

    if sql:
        sql = apply_row_cap(sql, max_rows)

    fmt = _s(parsed.get("format")).lower().strip()
    if fmt in ("xlsx", "xls"):
        fmt = "excel"
    if fmt not in ("pdf", "excel"):
        fmt = "excel" if EXCEL_KEYWORDS_RE.search(question) else "pdf"

    title = (_s(parsed.get("title")) or question or "iSEM Report")[:80]
    return ReportRequest(
        valid=not errors,
        errors=errors,
        question=question,
        sql=sql,
        format=fmt,
        title=title,
        fileBase=make_file_base(title, now),
        notes=_s(parsed.get("notes")),
        agentRaw=raw[:2000] if errors else None,
    )
