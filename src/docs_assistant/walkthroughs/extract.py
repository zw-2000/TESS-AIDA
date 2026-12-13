"""Guide PDF -> draft walkthroughs (plan sections 4.1 and 4.2).

Code finds the navigation passages and fills markers; the model only turns a passage into
step texts and picks each step's label from a list code gives it.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

from ..llm import ChatModel
from ..prompts_settings import WALKTHROUGH_EXTRACT_SYSTEM, WALKTHROUGH_EXTRACT_VERSION
from .labels import Labels, norm
from .models import UNMAPPED, GuideFile, Source, Step, Walkthrough, draft_path, save_guide_file, utc_now

# shortcut: headings are numbered "2.1 Title" lines and steps "1." or "1)"; revisit once the real guide is seen (A1).
_HEADING = re.compile(r"\d+(?:\.\d+)+\s+\S")
_ITEM = re.compile(r"(\d+)[.)]\s+\S")
_CUE = re.compile(r"\b(?:go to|navigate to|click|select|path:)|\bopen the\b.*\btab\b|[>→]", re.I)


@dataclass
class Block:
    page: int
    section: str
    lines: list[str]
    first: int | None = None  # number of the first list item in the block, if it has a list
    last: int | None = None

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _blocks(pages: list[str]) -> list[Block]:
    """Paragraphs and numbered lists per page. pypdf gives one line per printed line and no blank
    lines, so a line continues the block when the line before it has no closing punctuation."""
    blocks: list[Block] = []
    section = ""
    for page_no, text in enumerate(pages, 1):
        cur: Block | None = None
        for line in filter(None, (raw.strip() for raw in text.splitlines())):
            if _HEADING.match(line):
                section, cur = line, None
                continue
            m = _ITEM.match(line)
            n = int(m.group(1)) if m else None
            if cur is None:
                joins = False
            elif n is None:
                joins = not cur.lines[-1].endswith((".", ":", "!", "?"))  # a wrapped line
            else:  # the next list item, or the first item after a lead-in ending in ":"
                joins = cur.last == n - 1 or (cur.last is None and cur.lines[-1].endswith(":"))
            if joins:
                cur.lines.append(line)
            else:
                cur = Block(page_no, section, [line])
                blocks.append(cur)
            if n is not None:
                cur.first, cur.last = cur.first or n, n
    return blocks


def find_passages(pages: list[str]) -> list[Block]:
    """Blocks with navigation cues, joined per heading. A list that restarts at 1 starts a new
    passage; one that continues the numbering (also on the next page) joins the current one."""
    passages: list[Block] = []
    for b in _blocks(pages):
        if b.first is None and not _CUE.search(b.text):
            continue
        p = passages[-1] if passages else None
        if p and p.section == b.section and not (b.first == 1 and p.first is not None):
            p.lines += b.lines
            p.first, p.last = p.first or b.first, b.last or p.last
        else:
            passages.append(Block(b.page, b.section, list(b.lines), b.first, b.last))
    return passages


def _labels_in(text: str, labels: Labels) -> list[str]:
    hay = norm(text)
    found: dict[str, str] = {}
    for entry in labels.by_marker.values():
        for t in entry.labels:
            if re.search(rf"(?<!\w){re.escape(norm(t))}(?!\w)", hay):
                found.setdefault(norm(t), t)
    return list(found.values())


def _schema(allowed: list[str]) -> dict:
    step = {"type": "object", "required": ["text", "ui_label"],
            "properties": {"text": {"type": "string"}, "ui_label": {"type": "string", "enum": allowed}}}
    return {"type": "object", "required": ["goal", "steps"],
            "properties": {"goal": {"type": "string"},
                           "steps": {"type": "array", "minItems": 2, "maxItems": 12, "items": step}}}


def _parse(content: str, allowed: list[str]) -> dict | None:
    """The model reply if it matches the schema, else None."""
    try:
        data = json.loads(content)
    except ValueError:
        return None
    ok = (isinstance(data, dict) and isinstance(data.get("goal"), str) and isinstance(data.get("steps"), list)
          and 2 <= len(data["steps"]) <= 12
          and all(isinstance(s, dict) and isinstance(s.get("text"), str) and s.get("ui_label") in allowed
                  for s in data["steps"]))
    return data if ok else None


def _steps(raw: list[dict], labels: Labels) -> tuple[list[Step], list[str]]:
    """Fill marker, kind and route from the label file. A label on several screens takes the one
    on the previous step's screen; if that does not settle it, the step is left unmapped."""
    steps: list[Step] = []
    notes: list[str] = []
    screen = None
    for s in raw:
        text = s["text"].strip()
        if not text:
            continue
        n = len(steps) + 1
        found = [] if s["ui_label"] == UNMAPPED else labels.candidates(s["ui_label"])
        if len(found) > 1:
            found = [e for e in found if e.screen == screen]
            if len(found) != 1:
                notes.append(f"step {n}: {s['ui_label']!r} is on more than one screen, set its marker by hand")
        entry = found[0] if len(found) == 1 else None
        screen = entry.screen if entry else None
        steps.append(Step(n, text, s["ui_label"], entry.marker, entry.kind, entry.route) if entry
                     else Step(n, text, UNMAPPED))
    return steps, notes


def _unique_id(goal: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-") or "walkthrough"
    wid, i = base, 2
    while wid in taken:
        wid, i = f"{base}-{i}", i + 1
    taken.add(wid)
    return wid


def _walkthrough(p: Block, version: str, labels: Labels, model: ChatModel, taken: set[str]) -> Walkthrough:
    source = Source(p.page, p.section, hashlib.sha256(p.text.encode()).hexdigest(), version)
    allowed = _labels_in(p.text, labels) + [UNMAPPED]
    content = model.chat([
        {"role": "system", "content": WALKTHROUGH_EXTRACT_SYSTEM},
        {"role": "user", "content": f"Section: {p.section}\nAllowed labels: {json.dumps(allowed)}\n\n"
                                    f"Passage:\n{p.text}"},
    ], response_format=_schema(allowed)).content
    data = _parse(content, allowed)
    if data is None:  # kept for the reviewer instead of lost
        return Walkthrough(_unique_id(p.section, taken), p.section, source, raw_text=p.text,
                           notes="extraction failed: the model reply did not match the schema")
    goal = data["goal"].strip() or p.section
    steps, notes = _steps(data["steps"], labels)
    first = labels.by_marker.get(steps[0].marker) if steps else None
    return Walkthrough(_unique_id(goal, taken), goal, source, permission=first.permission if first else None,
                       notes="; ".join(notes), steps=steps)


def build_walkthroughs(pdf: bytes, filename: str, version: str, labels: Labels, model: ChatModel,
                       model_name: str, root: str | Path) -> Path:
    """Write walkthroughs/drafts/<guide>-<version>.yaml and return its path."""
    from pypdf import PdfReader

    pages = [p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf)).pages]
    version, taken = str(version), set()
    gf = GuideFile({"file": filename, "version": version, "sha256": hashlib.sha256(pdf).hexdigest()}, utc_now(),
                   {"model": model_name, "prompt_version": WALKTHROUGH_EXTRACT_VERSION},
                   [_walkthrough(p, version, labels, model, taken) for p in find_passages(pages)])
    path = draft_path(root, gf.guide)
    save_guide_file(path, gf)
    return path
