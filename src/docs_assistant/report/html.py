"""Port of the "Build Report HTML" code node."""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from ..jsonutil import to_jsonable
from .jsfmt import js_string, locale_num

ALLOWED_TAGS = ("h2", "h3", "p", "ul", "ol", "li", "strong", "em", "b", "i", "br")
_ALLOWED = "|".join(ALLOWED_TAGS)


def sanitize_explanation(text: str) -> str:
    """Clean the LLM's HTML fragment.

    Same steps as n8n (drop code fences, <script> blocks and every tag outside the allow-list),
    plus one more: attributes are removed from allowed tags, so the model cannot add styles,
    event handlers or URLs that the PDF renderer would load.
    """
    expl = str(text or "")
    expl = re.sub(r"```(html)?", "", expl, flags=re.IGNORECASE)
    expl = re.sub(r"<script[\s\S]*?</script>", "", expl, flags=re.IGNORECASE)
    expl = re.sub(rf"<(?!/?({_ALLOWED})\b)[^>]*>", "", expl, flags=re.IGNORECASE)
    expl = re.sub(rf"<(/?)({_ALLOWED})\b[^>]*>", lambda m: f"<{m.group(1)}{m.group(2).lower()}>", expl,
                  flags=re.IGNORECASE)
    return expl


def esc(v: Any) -> str:
    s = "" if v is None else (v if isinstance(v, str) else js_string(v))
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def cell(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        return json.dumps(to_jsonable(v), separators=(",", ":"), ensure_ascii=False)
    return v


def profile(s: dict) -> str:
    if s["type"] == "numeric":
        return (f"sum {locale_num(s['sum'])} · avg {locale_num(s['avg'])} · "
                f"min {locale_num(s['min'])} · max {locale_num(s['max'])}")
    if s["type"] == "date":
        return f"{s['earliest']} → {s['latest']}"
    out = f"{s['distinct']} distinct"
    if s.get("top"):
        out += " · most common: " + ", ".join(f"{t['value']} ({t['count']})" for t in s["top"])
    return out


CSS = """@page{size:A4 landscape;margin:14mm}
body{font-family:Arial,Helvetica,sans-serif;color:#1f2933;font-size:11px}
h1{font-size:20px;margin:0 0 4px;color:#0b3c5d}
h2{font-size:14px;color:#0b3c5d;border-bottom:1px solid #d9e2ec;padding-bottom:3px;margin-top:18px}
.meta{color:#52606d;font-size:10px;margin-bottom:10px}
.req{background:#f0f4f8;padding:8px 10px;border-left:3px solid #0b3c5d;margin:8px 0}
table{border-collapse:collapse;width:100%;margin-top:6px}
th,td{border:1px solid #d9e2ec;padding:4px 6px;text-align:left;vertical-align:top;word-break:break-word}
th{background:#0b3c5d;color:#fff;font-weight:600}
tr:nth-child(even) td{background:#f7f9fb}
thead{display:table-header-group} tr{page-break-inside:avoid}
code{font-family:Consolas,monospace;font-size:9px;white-space:pre-wrap}
"""


def build_report_html(d: dict, explanation_text: str, now: dt.datetime | None = None) -> str:
    expl = sanitize_explanation(explanation_text)
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    stat_rows = "".join(
        f"<tr><td>{esc(s['column'])}</td><td>{s['type']}</td><td>{s['nonEmpty']}</td>"
        f"<td>{s['nulls']}</td><td>{esc(profile(s))}</td></tr>"
        for s in d["colStats"]
    )
    head = "".join(f"<th>{esc(c)}</th>" for c in d["columns"])
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(cell(r.get(c)))}</td>" for c in d["columns"]) + "</tr>"
        for r in d["tableRows"]
    )
    generated = now.strftime("%Y-%m-%d %H:%M") + " UTC"
    data_heading = (
        f"Data (first {len(d['tableRows'])} of {locale_num(d['rowCount'])} rows; ask for an Excel export for the full set)"
        if d["rowCount"] > len(d["tableRows"]) else "Data"
    )
    capped = f" (capped at {locale_num(d['rowCount'])})" if d["truncated"] else ""
    data_block = (f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
                  if d["rowCount"] else "<p>No matching records were found.</p>")
    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{esc(d["title"])}</title><style>\n'
        f"{CSS}</style></head><body>\n"
        f"<h1>{esc(d['title'])}</h1>\n"
        f'<div class="meta">iSEM.ai report · generated {generated} · {locale_num(d["rowCount"])} row(s){capped}</div>\n'
        f'<div class="req"><strong>Request:</strong> {esc(d["question"])}</div>\n'
        f"{expl or '<p>No explanation was generated.</p>'}\n"
        f"<h2>Column Overview</h2>\n"
        f"<table><thead><tr><th>Column</th><th>Type</th><th>Non-empty</th><th>Empty</th><th>Profile</th></tr></thead>"
        f"<tbody>{stat_rows}</tbody></table>\n"
        f"<h2>{data_heading}</h2>\n"
        f"{data_block}\n"
        f"<h2>Query</h2><code>{esc(d['sql'])}</code>\n"
        f"</body></html>"
    )
