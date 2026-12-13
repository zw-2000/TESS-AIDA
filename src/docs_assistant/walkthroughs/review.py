"""Review of draft walkthroughs: change summary against approved/, approve and reject (plan 4.3).

Approving copies the entry into approved/<guide>.yaml and records the decision in the draft too,
so the summary can tell "already approved" apart from "no longer in the guide".
"""
from __future__ import annotations

from pathlib import Path

from .labels import Labels
from .models import GuideFile, Walkthrough, approved_path, load_guide_file, save_guide_file, utc_now, validate

FAILED = "extraction failed"


def _path_key(w: Walkthrough) -> tuple:
    # Changed = the guide passage behind it changed, or the screens it walks through did.
    return w.source.excerpt_sha256, [s.marker for s in w.steps]


def summarize(root: str | Path, draft_file: str | Path) -> dict[str, list[str]]:
    draft = load_guide_file(draft_file)
    path = approved_path(root, draft.guide)
    old = {w.id: w for w in load_guide_file(path).walkthroughs} if path.exists() else {}
    out: dict[str, list[str]] = {k: [] for k in ("new", "changed", "unchanged", "removed", "unmapped",
                                                 "failed", "rejected", "approved")}
    for w in draft.walkthroughs:
        if w.status != "draft":
            out.setdefault(w.status, []).append(w.id)  # a hand-typed status shows up instead of crashing
            continue
        if w.notes.startswith(FAILED):
            out["failed"].append(w.id)
        elif w.id not in old:
            out["new"].append(w.id)
        else:
            out["unchanged" if _path_key(w) == _path_key(old[w.id]) else "changed"].append(w.id)
        out["unmapped"] += [f"{w.id} step {s.n}" for s in w.steps if not s.marker]
    out["removed"] = [i for i in old if i not in {w.id for w in draft.walkthroughs}]
    return out


def _decide(draft: GuideFile, wt_id: str, status: str, by: str) -> Walkthrough:
    if not by or not by.strip():
        raise ValueError(f"{status} needs the reviewer's name")
    w = next((w for w in draft.walkthroughs if w.id == wt_id), None)
    if w is None:
        raise ValueError(f"no walkthrough {wt_id!r} in this draft")
    w.status, w.reviewed_by, w.reviewed_at = status, by.strip(), utc_now()
    return w


def approve(root: str | Path, draft_file: str | Path, wt_id: str, by: str, labels: Labels) -> None:
    draft = load_guide_file(draft_file)
    w = _decide(draft, wt_id, "approved", by)
    errors = validate([w], labels.by_marker)
    if errors:
        raise ValueError("cannot approve: " + "; ".join(errors))
    path = approved_path(root, draft.guide)
    approved = load_guide_file(path) if path.exists() else GuideFile(draft.guide, draft.built_at, draft.builder, [])
    approved.guide, approved.built_at, approved.builder = draft.guide, draft.built_at, draft.builder
    prev = next((x for x in approved.walkthroughs if x.id == wt_id), None)
    if prev and not w.synonyms:  # only reviewers write synonyms, so a rebuilt draft has none
        w.synonyms = prev.synonyms
    approved.walkthroughs = [x for x in approved.walkthroughs if x.id != wt_id] + [w]
    save_guide_file(path, approved)  # approved first: a crash before the draft write is fixed by approving again
    save_guide_file(draft_file, draft)


def reject(draft_file: str | Path, wt_id: str, by: str, note: str = "") -> None:
    draft = load_guide_file(draft_file)
    w = _decide(draft, wt_id, "rejected", by)
    w.notes = "; ".join(filter(None, [w.notes, note]))
    save_guide_file(draft_file, draft)
