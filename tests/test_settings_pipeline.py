"""Answering a settings question (plan section 5): score rules, permission filter, routing, clarify."""
import hashlib
import json
import logging
from dataclasses import replace

from docs_assistant.memory import WindowMemory
from docs_assistant.pipelines.settings import SettingsDeps, assist
from docs_assistant.tools import answer_from_store
from docs_assistant.vectorstore import Document
from docs_assistant.walkthroughs.models import GuideFile, Source, Step, Walkthrough, approved_path, save_guide_file

from fakes import FakeStore, ScriptedModel

ADMIN = Step(1, "Go to Admin Settings.", "Admin Settings", "nav.admin_settings", "menu", "/admin")
ALERTS = Step(2, "Select Alerts.", "Alerts", "admin.alerts", "menu", "/admin/alerts")


def approved(wid, goal, *steps, page=2, section="2.1 Alert level"):
    return Walkthrough(wid, goal, Source(page, section, "e", "1.1"), status="approved", reviewed_by="Ann",
                       reviewed_at="2026-12-20T03:00:00Z", steps=list(steps))


LEVEL = approved("change-the-alert-level", "Change the alert level", ADMIN, ALERTS,
                 Step(3, "Edit Alert level, then click Save.", "Alert level", "admin.alerts.alert_level", "field"))
LIMIT = approved("change-the-alert-limit", "Change the alert limit", ADMIN, ALERTS,
                 Step(3, "Open the Limits tab.", "Limits tab", "admin.alerts.tab.limits", "tab"))
SAME_AS_LEVEL = approved("change-the-alert-level-2", "Change the Alert level", *LEVEL.steps)
USER = approved("add-a-user", "Add a user", ADMIN,
                Step(2, "Select Users.", "Users", "admin.users", "menu", "/admin/users"),
                Step(3, "Click Add user.", "unmapped"), page=3, section="2.2 Users")
ALL = (LEVEL, LIMIT, SAME_AS_LEVEL, USER)

LEVEL_TEXT = ("Change the alert level:\n1. Go to Admin Settings.\n2. Select Alerts.\n"
              "3. Edit Alert level, then click Save.\n\nFrom the User Guide 1.1, section 2.1 Alert level (page 2).")


def write_approved(root, *walkthroughs):
    gf = GuideFile({"file": "example_guide.pdf", "version": "1.1", "sha256": "f"}, "2026-12-20T03:00:00Z",
                   {"model": "m", "prompt_version": "p"}, list(walkthroughs))
    save_guide_file(approved_path(root, gf.guide), gf)


def store(*hits):
    """hits: (walkthrough id, distance) or (id, distance, permission), closest first."""
    docs = [Document("Click Delete everything.", {"id": h[0], "permission": (h[2:] or [None])[0]}) for h in hits]
    return FakeStore(docs, [h[1] for h in hits])


def route(intent, wid="none", clarify=(), **extra):
    return json.dumps({"intent": intent, "walkthrough_id": wid, "clarify_ids": list(clarify),
                       "needs_record": False, **extra})


def make(root, hits, *replies, explain=lambda q: "unused", memory=None):
    write_approved(root, *ALL)
    return SettingsDeps(store=store(*hits), router=ScriptedModel(*replies), memory=memory or WindowMemory(),
                        root=root, explain=explain, max_distance=0.5, margin=0.05)


def test_no_match_or_best_too_far_is_not_handled_without_a_model_call(tmp_path):
    # ScriptedModel() has no replies, so any routing call would fail the test.
    assert assist(make(tmp_path, []), "what is the weather") == {"handled": False}
    assert assist(make(tmp_path, [(LEVEL.id, 0.9)]), "print a report") == {"handled": False}
    # The closest hit is no longer approved (store not republished): the next one is judged on its own distance.
    assert assist(make(tmp_path, [("gone", 0.1), (LEVEL.id, 0.7)]), "alert") == {"handled": False}


