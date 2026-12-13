"""ui_labels.yaml: on-screen label text -> marker (plan section 3.2)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from .models import UiLabel

KINDS = ("menu", "page", "tab", "section", "button", "field", "list", "dialog")
_MARKER = re.compile(r"[a-z0-9_.]+")


def norm(text: str) -> str:
    return " ".join(text.split()).lower()


def check_labels(entries: list[UiLabel]) -> list[str]:
    errors: list[str] = []
    owner: dict[tuple, str] = {}  # (screen, label text) -> marker
    seen: set[str] = set()
    for e in entries:
        if e.marker in seen:
            errors.append(f"duplicate marker {e.marker}")
        seen.add(e.marker)
        if not isinstance(e.marker, str) or not _MARKER.fullmatch(e.marker):
            errors.append(f"{e.marker}: marker must match [a-z0-9_.]+")
        if e.kind not in KINDS:
            errors.append(f"{e.marker}: kind must be one of {', '.join(KINDS)}")
        if e.route and e.kind not in ("menu", "page"):
            errors.append(f"{e.marker}: route is only for menu and page entries")
        if not isinstance(e.labels, list) or not e.labels or not all(isinstance(t, str) for t in e.labels):
            errors.append(f"{e.marker}: labels must be a list of text")
            continue
        for t in e.labels:
            other = owner.setdefault((e.screen, norm(t)), e.marker)
            if other != e.marker:
                errors.append(f"label {t!r} points to {other} and {e.marker} on screen {e.screen}")
    return errors


class Labels:
    def __init__(self, entries: list[UiLabel]) -> None:
        errors = check_labels(entries)
        if errors:
            raise ValueError("ui_labels.yaml is invalid: " + "; ".join(errors))
        self.by_marker = {e.marker: e for e in entries}
        self._by_text: dict[str, list[UiLabel]] = {}
        for e in entries:
            for t in dict.fromkeys(map(norm, e.labels)):
                self._by_text.setdefault(t, []).append(e)

    def candidates(self, text: str) -> list[UiLabel]:
        """Entries with this label, case- and whitespace-insensitive. More than one means it repeats across screens."""
        return self._by_text.get(norm(text), [])


def load_labels(path: str | Path) -> Labels:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return Labels([UiLabel(**e) for e in data["labels"]])
