"""Walkthrough and label file rules (plan sections 3.1 and 3.2)."""
from pathlib import Path

import pytest
import yaml

from docs_assistant.config import Settings
from docs_assistant.container import Container
from docs_assistant.walkthroughs.labels import load_labels
from docs_assistant.walkthroughs.models import (GuideFile, Source, Step, Walkthrough, load_guide_file,
                                                save_guide_file, validate)

LABELS = Path(__file__).parent / "fixtures" / "ui_labels_sample.yaml"


@pytest.fixture(scope="module")
def markers():
    return load_labels(LABELS).by_marker


def good() -> Walkthrough:
    return Walkthrough(
        id="change-the-alert-level", goal="Change the alert level", source=Source(2, "2.1 Alert level", "abc", "3.10"),
        steps=[Step(1, "Go to Admin Settings.", "Admin Settings", "nav.admin_settings", "menu", "/admin"),
               Step(2, "Select Alerts.", "Alerts", "admin.alerts", "menu", "/admin/alerts"),
               Step(3, "Edit Alert level, then click Save.", "Alert level", "admin.alerts.alert_level", "field")])


def test_good_walkthroughs_pass(markers):
    approved = good()
    approved.id, approved.status = "approved.one", "approved"
    approved.reviewed_by, approved.reviewed_at = "Ann", "2026-12-20T03:00:00Z"
    text_only = good()
    text_only.id = "text-only"
    text_only.steps[2] = Step(3, "Click Save.", "unmapped")  # unmapped: no marker, kind or route
    bare = good()
    bare.id = "bare"
    bare.steps[0].kind = bare.steps[0].route = None  # kind and route may be left empty
    assert validate([good(), approved, text_only, bare], markers) == []


def _set(attr, value, step=None):
    def mutate(w):
        setattr(w.steps[step] if step is not None else w, attr, value)
    return mutate


BAD = {
    "id with capitals and spaces": _set("id", "Alert Level"),
    "steps with a gap": _set("n", 3, step=1),
    "one step": lambda w: setattr(w, "steps", w.steps[:1]),
    "thirteen steps": lambda w: setattr(w, "steps", [Step(i, "Click Save.", "unmapped") for i in range(1, 14)]),
    "unknown marker": _set("marker", "nav.gone", step=0),
    "kind differs from label file": _set("kind", "tab", step=0),
    "route differs from label file": _set("route", "/elsewhere", step=0),
    "kind without a marker": lambda w: setattr(w, "steps", [Step(1, "a", "unmapped", kind="menu"), w.steps[1]]),
    "text of 200 characters": _set("text", "x" * 200, step=0),
    "text with a URL": _set("text", "Open https://example.test/admin.", step=0),
    "text with a www address": _set("text", "Open www.example.test.", step=0),
    "unmapped step with a marker": _set("ui_label", "unmapped", step=0),
    "unknown status": _set("status", "published"),
    "approved without reviewer": lambda w: w.__dict__.update(status="approved", reviewed_at="2026-12-20"),
    "approved without date": lambda w: w.__dict__.update(status="approved", reviewed_by="Ann"),
}


@pytest.mark.parametrize("mutate", BAD.values(), ids=BAD.keys())
def test_each_rule_rejects_a_bad_walkthrough(mutate, markers):
    w = good()
    mutate(w)
    assert validate([w], markers) != []


def test_ids_are_unique_within_a_file(markers):
    assert validate([good(), good()], markers) != []


def test_guide_file_round_trips_every_field(tmp_path):
    w = good()
    w.__dict__.update(synonyms=["alert cutoff"], permission="ADMIN_VIEW", status="rejected", reviewed_by="Ann",
                      reviewed_at="2026-12-20T03:00:00Z", notes="wrong page", raw_text="1. Go to ...")
    w.steps[2].user_action = "edit-then-save"
    gf = GuideFile({"file": "guide.pdf", "version": "3.10", "sha256": "f00"}, "2026-12-20T03:00:00Z",
                   {"model": "m", "prompt_version": "wt-extract-1"}, [w])
    save_guide_file(tmp_path / "d" / "guide-3.10.yaml", gf)
    assert load_guide_file(tmp_path / "d" / "guide-3.10.yaml") == gf


def test_label_lookup_ignores_case_and_spaces():
    labels = load_labels(LABELS)
    assert {e.marker for e in labels.candidates("  SAVE ")} == {"admin.alerts.save", "admin.users.save"}
    assert [e.marker for e in labels.candidates("limits   Tab")] == ["admin.alerts.tab.limits"]
    assert labels.candidates("Delete") == []


def _labels_with(tmp_path, change):
    data = yaml.safe_load(LABELS.read_text())
    change(data["labels"])
    path = tmp_path / "labels.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


BAD_LABELS = {
    "duplicate marker": lambda ls: ls.append(dict(ls[0], labels=["Other"])),
    "marker with capitals": lambda ls: ls[0].update(marker="Nav.Admin"),
    "same label, two markers, one screen": lambda ls: ls.append(
        {"marker": "admin.alerts.save2", "kind": "button", "labels": [" save "], "screen": "alerts"}),
    "unknown kind": lambda ls: ls[0].update(kind="link"),
    "route on a tab": lambda ls: ls[2].update(route="/admin/alerts/limits"),
    "label that is not text": lambda ls: ls[0].update(labels=[True]),
}


@pytest.mark.parametrize("change", BAD_LABELS.values(), ids=BAD_LABELS.keys())
def test_bad_label_file_is_refused(change, tmp_path):
    with pytest.raises(ValueError):
        load_labels(_labels_with(tmp_path, change))


def test_container_loads_labels_from_setting():
    labels = Container(Settings(ui_labels_path=str(LABELS))).ui_labels
    assert labels.by_marker["admin.alerts"].route == "/admin/alerts"
