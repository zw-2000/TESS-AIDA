"""Small helpers that reproduce JavaScript formatting used by the n8n code nodes."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ..jsonutil import to_jsonable

_DEC_RE = re.compile(r"^[+-]?(\d+\.?\d*([eE][+-]?\d+)?|\.\d+([eE][+-]?\d+)?)$")


def js_number(s: str) -> float:
    """JavaScript Number(string). Returns NaN when JS would."""
    t = s.strip()
    if t == "":
        return 0.0
    if _DEC_RE.match(t):
        return float(t)
    if re.fullmatch(r"[+-]?Infinity", t):
        return float("-inf") if t.startswith("-") else float("inf")
    for prefix, base in (("0x", 16), ("0b", 2), ("0o", 8)):
        if t.lower().startswith(prefix):
            try:
                return float(int(t[2:], base))
            except ValueError:
                return float("nan")
    return float("nan")


def js_round2(n: float) -> float:
    """Math.round(n * 100) / 100"""
    return math.floor(n * 100 + 0.5) / 100


def js_num_out(x: float) -> int | float:
    """Numbers as JSON.stringify prints them (5 rather than 5.0)."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 2**53:
        return int(x)
    return x


def js_string(v: Any) -> str:
    """String(v) for the value types a SQL row can hold."""
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float):
        if v != v:
            return "NaN"
        if v.is_integer() and abs(v) < 1e21:
            return str(int(v))
        return repr(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return to_jsonable(v)
    if isinstance(v, (dict, list)):
        return json.dumps(to_jsonable(v), separators=(",", ":"), ensure_ascii=False)
    return str(v)


def locale_num(n: Any) -> str:
    """Number(n).toLocaleString('en-US'): thousands separators, at most 3 decimals."""
    try:
        x = float(n)
    except (TypeError, ValueError):
        x = js_number(str(n))
    if x != x:
        return "NaN"
    if x in (float("inf"), float("-inf")):
        return "∞" if x > 0 else "-∞"
    q = Decimal(repr(x)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    s = format(q, ",f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("-0",):
        s = "-0"
    return s
