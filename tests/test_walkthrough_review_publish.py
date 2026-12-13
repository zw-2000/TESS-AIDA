"""Review (change summary, approve, reject) and publish (plan sections 4.3 and 3.3, check D4)."""
from pathlib import Path

import pytest

from docs_assistant.walkthroughs.labels import load_labels
from docs_assistant.walkthroughs.models import (GuideFile, Source, Step, Walkthrough, approved_path, draft_path,
                                                load_guide_file, save_guide_file)
from docs_assistant.walkthroughs.publish import publish
from docs_assistant.walkthroughs.review import approve, reject, summarize

from fakes import FakeStore

LABELS = load_labels(Path(__file__).parent / "fixtures" / "ui_labels_sample.yaml")
PATH = [Step(1, "Go to Admin Settings.", "Admin Settings", "nav.admin_settings", "menu", "/admin"),
        Step(2, "Select Alerts.", "Alerts", "admin.alerts", "menu", "/admin/alerts")]


def wt(wid, excerpt="e", steps=PATH, version="1.1", **kw):
    return Walkthrough(wid, f"Goal {wid}", Source(2, "2.1 Alert level", excerpt, version),
                       steps=[Step(**vars(s)) for s in steps], **kw)


def ok(wid, **kw):
    return wt(wid, status="approved", reviewed_by="Ann", reviewed_at="2026-12-20T03:00:00Z", **kw)


def write(root, where, *wts, version="1.1", file="example_guide.pdf"):
    gf = GuideFile({"file": file, "version": version, "sha256": "f"}, "2026-12-20T03:00:00Z",
                   {"model": "m", "prompt_version": "p"}, list(wts))
    path = (draft_path if where == "draft" else approved_path)(root, gf.guide)
    save_guide_file(path, gf)
    return path


def test_change_summary_against_approved(tmp_path):
    other_path = [PATH[0], Step(2, "Select Users.", "Users", "admin.users", "menu", "/admin/users")]
    write(tmp_path, "approved", ok("same", excerpt="e1"), ok("reworded", excerpt="old"),
          ok("new-path", excerpt="e2"), ok("gone"))
    draft = write(tmp_path, "draft", wt("same", excerpt="e1"), wt("reworded", excerpt="new"),
                  wt("new-path", excerpt="e2", steps=other_path), wt("fresh"),
                  wt("text-only", steps=[PATH[0], Step(2, "Click Remove user.", "unmapped")]),
                  wt("broken", steps=[], notes="extraction failed: the model reply did not match the schema"),
                  wt("bad", status="rejected", notes="not a settings task"))
    assert summarize(tmp_path, draft) == {
        "new": ["fresh", "text-only"], "changed": ["reworded", "new-path"], "unchanged": ["same"],
        "removed": ["gone"], "unmapped": ["text-only step 2"], "failed": ["broken"], "rejected": ["bad"],
        "approved": []}


def test_approve_needs_a_name(tmp_path):
    draft = write(tmp_path, "draft", wt("a"))
    before = draft.read_bytes()
    for name in ("", "  "):
        with pytest.raises(ValueError):
            approve(tmp_path, draft, "a", name, LABELS)
    assert draft.read_bytes() == before and not (tmp_path / "approved").exists()


def test_approve_copies_to_approved_and_records_the_decision(tmp_path):
    write(tmp_path, "approved", ok("old", version="1.0"), version="1.0")
    draft = write(tmp_path, "draft", wt("a"), wt("b"))
    approve(tmp_path, draft, "a", "Ann", LABELS)
    approve(tmp_path, draft, "a", "Bob", LABELS)  # again: replaces, does not duplicate
    approved = load_guide_file(approved_path(tmp_path, {"file": "example_guide.pdf"}))
    assert [(w.id, w.status, w.reviewed_by, w.source.guide_version) for w in approved.walkthroughs] == [
        ("old", "approved", "Ann", "1.0"), ("a", "approved", "Bob", "1.1")]
    assert approved.walkthroughs[1].reviewed_at
    assert summarize(tmp_path, draft)["approved"] == ["a"] and summarize(tmp_path, draft)["new"] == ["b"]


def test_reapproving_a_rebuilt_entry_keeps_the_reviewers_synonyms(tmp_path):
    write(tmp_path, "approved", ok("a", synonyms=["alert cutoff"], version="1.0"), version="1.0")
    draft = write(tmp_path, "draft", wt("a"))  # a rebuild: the model never writes synonyms
    approve(tmp_path, draft, "a", "Ann", LABELS)
    [w] = load_guide_file(approved_path(tmp_path, {"file": "example_guide.pdf"})).walkthroughs
    assert (w.synonyms, w.source.guide_version) == (["alert cutoff"], "1.1")


def test_summary_lists_a_hand_typed_status_instead_of_failing(tmp_path):
    draft = write(tmp_path, "draft", wt("a", status="aproved"))
    assert summarize(tmp_path, draft)["aproved"] == ["a"]


def test_approve_refuses_an_entry_that_fails_validation(tmp_path):
    draft = write(tmp_path, "draft", wt("broken", steps=[], notes="extraction failed"))
    with pytest.raises(ValueError):
        approve(tmp_path, draft, "broken", "Ann", LABELS)
    assert not (tmp_path / "approved").exists()


def test_reject_keeps_the_draft_with_a_note(tmp_path):
    draft = write(tmp_path, "draft", wt("a"))
    reject(draft, "a", "Ann", "wrong screen")
    w = load_guide_file(draft).walkthroughs[0]
    assert (w.status, w.reviewed_by, w.notes) == ("rejected", "Ann", "wrong screen")
    assert summarize(tmp_path, draft)["rejected"] == ["a"]


def test_only_approved_entries_are_published(tmp_path):
    write(tmp_path, "approved", ok("a", synonyms=["alert cutoff"], permission="ADMIN_VIEW"), wt("not-yet"))
    write(tmp_path, "draft", wt("draft-only"))
    store = FakeStore()
    assert publish(tmp_path, LABELS, store) == 1
    [doc] = store.added
    assert doc.page_content == "Goal a\nalert cutoff\nGo to Admin Settings.\nSelect Alerts."
    assert doc.metadata == {"id": "a", "guide_version": "1.1", "permission": "ADMIN_VIEW",
                            "has_unmapped": False, "source": "example_guide.pdf"}


def test_republish_replaces_the_previous_version(tmp_path):
    store = FakeStore()
    write(tmp_path, "approved", ok("a"), ok("b"))
    write(tmp_path, "approved", ok("x"), file="other_guide.pdf")
    publish(tmp_path, LABELS, store)
    write(tmp_path, "approved", ok("a", version="1.2"), version="1.2")
    publish(tmp_path, LABELS, store)
    assert sorted((d.metadata["id"], d.metadata["guide_version"]) for d in store.added) == [
        ("a", "1.2"), ("x", "1.1")]


def test_publish_refuses_a_marker_missing_from_the_label_file(tmp_path):
    gone = [PATH[0], Step(2, "Open Reports.", "Reports", "nav.reports", "menu", "/reports")]
    write(tmp_path, "approved", ok("a"), file="good_guide.pdf")
    write(tmp_path, "approved", ok("b", steps=gone))
    store = FakeStore()
    with pytest.raises(ValueError, match="nav.reports"):
        publish(tmp_path, LABELS, store)
    assert store.added == []
