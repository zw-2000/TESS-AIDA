"""Settings question -> approved walkthrough (plan section 5). New, not part of the n8n port.

Retrieval, the permission filter, the distance rules and clarify answers need no model call. The one
routing call may only pick from the retrieved ids, and every reply is built from the approved
walkthrough file, never from model text.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..llm import ChatModel
from ..memory import WindowMemory
from ..prompts_settings import SETTINGS_ROUTER_SYSTEM, SETTINGS_ROUTER_VERSION
from ..vectorstore import ChromaStore
from ..walkthroughs.labels import norm
from ..walkthroughs.models import Walkthrough, load_approved
from . import settings_responses as reply

log = logging.getLogger(__name__)

INTENTS = ["navigate", "explain", "clarify", "not_settings"]


@dataclass
class SettingsDeps:
    store: ChromaStore  # the walkthrough collection
    router: ChatModel
    memory: WindowMemory
    root: str | Path  # WALKTHROUGH_DIR, holding approved/
    explain: Callable[[str], str]  # the doc Q&A answer (answer_from_store), for "what does this setting do"
    max_distance: float = 0.5  # Chroma L2 distance, lower is closer
    margin: float = 0.05
    top_k: int = 5


def assist(deps: SettingsDeps, question: str | None, session_id: str | None = None,
           roles: set[str] | None = None, choose: str | None = None) -> dict:
    """roles=None turns the permission filter off. choose: a walkthroughId picked from the last clarify."""
    start = time.monotonic()
    info: dict = {"request": uuid.uuid4().hex, "choose": choose, "model": getattr(deps.router, "model", None),
                  "prompt_version": SETTINGS_ROUTER_VERSION,
                  "question_sha256": hashlib.sha256(question.encode()).hexdigest() if question else None}
    body = _answer(deps, question or "", session_id, roles, choose, info)
    info.update(handled=body["handled"], kind=body.get("kind"), served=body.get("walkthrough", {}).get("id"),
                ms=round((time.monotonic() - start) * 1000))
    log.info("settings %s", json.dumps(info))  # plan 5.4: the question's hash, never its text
    return body


def _answer(deps: SettingsDeps, question: str, session_id, roles, choose, info: dict) -> dict:
    key = f"settings-clarify:{session_id}" if session_id else None
    history = deps.memory.history(key)
    offered = json.loads(history[-1]["content"]) if history else []  # [[id, label], ...] of the last clarify
    if choose is not None:
        if choose not in [i for i, _ in offered]:
            return reply.not_handled()  # only an option last offered to this session counts (plan 6.2)
        picked = choose
    else:
        picked = _named(question, offered)
    if key:
        deps.memory.clear(key)  # an offer is answered once; any other message starts over
    if picked:
        w = load_approved(deps.root).get(picked)
        return reply.walkthrough(w) if w and _visible(w.permission, roles) else reply.not_handled()
    return _route(deps, question, roles, key, bool(offered), info)


def _named(text: str, offered: list) -> str | None:
    """The option a typed answer names, by its number, id or label."""
    t = norm(text).rstrip(".")
    return next((wid for n, (wid, label) in enumerate(offered, 1) if t in (str(n), wid, norm(label))), None)


def _route(deps: SettingsDeps, question: str, roles, key, asked_before: bool, info: dict) -> dict:
    hits = [(d.metadata.get("id"), dist) for d, dist in deps.store.similarity_search_with_scores(question, k=deps.top_k)
            if _visible(d.metadata.get("permission"), roles)]
    info["retrieved"] = [[i, round(dist, 4)] for i, dist in hits]
    if not hits or hits[0][1] > deps.max_distance:
        return reply.not_handled()  # most chat messages end here: no file read, no model call
    # shortcut: parses approved/ per handled question (~1 s per 300 walkthroughs, pure-Python PyYAML); if that
    # shows in latency, load with yaml.CSafeLoader (measured ~9x faster) or cache by file mtime.
    approved = load_approved(deps.root)
    closest: dict[str, float] = {}
    for i, dist in hits:
        closest.setdefault(i, dist)
    # approved/ is the source of truth: the store can lag it, for an entry or for its permission.
    cands = [(approved[i], dist) for i, dist in closest.items()
             if i in approved and _visible(approved[i].permission, roles)]
    if not cands or cands[0][1] > deps.max_distance:
        return reply.not_handled()
    close = [w for w, dist in cands if dist - cands[0][1] <= deps.margin][:3]
    if len(close) > 1 and _path(close[0]) != _path(close[1]):
        info["intent"] = "ambiguous"
        return _clarify(deps, key, close, cands, asked_before)

    ws = [w for w, _ in cands]
    ids = [w.id for w in ws]
    listing = "\n".join(f"- {w.id}: {w.goal}" + (f" (also: {', '.join(w.synonyms)})" if w.synonyms else "")
                        for w in ws)
    content = deps.router.chat([{"role": "system", "content": SETTINGS_ROUTER_SYSTEM},
                                {"role": "user", "content": f"Question: {question}\n\nWalkthroughs:\n{listing}"}],
                               response_format=_schema(ids)).content
    data = _parse(content, ids)
    info.update(intent=data and data["intent"], needs_record=data and data.get("needs_record"))
    if data is None or data["intent"] == "not_settings":
        return reply.not_handled()
    by_id = dict(zip(ids, ws))
    options = [by_id[i] for i in dict.fromkeys(data["clarify_ids"])][:3]
    if data["intent"] == "clarify" or (data["intent"] == "explain" and len(options) > 1):
        return _clarify(deps, key, options if len(options) > 1 else ws[:3], cands, asked_before)
    w = by_id.get(data["walkthrough_id"])
    if w is None:  # "none"
        return reply.not_handled()
    return reply.walkthrough(w, deps.explain(question) if data["intent"] == "explain" else None)


def _visible(permission: str | None, roles: set[str] | None) -> bool:
    return roles is None or not permission or permission in roles


def _path(w: Walkthrough) -> tuple:
    # Two walkthroughs with the same goal through the same screens are one answer, not a choice.
    return norm(w.goal), [s.marker for s in w.steps]


def _schema(ids: list[str]) -> dict:
    return {"type": "object", "required": ["intent", "walkthrough_id", "clarify_ids", "needs_record"],
            "properties": {"intent": {"type": "string", "enum": INTENTS},
                           "walkthrough_id": {"type": "string", "enum": [*ids, "none"]},
                           "clarify_ids": {"type": "array", "maxItems": 3, "items": {"type": "string", "enum": ids}},
                           "needs_record": {"type": "boolean"}}}


def _parse(content: str, ids: list[str]) -> dict | None:
    """The router reply if it keeps to the schema, else None: neither provider strictly enforces it."""
    try:
        data = json.loads(content)
    except ValueError:
        return None
    ok = (isinstance(data, dict) and data.get("intent") in INTENTS and data.get("walkthrough_id") in [*ids, "none"]
          and isinstance(data.get("clarify_ids"), list) and all(i in ids for i in data["clarify_ids"]))
    return data if ok else None


def _clarify(deps: SettingsDeps, key, options: list[Walkthrough], cands: list, asked_before: bool) -> dict:
    """Ask which one once. If the message before already got that question, list up to 5 matches with
    their breadcrumbs instead of asking again (plan 5.2)."""
    if asked_before:
        question, opts = reply.PICK, [(w.id, reply.with_path(w)) for w, _ in cands[:5]]
    else:
        question, opts = reply.WHICH, [(w.id, w.goal) for w in options]
    deps.memory.save(key, "", json.dumps(opts))
    return reply.clarify(question, opts)