def test_close_and_different_top_two_ask_which_without_a_model_call(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.20), (LIMIT.id, 0.23), (USER.id, 0.40)])
    assert assist(d, "change the alert setting") == {
        "handled": True, "kind": "clarify",
        "output": "Which one do you mean?\n1. Change the alert level\n2. Change the alert limit",
        "question": "Which one do you mean?",
        "options": [{"walkthroughId": LEVEL.id, "label": "Change the alert level"},
                    {"walkthroughId": LIMIT.id, "label": "Change the alert limit"}]}


def test_close_but_same_goal_and_path_is_not_ambiguous(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.20), (SAME_AS_LEVEL.id, 0.21)], route("navigate", LEVEL.id))
    assert assist(d, "change the alert level")["walkthrough"]["id"] == LEVEL.id


def test_permission_filter(tmp_path):
    hits = [(LEVEL.id, 0.2, "ADMIN_VIEW"), (USER.id, 0.4)]
    d = make(tmp_path, hits, route("navigate", USER.id))
    assert assist(d, "add someone", roles={"OTHER"})["walkthrough"]["id"] == USER.id
    assert d.router.calls[0]["response_format"]["properties"]["walkthrough_id"]["enum"] == [USER.id, "none"]
    for roles in ({"ADMIN_VIEW"}, None):  # None: filtering is off
        d = make(tmp_path, hits, route("navigate", LEVEL.id))
        assert assist(d, "alert level", roles=roles)["walkthrough"]["id"] == LEVEL.id
    assert assist(make(tmp_path, hits[:1]), "alert level", roles=set()) == {"handled": False}
    # The approved file decides: a permission a reviewer added counts before the store is republished.
    d = make(tmp_path, [(LEVEL.id, 0.2)])
    write_approved(tmp_path, replace(LEVEL, permission="ADMIN_VIEW"))
    assert assist(d, "alert level", roles={"OTHER"}) == {"handled": False}


def test_routing_call_can_only_return_retrieved_ids(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.2), (LIMIT.id, 0.4)], route("navigate", USER.id))
    assert assist(d, "add a user") == {"handled": False}  # USER is approved but was not retrieved
    props = d.router.calls[0]["response_format"]["properties"]
    assert props["walkthrough_id"]["enum"] == [LEVEL.id, LIMIT.id, "none"]
    assert props["clarify_ids"]["items"]["enum"] == [LEVEL.id, LIMIT.id] and props["clarify_ids"]["maxItems"] == 3
    assert props["intent"]["enum"] == ["navigate", "explain", "clarify", "not_settings"]


def test_reply_comes_from_the_stored_walkthrough_not_model_text(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.2), (USER.id, 0.4)],
             route("navigate", LEVEL.id, text="1. Click Delete everything."), route("navigate", USER.id))
    body = assist(d, "where do I change the alert level")
    assert body == {"handled": True, "kind": "walkthrough", "output": LEVEL_TEXT, "walkthrough": {
        "id": LEVEL.id, "goal": "Change the alert level", "guideVersion": "1.1",
        "source": {"section": "2.1 Alert level", "page": 2}, "overlayReady": True,
        "steps": [{"n": 1, "text": "Go to Admin Settings.", "marker": "nav.admin_settings", "kind": "menu",
                   "route": "/admin"},
                  {"n": 2, "text": "Select Alerts.", "marker": "admin.alerts", "kind": "menu",
                   "route": "/admin/alerts"},
                  {"n": 3, "text": "Edit Alert level, then click Save.", "marker": "admin.alerts.alert_level",
                   "kind": "field"}]}}
    sent = d.router.calls[0]["messages"][-1]["content"]
    assert "where do I change the alert level" in sent and LEVEL.id in sent and USER.id in sent
    user = assist(d, "add a user")["walkthrough"]  # a step without a marker: text only, no overlay
    assert user["overlayReady"] is False and user["steps"][2] == {"n": 3, "text": "Click Add user."}


