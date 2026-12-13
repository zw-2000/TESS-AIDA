"""Response bodies of the Respond to Webhook / Encode Report File nodes."""
from __future__ import annotations

import base64
import re

from ..sql_guard import ReportRequest

SORRY = "Sorry, I could not generate that report. Please try rephrasing your request."


def _looks_like_internal(raw: str) -> bool:
    return bool(
        re.match(r"^\s*[{\[]", raw)
        or "```" in raw
        or re.search(r'"sql"\s*:', raw, re.IGNORECASE)
        or re.match(r"^Calling \w+ with input", raw, re.IGNORECASE)
        or re.search(r"sql_query", raw, re.IGNORECASE)
    )


def respond_invalid(req: ReportRequest) -> list[dict]:
    """"Respond Invalid Request"."""
    if req.notes:
        agent_raw = req.notes
    elif req.agentRaw and not _looks_like_internal(req.agentRaw):
        agent_raw = req.agentRaw
    else:
        agent_raw = SORRY
    return [{
        "valid": False, "errors": req.errors or [], "question": req.question or "", "sql": "",
        "format": req.format or "", "title": req.title or "", "fileBase": req.fileBase or "",
        "notes": req.notes or "", "agentRaw": agent_raw,
    }]


def respond_error(req: ReportRequest, message: str, prefix: str = "The report query failed: ") -> list[dict]:
    """"Respond Query Error" (also used when the file could not be built)."""
    return [{
        "valid": False, "errors": [prefix + (message or "unknown error")], "question": req.question or "",
        "sql": "", "format": req.format or "", "title": req.title or "", "fileBase": req.fileBase or "",
        "notes": "", "agentRaw": SORRY,
    }]


def encode_report_file(req: ReportRequest, content: bytes, mime: str) -> list[dict]:
    """"Encode Report File" + "Respond Report"."""
    if not content:
        raise ValueError("No report file was produced.")
    return [{
        "valid": True, "errors": [], "question": req.question or "", "sql": "", "format": req.format,
        "title": req.title or "", "fileBase": req.fileBase or "", "notes": req.notes or "",
        "agentRaw": req.notes or "Your report is ready.",
        "file": f"data:{mime};base64," + base64.b64encode(content).decode("ascii"),
    }]
