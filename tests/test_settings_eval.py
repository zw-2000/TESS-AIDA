"""eval-settings (plan 9, Acceptance): score the settings pipeline on a labelled question file."""
from dataclasses import replace
from pathlib import Path

import pytest

from docs_assistant import cli
from docs_assistant.container import Container
from docs_assistant.walkthroughs.evaluate import load_cases, run, scores, sweep

from test_settings_pipeline import LEVEL, LIMIT, USER, make, route, store
from test_walkthrough_cli import root  # noqa: F401 (fixture)

FIXTURES = Path(__file__).parent / "fixtures"


class ByQuestion:
    """FakeStore returns the same hits for every query; an eval needs hits per question."""

    def __init__(self, table):
        self.table = {q: store(*hits) for q, hits in table.items()}

    def similarity_search_with_scores(self, query, k=4):
        return self.table[query].similarity_search_with_scores(query, k)


# (question, expected, hits). The rows that reach the router get REPLIES in this order.
ROWS = [
    ("where is the alert level", LEVEL.id, [(LEVEL.id, 0.2)]),                   # correct
    ("change the alert setting", "clarify", [(LEVEL.id, 0.2), (LIMIT.id, 0.23)]),  # correct clarify, no model call
    ("alert limit", LIMIT.id, [(LIMIT.id, 0.3), (LEVEL.id, 0.4)]),              # wrong walkthrough served
    ("alerts in general", LIMIT.id, [(LIMIT.id, 0.3), (LEVEL.id, 0.31)]),       # asked: neither correct nor wrong
    ("add someone", USER.id, [(USER.id, 0.45)]),                                # correct
    ("what is the weather", "not_settings", [(LEVEL.id, 0.9)]),                 # correct, no model call
    ("print a report", "not_settings", [(USER.id, 0.35)]),                      # not_settings handled
    ("pick it for me", "clarify", [(LEVEL.id, 0.2)]),                           # served without asking: wrong
    ("something odd", "not_settings", [(USER.id, 0.55)]),                       # correct, no model call
]
REPLIES = [route("navigate", LEVEL.id), route("navigate", LEVEL.id), route("navigate", USER.id),
           route("navigate", USER.id), route("navigate", LEVEL.id)]


def deps_for(root, rows, *replies):
    return replace(make(root, [], *replies), store=ByQuestion({q: hits for q, _, hits in rows}))


@pytest.fixture
def evaluated(tmp_path):
    deps = deps_for(tmp_path, ROWS, *REPLIES)
    return deps, run(deps, [(q, e) for q, e, _ in ROWS])


def test_correct_is_the_right_walkthrough_or_an_expected_clarify(evaluated):
    _, results = evaluated
    assert [r.got for r in results][:4] == [LEVEL.id, "clarify", LEVEL.id, "clarify"]
    assert scores(results)["correct"] == (3, 6)  # settings questions only; "alerts in general" asked instead


def test_wrong_walkthrough_served_without_asking(evaluated):
    _, results = evaluated
    assert scores(results)["wrong"] == (2, 6)  # "alert limit", and "pick it for me" which should have asked


def test_not_settings_wrongly_handled(evaluated):
    _, results = evaluated
    assert scores(results)["not_settings_handled"] == (1, 3)


def test_each_row_keeps_its_best_distance_and_the_router_is_called_only_past_the_rules(evaluated):
    deps, results = evaluated
    assert [r.best for r in results] == [0.2, 0.2, 0.3, 0.3, 0.45, 0.9, 0.35, 0.2, 0.55]
    assert [r.routed for r in results] == [True, False, True, False, True, False, True, True, False]
    assert len(deps.router.calls) == 5


def test_sweep_rescores_the_distance_rules_without_model_calls(evaluated):
    deps, results = evaluated
    deps.router.results = []  # any further model call would now fail the test
    by = {(name, value): (s, unknown) for name, value, s, unknown in sweep(deps, results)}
    s, unknown = by[("SETTINGS_MAX_DISTANCE", 0.4)]
    assert (s["correct"], unknown) == ((2, 6), 0)  # "add someone" (0.45) is now rejected
    s, unknown = by[("SETTINGS_MAX_DISTANCE", 0.6)]
    assert unknown == 1 and s["not_settings_handled"] == (1, 2)  # "something odd" would need the router
    s, unknown = by[("SETTINGS_AMBIGUITY_MARGIN", 0.0)]
    assert unknown == 2 and s["correct"] == (2, 4)  # the two ambiguous rows would need the router


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


@pytest.mark.parametrize("name, text, error", [
    ("e.yaml", "", "non-empty list"),
    ("e.yaml", "question: q\nexpected: clarify\n", "non-empty list"),
    ("e.yaml", "- question: q\n", "entry 1"),
    ("e.yaml", "- [q, clarify]\n", "entry 1"),
    ("e.yaml", "- {question: q, expected: [", "not valid"),
    ("e.yaml", "- {question: q, expected: chnage-the-alert-level}\n", "chnage-the-alert-level"),
    ("e.jsonl", '{"question": "q", "expected": "clarify"}\n{"question": "q2"\n', "line 2"),
])
def test_bad_files_are_refused(tmp_path, name, text, error):
    with pytest.raises(ValueError, match=error):
        load_cases(write(tmp_path, name, text), {LEVEL.id})


def test_jsonl_and_yaml_load_the_same_cases(tmp_path):
    jsonl = '{"question": "where is the alert level", "expected": "change-the-alert-level"}\n\n' \
            '{"question": "what is the weather", "expected": "not_settings"}\n'
    cases = [("where is the alert level", LEVEL.id), ("what is the weather", "not_settings")]
    assert load_cases(write(tmp_path, "e.jsonl", jsonl), {LEVEL.id}) == cases
    assert load_cases(FIXTURES / "settings_eval_sample.yaml", {LEVEL.id})[0] == ("where do I change the alert level",
                                                                                  LEVEL.id)


def test_cli_prints_the_report_with_targets(root, monkeypatch, capsys):  # noqa: F811
    rows = [("where do I change the alert level", LEVEL.id, [(LEVEL.id, 0.2), (LIMIT.id, 0.4)]),
            ("change the alert setting", "clarify", [(LEVEL.id, 0.2), (LIMIT.id, 0.23)]),
            ("what is the weather", "not_settings", [])]
    deps = deps_for(root, rows, route("navigate", LIMIT.id))
    monkeypatch.setattr(Container, "settings_deps", lambda self: deps)
    assert cli.main(["eval-settings", str(FIXTURES / "settings_eval_sample.yaml"), "--sweep"]) == 0
    out = capsys.readouterr().out
    assert "Questions: 3 (2 settings, 1 not_settings)" in out
    assert "correct walkthrough or clarify: 1/2 = 50.0% (target >= 85%) FAIL" in out
    assert "wrong walkthrough served without asking: 1/2 = 50.0% (target <= 3%) FAIL" in out
    assert "not_settings wrongly handled: 0/1 = 0.0% (target <= 5%) PASS" in out
    assert "where do I change the alert level | expected change-the-alert-level | got change-the-alert-limit" \
           " | best 0.2" in out
    assert "  correctly not handled 1: no hits" in out and "  correct 1: 0.2 / 0.2 / 0.2" in out
    assert "SETTINGS_MAX_DISTANCE=0.4" in out and "SETTINGS_AMBIGUITY_MARGIN=0.1" in out
    bad = write(root, "bad.yaml", "- {question: q, expected: nope}\n")
    assert cli.main(["eval-settings", str(bad)]) == 1 and "nope" in capsys.readouterr().err
    assert cli.main(["eval-settings", str(root / "missing.yaml")]) == 1
