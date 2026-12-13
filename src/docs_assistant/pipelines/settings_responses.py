"""Response bodies of POST /settings/assist (plan 6.1), built only from stored walkthroughs."""
from __future__ import annotations

from ..walkthroughs.models import UNMAPPED, Walkthrough

WHICH = "Which one do you mean?"
PICK = "These are the closest matches. Pick one:"


def not_handled() -> dict:
    """The caller sends the message to its usual chat route instead."""
    return {"handled": False}


def walkthrough(w: Walkthrough, intro: str | None = None) -> dict:
    text = "\n".join([f"{w.goal}:", *(f"{s.n}. {s.text}" for s in w.steps)]) + (
        f"\n\nFrom the User Guide {w.source.guide_version}, section {w.source.section} (page {w.source.page}).")
    steps = [{k: v for k, v in {"n": s.n, "text": s.text, "marker": s.marker, "kind": s.kind,
                                "route": s.route}.items() if v is not None} for s in w.steps]
    return {"handled": True, "kind": "walkthrough", "output": f"{intro}\n\n{text}" if intro else text,
            "walkthrough": {"id": w.id, "goal": w.goal, "guideVersion": w.source.guide_version,
                            "source": {"section": w.source.section, "page": w.source.page},
                            "overlayReady": all(s.marker for s in w.steps), "steps": steps}}


def with_path(w: Walkthrough) -> str:
    """The goal and its breadcrumb, from the step labels."""
    crumb = " > ".join(s.ui_label for s in w.steps if s.ui_label != UNMAPPED)
    return f"{w.goal} ({crumb})" if crumb else w.goal


def clarify(question: str, options: list[tuple[str, str]]) -> dict:
    """options: (walkthrough id, label). The numbers in output let a plain-text chat answer "2"."""
    return {"handled": True, "kind": "clarify",
            "output": "\n".join([question, *(f"{n}. {label}" for n, (_, label) in enumerate(options, 1))]),
            "question": question, "options": [{"walkthroughId": i, "label": label} for i, label in options]}