def test_explain_adds_the_doc_answer_and_a_broad_goal_lists_options(tmp_path):
    qa = ScriptedModel("The alert level decides when an alert is raised.")
    explain = lambda q: answer_from_store(q, FakeStore([Document("Alert level: ...", {})]), qa, 6)  # noqa: E731
    d = make(tmp_path, [(LEVEL.id, 0.2), (LIMIT.id, 0.4)], route("explain", LEVEL.id),
             route("explain", clarify=[LIMIT.id, LEVEL.id]), explain=explain)
    body = assist(d, "what does the alert level do")
    assert body["output"] == "The alert level decides when an alert is raised.\n\n" + LEVEL_TEXT
    assert body["walkthrough"]["id"] == LEVEL.id and qa.calls[0]["messages"][-1]["content"] == (
        "what does the alert level do")
    broad = assist(d, "make alerts stricter")
    assert broad["kind"] == "clarify" and [o["walkthroughId"] for o in broad["options"]] == [LIMIT.id, LEVEL.id]


def test_clarify_answer_by_number_label_or_id_needs_no_model_call(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.20), (LIMIT.id, 0.23)])
    for answer, served in (("2", LIMIT.id), (" change the alert LEVEL ", LEVEL.id), (LIMIT.id, LIMIT.id)):
        assert assist(d, "change the alert setting", "s1")["kind"] == "clarify"
        body = assist(d, answer, "s1")
        assert body["kind"] == "walkthrough" and body["walkthrough"]["id"] == served
    assert d.router.calls == [] and len(d.store.queries) == 3  # the answers were not searched either
    assert "walkthrough" not in assist(d, "2", "other-session")  # nothing was offered to that session


def test_only_one_clarify_round(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.20), (LIMIT.id, 0.23), (USER.id, 0.45)])
    assert assist(d, "change the alert setting", "s1")["question"] == "Which one do you mean?"
    again = assist(d, "the alert one", "s1")  # not an option, and still ambiguous
    assert again["kind"] == "clarify" and again["question"] != "Which one do you mean?"
    assert [o["label"] for o in again["options"]] == [
        "Change the alert level (Admin Settings > Alerts > Alert level)",
        "Change the alert limit (Admin Settings > Alerts > Limits tab)",
        "Add a user (Admin Settings > Users)"]
    assert assist(d, "3", "s1")["walkthrough"]["id"] == USER.id
    assert d.router.calls == []


def test_not_settings_or_a_broken_router_reply_is_not_handled(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.2)], route("not_settings"), "Sure! Go to Admin Settings.",
             route("navigate"))
    for question in ("how many alerts are open", "alert level", "alert level"):
        assert assist(d, question) == {"handled": False}


def test_one_log_line_with_the_question_hash_not_its_text(tmp_path, caplog):
    d = make(tmp_path, [(LEVEL.id, 0.2)], route("navigate", LEVEL.id))
    question = "where is the alert level for client Acme"
    with caplog.at_level(logging.INFO, logger="docs_assistant.pipelines.settings"):
        assist(d, question, "s1")
    [record] = caplog.records
    line = record.getMessage()
    assert question not in line and "Acme" not in line
    assert hashlib.sha256(question.encode()).hexdigest() in line
    assert LEVEL.id in line and "navigate" in line and "0.2" in line


def test_typed_answer_is_checked_against_the_roles_of_the_answering_user(tmp_path):
    d = make(tmp_path, [(LEVEL.id, 0.20, "ADMIN_VIEW"), (LIMIT.id, 0.23)])
    write_approved(tmp_path, replace(LEVEL, permission="ADMIN_VIEW"), LIMIT, USER, SAME_AS_LEVEL)
    assert assist(d, "change the alert setting", "s1", {"ADMIN_VIEW"})["kind"] == "clarify"
    assert assist(d, "1", "s1", set()) == {"handled": False}  # same session id, but no ADMIN_VIEW role
