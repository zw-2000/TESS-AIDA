"""Building draft walkthroughs from a guide PDF (plan sections 4.1 and 4.2)."""
import json
from pathlib import Path

from docs_assistant.walkthroughs.extract import build_walkthroughs
from docs_assistant.walkthroughs.labels import load_labels
from docs_assistant.walkthroughs.models import load_guide_file, validate

from fakes import ScriptedModel

FIXTURES = Path(__file__).parent / "fixtures"
PDF = (FIXTURES / "guide_nav_sample.pdf").read_bytes()
LABELS = load_labels(FIXTURES / "ui_labels_sample.yaml")


def reply(goal, *steps):
    return json.dumps({"goal": goal, "steps": [{"text": t, "ui_label": label} for t, label in steps]})


ALERT = reply("Change the alert level", ("Go to Admin Settings.", "Admin Settings"), ("Select Alerts.", "Alerts"),
              ("Open the Limits tab.", "Limits tab"), ("Edit Alert level.", "Alert level"), ("Click Save.", "Save"))
ADD_USER = reply("Add a user", ("Go to Admin Settings.", "Admin Settings"), ("Select Users.", "Users"),
                 ("Click Add user.", "Add user"), ("Enter the name, then click Save.", "Save"))
REMOVE_USER = reply("Remove a user", ("Select the user in the Users list.", "Users"),
                    ("Click Remove user.", "unmapped"))


def build(tmp_path, *replies):
    model = ScriptedModel(*replies)
    path = build_walkthroughs(PDF, "example_guide.pdf", "1.0", LABELS, model, "test-model", tmp_path)
    assert path == tmp_path / "drafts" / "example_guide-1.0.yaml"
    return load_guide_file(path), model


def passage(model, i):
    return model.calls[i]["messages"][-1]["content"]


def test_passages_one_per_procedure_with_lists_joined_across_pages(tmp_path):
    gf, model = build(tmp_path, ALERT, ADD_USER, REMOVE_USER)
    assert [(w.source.page, w.source.section) for w in gf.walkthroughs] == [
        (2, "2.1 Alert level"), (3, "2.2 Users"), (3, "2.2 Users")]  # page 1 has no navigation
    first = passage(model, 0)
    assert "2. Select Alerts.\n3. Open the Limits tab." in first  # split over pages 2 and 3
    assert "applies to new events" not in first and "page 3" not in first
    assert "Path: Admin Settings > Users" in passage(model, 1)
    assert "then\nclick Save to create the account." in passage(model, 1)  # wrapped step kept whole
    assert "To remove a user:\n1. Select the user" in passage(model, 2)
    assert gf.guide["version"] == "1.0" and gf.builder["model"] == "test-model"
    assert {w.source.guide_version for w in gf.walkthroughs} == {"1.0"}


def test_schema_is_passed_in_response_format(tmp_path):
    _, model = build(tmp_path, ALERT, ADD_USER, REMOVE_USER)
    steps = model.calls[0]["response_format"]["properties"]["steps"]
    assert (steps["minItems"], steps["maxItems"]) == (2, 12)
    # Only labels named in the passage are offered, "Save" once although it is on two screens.
    assert sorted(steps["items"]["properties"]["ui_label"]["enum"]) == [
        "Admin Settings", "Alert level", "Alerts", "Limits", "Limits tab", "Save", "unmapped"]


def test_markers_kind_route_and_permission_come_from_the_label_file(tmp_path):
    alert = json.loads(ALERT)
    alert["steps"][0].update(marker="nav.gone", route="/elsewhere")  # anything the model adds is ignored
    gf, _ = build(tmp_path, json.dumps(alert), ADD_USER, REMOVE_USER)
    alert = gf.walkthroughs[0]
    assert [(s.marker, s.kind, s.route) for s in alert.steps] == [
        ("nav.admin_settings", "menu", "/admin"), ("admin.alerts", "menu", "/admin/alerts"),
        ("admin.alerts.tab.limits", "tab", None), ("admin.alerts.alert_level", "field", None),
        ("admin.alerts.save", "button", None)]
    assert alert.permission == "ADMIN_VIEW" and alert.status == "draft"
    assert gf.walkthroughs[2].steps[1].marker is None  # the model said "unmapped"
    assert validate(gf.walkthroughs, LABELS.by_marker) == []


def test_repeated_label_is_resolved_by_the_previous_steps_screen(tmp_path):
    save_first = reply("Add a user", ("Click Save.", "Save"), ("Click Add user.", "Add user"), ("Click Save.", "Save"))
    gf, _ = build(tmp_path, ALERT, save_first, REMOVE_USER)
    assert gf.walkthroughs[0].steps[-1].marker == "admin.alerts.save"
    users = gf.walkthroughs[1]
    assert users.steps[2].marker == "admin.users.save"
    # No previous step, so no screen to tell the two "Save" buttons apart.
    assert (users.steps[0].ui_label, users.steps[0].marker) == ("unmapped", None)
    assert "Save" in users.notes


def test_ids_come_from_the_goal_and_stay_unique_and_empty_steps_are_dropped(tmp_path):
    with_blank = reply("Add a user", ("Select Users.", "Users"), (" ", "unmapped"), ("Click Remove user.", "unmapped"))
    gf, _ = build(tmp_path, ALERT, ADD_USER, with_blank)
    assert [w.id for w in gf.walkthroughs] == ["change-the-alert-level", "add-a-user", "add-a-user-2"]
    assert [(s.n, s.text) for s in gf.walkthroughs[2].steps] == [(1, "Select Users."), (2, "Click Remove user.")]


def test_invalid_model_reply_becomes_a_flagged_draft(tmp_path):
    not_json = "Sure! Here are the steps: 1. Go to Admin Settings"
    label_not_offered = reply("Add a user", ("Open the Limits tab.", "Limits tab"), ("Click Save.", "Save"))
    one_step = reply("Remove a user", ("Click Remove user.", "unmapped"))
    gf, model = build(tmp_path, not_json, label_not_offered, one_step)
    assert len(gf.walkthroughs) == 3
    for i, w in enumerate(gf.walkthroughs):
        assert (w.status, w.steps) == ("draft", [])
        assert w.notes.startswith("extraction failed")
        assert w.raw_text and w.raw_text in passage(model, i)
