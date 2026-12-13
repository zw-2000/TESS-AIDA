"""Walkthrough files (drafts/ and approved/, one YAML file per guide) and their rules."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

UNMAPPED = "unmapped"
STATUSES = ("draft", "approved", "rejected")
_ID = re.compile(r"[a-z0-9.-]+")
_URL = re.compile(r"https?://|www\.", re.I)


@dataclass
class UiLabel:
    """One entry of ui_labels.yaml."""

    marker: str
    kind: str
    labels: list[str]
    route: str | None = None
    screen: str | None = None
    permission: str | None = None


@dataclass
class Source:
    page: int
    section: str
    excerpt_sha256: str
    guide_version: str  # per walkthrough: an approved file can hold entries approved from different builds


@dataclass
class Step:
    n: int
    text: str
    ui_label: str
    marker: str | None = None  # filled by code from ui_labels.yaml, never by the model
    kind: str | None = None
    route: str | None = None
    user_action: str | None = None


@dataclass
class Walkthrough:
    id: str
    goal: str
    source: Source
    synonyms: list[str] = field(default_factory=list)
    permission: str | None = None
    status: str = "draft"
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    notes: str = ""
    raw_text: str | None = None  # the guide passage, kept when extraction failed
    steps: list[Step] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> Walkthrough:
        return cls(**{**d, "source": Source(**d["source"]), "steps": [Step(**s) for s in d.get("steps") or []]})


@dataclass
class GuideFile:
    guide: dict  # {file, version, sha256}
    built_at: str
    builder: dict  # {model, prompt_version}
    walkthroughs: list[Walkthrough]


def load_guide_file(path: str | Path) -> GuideFile:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return GuideFile(**{**data, "walkthroughs": [Walkthrough.from_dict(w) for w in data.get("walkthroughs") or []]})


def load_approved(root: str | Path) -> dict[str, Walkthrough]:
    """Approved walkthroughs by id, across every file in approved/."""
    # shortcut: ids are taken as unique across guide files (the walkthroughId contract needs it); a clash keeps the last file's.
    return {w.id: w for path in sorted((Path(root) / "approved").glob("*.yaml"))
            for w in load_guide_file(path).walkthroughs if w.status == "approved"}


def save_guide_file(path: str | Path, gf: GuideFile) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(asdict(gf), sort_keys=False, allow_unicode=True), encoding="utf-8")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def draft_path(root: str | Path, guide: dict) -> Path:
    return Path(root) / "drafts" / f"{Path(guide['file']).stem}-{guide['version']}.yaml"


def approved_path(root: str | Path, guide: dict) -> Path:
    return Path(root) / "approved" / f"{Path(guide['file']).stem}.yaml"


def validate(walkthroughs: list[Walkthrough], markers: dict[str, UiLabel]) -> list[str]:
    """Plan 3.1 rules; ``markers`` is the current label file. Returns one message per problem."""
    errors: list[str] = []
    seen: set[str] = set()
    for w in walkthroughs:
        def err(msg: str) -> None:
            errors.append(f"{w.id}: {msg}")

        if w.id in seen:
            err("duplicate id")
        seen.add(w.id)
        if not _ID.fullmatch(w.id):
            err("id must match [a-z0-9.-]+")
        if w.status not in STATUSES:
            err(f"status must be one of {', '.join(STATUSES)}")
        if w.status == "approved" and not (w.reviewed_by and w.reviewed_at):
            err("approved needs reviewed_by and reviewed_at")
        if not 2 <= len(w.steps) <= 12:
            err("needs 2 to 12 steps")
        if [s.n for s in w.steps] != list(range(1, len(w.steps) + 1)):
            err("steps must be numbered 1 to n with no gaps")
        for s in w.steps:
            if len(s.text) >= 200:
                err(f"step {s.n}: text must be under 200 characters")
            if _URL.search(s.text):
                err(f"step {s.n}: text must not contain a URL")
            if s.ui_label == UNMAPPED and s.marker:
                err(f"step {s.n}: an unmapped step has no marker")
            entry = markers.get(s.marker) if s.marker else None
            if s.marker and entry is None:
                err(f"step {s.n}: marker {s.marker!r} is not in ui_labels.yaml")
            if (s.kind and s.kind != (entry and entry.kind)) or (s.route and s.route != (entry and entry.route)):
                err(f"step {s.n}: kind and route must be empty or as in ui_labels.yaml")
    return errors
