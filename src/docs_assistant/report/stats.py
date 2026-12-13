"""Port of the "Compute Report Stats" code node.

Profiles ALL returned rows so the LLM explains real numbers without seeing 5,000 rows.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .jsfmt import js_num_out, js_number, js_round2, js_string

_ID_WORDS = {"id", "no", "code", "number", "phone", "ref"}
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_DATE_STR = re.compile(r"^\d{4}-\d{2}-\d{2}")


def is_num(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        t = v.strip()
        return t != "" and js_number(v) == js_number(v) and not re.match(r"^0\d", t)
    return False


def to_number(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) else js_number(v)


def is_id_like(column: str) -> bool:
    return any(w.lower() in _ID_WORDS for w in _WORD.findall(column))


def is_date(v: Any) -> bool:
    return isinstance(v, (dt.date, dt.datetime)) or (isinstance(v, str) and bool(_DATE_STR.match(v)))


def _to_utc(v: Any) -> dt.datetime:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day, tzinfo=dt.timezone.utc)
    s = str(v)
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        d = dt.datetime.fromisoformat(s[:10])
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def column_stats(column: str, rows: list[dict]) -> dict:
    vals = [r.get(column) for r in rows]
    vals = [v for v in vals if v is not None and v != ""]
    nulls = len(rows) - len(vals)

    if vals and not is_id_like(column) and all(is_num(v) for v in vals):
        nums = [to_number(v) for v in vals]
        total = sum(nums)
        return {"column": column, "type": "numeric", "nonEmpty": len(vals), "nulls": nulls,
                "sum": js_num_out(js_round2(total)), "avg": js_num_out(js_round2(total / len(nums))),
                "min": js_num_out(min(nums)), "max": js_num_out(max(nums))}

    if vals and all(is_date(v) for v in vals):
        s = sorted(_to_utc(v).astimezone(dt.timezone.utc) for v in vals)
        return {"column": column, "type": "date", "nonEmpty": len(vals), "nulls": nulls,
                "earliest": s[0].date().isoformat(), "latest": s[-1].date().isoformat()}

    counts: dict[str, int] = {}
    for v in vals:
        k = js_string(v)
        counts[k] = counts.get(k, 0) + 1
    distinct = len(counts)
    out = {"column": column, "type": "text", "nonEmpty": len(vals), "nulls": nulls, "distinct": distinct}
    if distinct < len(vals):
        # JS sort is stable, so ties keep first-seen order, same as sorted() here.
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:5]
        out["top"] = [{"value": value[:60], "count": count} for value, count in top]
    return out


def compute_report_stats(meta: dict, rows: list[dict], columns: list[str] | None = None,
                         max_rows: int = 5000, sample_rows: int = 15, table_rows: int = 200) -> dict:
    rows = [r for r in rows if r]
    if not columns:
        columns = list(rows[0].keys()) if rows else []
    return {
        "question": meta.get("question", ""),
        "sql": meta.get("sql", ""),
        "title": meta.get("title", ""),
        "fileBase": meta.get("fileBase", ""),
        "rowCount": len(rows),
        "truncated": len(rows) >= max_rows,
        "columns": columns,
        "colStats": [column_stats(c, rows) for c in columns],
        "sample": rows[:sample_rows],
        "tableRows": rows[:table_rows],
    }
