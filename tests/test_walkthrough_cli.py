"""CLI commands for walkthroughs: build, review, publish and settings."""
import json
from pathlib import Path

import pytest

from docs_assistant import cli
from docs_assistant.container import Container
from docs_assistant.llm import ChatResult
from docs_assistant.walkthroughs.models import Step, load_guide_file

from fakes import FakeStore
from test_settings_pipeline import LEVEL, LEVEL_TEXT, make, route
from test_walkthrough_review_publish import PATH, ok, write, wt

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_ASSISTANT_ENV", str(tmp_path / "no.env"))  # keep a developer's config/.env out
    monkeypatch.setenv("WALKTHROUGH_DIR", str(tmp_path))
    monkeypatch.setenv("UI_LABELS_PATH", str(FIXTURES / "ui_labels_sample.yaml"))
    return tmp_path


class JunkModel:
    def chat(self, messages, tools=None, response_format=None):
        return ChatResult("not json")


def test_build_refuses_to_overwrite_a_draft_unless_forced(root, monkeypatch, capsys):
    draft = root / "drafts" / "example_guide-1.0.yaml"
    draft.parent.mkdir()
    draft.write_text("reviewed: keep me")
    pdf = root / "example_guide.pdf"
    pdf.write_bytes((FIXTURES / "guide_nav_sample.pdf").read_bytes())
    assert cli.main(["build-walkthroughs", str(pdf), "--version", "1.0"]) == 1
    assert draft.read_text() == "reviewed: keep me" and "--force" in capsys.readouterr().err
    monkeypatch.setenv("WALKTHROUGH_EXTRACT_PROVIDER", "ollama")
    monkeypatch.setenv("WALKTHROUGH_EXTRACT_MODEL", "m")
    monkeypatch.setattr(Container, "model", lambda self, role: JunkModel())
    assert cli.main(["build-walkthroughs", str(pdf), "--version", "1.0", "--force"]) == 0
    gf = load_guide_file(draft)
    assert gf.builder["model"] == "m" and gf.walkthroughs and all(w.notes.startswith("extraction failed")
                                                                 for w in gf.walkthroughs)


def summary(capsys):
    return json.loads(capsys.readouterr().out)


def test_review_summarizes_approves_and_rejects(root, capsys):
    write(root, "approved", ok("same", excerpt="e1"))
    draft = write(root, "draft", wt("same", excerpt="e1"), wt("fresh"), wt("bad"))
    assert cli.main(["review-walkthroughs"]) == 0
    assert summary(capsys)["unchanged"] == ["same"]
    assert cli.main(["review-walkthroughs", "--approve-unchanged"]) == 1  # no reviewer name
    assert cli.main(["review-walkthroughs", "--approve-unchanged", "--reject", "bad", "--by", "Ann"]) == 0
    out = summary(capsys)
    assert (out["approved"], out["rejected"], out["new"]) == (["same"], ["bad"], ["fresh"])
    assert cli.main(["review-walkthroughs", "--approve", "fresh", "--by", "Ann"]) == 0
    assert [w.id for w in load_guide_file(root / "approved" / "example_guide.yaml").walkthroughs] == [
        "same", "fresh"]
    write(root, "draft", wt("x"), version="1.2")  # two drafts: which one is meant must be said
    capsys.readouterr()
    assert cli.main(["review-walkthroughs"]) == 1 and "--draft" in capsys.readouterr().err
    assert cli.main(["review-walkthroughs", "--draft", str(draft)]) == 0


def test_publish_reports_the_count_or_refuses(root, monkeypatch, capsys):
    store = FakeStore()
    monkeypatch.setattr(Container, "walkthrough_store", store)
    write(root, "approved", ok("a"))
    assert cli.main(["publish-walkthroughs"]) == 0 and "1" in capsys.readouterr().out
    write(root, "approved", ok("b", steps=[PATH[0], Step(2, "Open Reports.", "Reports", "nav.reports")]),
          file="other_guide.pdf")
    assert cli.main(["publish-walkthroughs"]) == 1 and "nav.reports" in capsys.readouterr().err
    assert [d.metadata["id"] for d in store.added] == ["a"]


def test_settings_command_prints_the_walkthrough(root, monkeypatch, capsys):
    deps = make(root, [(LEVEL.id, 0.2)], route("navigate", LEVEL.id))
    monkeypatch.setattr(Container, "settings_deps", lambda self: deps)
    assert cli.main(["settings", "where is the alert level"]) == 0
    assert capsys.readouterr().out.strip() == LEVEL_TEXT
    deps = make(root, [])
    assert cli.main(["settings", "how many cases are open"]) == 0
    assert "not a settings question" in capsys.readouterr().out.lower()
