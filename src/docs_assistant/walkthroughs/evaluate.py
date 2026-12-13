"""eval-settings (plan 9, Acceptance): score the settings pipeline on a labelled question file.

Each question runs through the same assist() as POST /settings/assist, with no session history and the
permission filter off. Correct means the served walkthrough id, or a clarify, equals `expected`.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from ..pipelines.settings import SettingsDeps, assist

CLARIFY, NOT_SETTINGS = "clarify", "not_settings"
# name: (label, comparison, target) from plan 9; the first is a starting bar to set with the team.
TARGETS = {"correct": ("correct walkthrough or clarify", ">=", 0.85),
           "wrong": ("wrong walkthrough served without asking", "<=", 0.03),
           "not_settings_handled": ("not_settings wrongly handled", "<=", 0.05)}


@dataclass
class Result:
    question: str
    expected: str
    got: str  # a walkthrough id, CLARIFY or NOT_SETTINGS
    hits: list  # the store's (Document, distance) pairs, closest first
    routed: bool  # the routing model was called
    options: list[str]  # walkthrough ids offered by a clarify

    @property
    def best(self) -> float | None:
        return self.hits[0][1] if self.hits else None


def load_cases(path: Path, known_ids) -> list[tuple[str, str]]:
    """(question, expected) pairs from a YAML list or JSONL file; ValueError on anything else."""
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix == ".jsonl":
        rows = []
        for n, line in enumerate(text.splitlines(), 1):
            try:
                rows += [json.loads(line)] if line.strip() else []
            except ValueError as exc:
                raise ValueError(f"{path} line {n}: not valid JSON: {exc}") from None
    else:
        try:
            rows = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ValueError(f"{path}: not valid YAML: {exc}") from None
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{path}: expected a non-empty list of {{question, expected}} entries")
    cases = []
    for n, row in enumerate(rows, 1):
        if not (isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip()
                                              for k in ("question", "expected"))):
            raise ValueError(f"{path} entry {n}: needs a non-empty question and expected")
        cases.append((row["question"], row["expected"].strip()))
    unknown = sorted({e for _, e in cases} - set(known_ids) - {CLARIFY, NOT_SETTINGS})
    if unknown:  # a typo would otherwise count as a wrong answer
        raise ValueError(f"{path}: expected ids not in approved/: {', '.join(unknown)}")
    return cases


class _Spy:
    """Delegates to the real store or model and remembers what it did."""

    def __init__(self, inner):
        self.inner, self.hits, self.called = inner, [], False

    def similarity_search_with_scores(self, query, k=4):
        self.hits = self.inner.similarity_search_with_scores(query, k)
        return self.hits

    def chat(self, *args, **kwargs):
        self.called = True
        return self.inner.chat(*args, **kwargs)


def run(deps: SettingsDeps, cases: list[tuple[str, str]]) -> list[Result]:
    results = []
    for question, expected in cases:
        store, router = _Spy(deps.store), _Spy(deps.router)
        # explain only adds the doc Q&A text in front of the steps; skipping it saves a model call per row.
        body = assist(replace(deps, store=store, router=router, explain=lambda q: ""), question)
        results.append(Result(question, expected, _outcome(body), store.hits, router.called,
                              [o["walkthroughId"] for o in body.get("options", [])]))
    return results


def _outcome(body: dict) -> str:
    if not body["handled"]:
        return NOT_SETTINGS
    return CLARIFY if body["kind"] == "clarify" else body["walkthrough"]["id"]


def scores(results: list[Result], outcomes: list[str | None] | None = None) -> dict[str, tuple[int, int]]:
    """(count, of) per target. outcomes overrides each result's got; None there skips the row."""
    pairs = [(r.expected, g) for r, g in zip(results, outcomes or [r.got for r in results]) if g is not None]
    settings = [(e, g) for e, g in pairs if e != NOT_SETTINGS]
    others = [g for e, g in pairs if e == NOT_SETTINGS]
    return {"correct": (sum(g == e for e, g in settings), len(settings)),
            "wrong": (sum(g not in (e, CLARIFY, NOT_SETTINGS) for e, g in settings), len(settings)),
            "not_settings_handled": (sum(g != NOT_SETTINGS for g in others), len(others))}


class _NeedsModel(Exception):
    pass


class _Replay:
    """Stands in for both the store (the recorded hits) and the router (which it refuses)."""

    def __init__(self, hits):
        self.hits = hits

    def similarity_search_with_scores(self, query, k=4):
        return self.hits[:k]

    def chat(self, *args, **kwargs):
        raise _NeedsModel


def sweep(deps: SettingsDeps, results: list[Result]) -> list[tuple[str, float, dict, int]]:
    """Scores with one limit changed at a time, replaying the recorded hits through assist() with no
    model. A row that now needs the router reuses its outcome if it was routed (the router sees the
    same candidates either way), else it is unknown. Returns (setting, value, scores, unknown count)."""
    d, m = deps.max_distance, deps.margin
    out = []
    for field, name, values in [("max_distance", "SETTINGS_MAX_DISTANCE", [d - 0.1, d - 0.05, d + 0.05, d + 0.1]),
                                ("margin", "SETTINGS_AMBIGUITY_MARGIN", [0, m / 2, m * 2])]:
        for value in (round(v, 4) for v in values):
            outcomes = []
            for r in results:
                replay = _Replay(r.hits)
                try:
                    body = assist(replace(deps, store=replay, router=replay, **{field: value}), r.question)
                    outcomes.append(_outcome(body))
                except _NeedsModel:
                    outcomes.append(r.got if r.routed else None)
            out.append((name, value, scores(results, outcomes), outcomes.count(None)))
    return out


def _rate(count: int, of: int) -> str:
    return f"{count}/{of} = {count / of:.1%}" if of else "0/0 = n/a"


def report(deps: SettingsDeps, results: list[Result], swept: list | None = None) -> str:
    n_other = sum(r.expected == NOT_SETTINGS for r in results)
    lines = [f"Questions: {len(results)} ({len(results) - n_other} settings, {n_other} not_settings); "
             f"SETTINGS_MAX_DISTANCE={deps.max_distance}, SETTINGS_AMBIGUITY_MARGIN={deps.margin}"]
    for key, (count, of) in scores(results).items():
        label, op, target = TARGETS[key]
        ok = of and (count / of >= target if op == ">=" else count / of <= target)
        lines.append(f"{label}: {_rate(count, of)} (target {op} {target:.0%}) "
                     f"{'PASS' if ok else 'FAIL' if of else 'NO DATA'}")
    lines.append("\nBest distance by outcome (count: min / median / max):")
    by_class: dict[str, list] = {}
    for r in results:
        by_class.setdefault(_class(r.expected, r.got), []).append(r.best)
    for cls, bests in sorted(by_class.items()):
        ds = [b for b in bests if b is not None]
        stats = f"{min(ds):.4g} / {statistics.median(ds):.4g} / {max(ds):.4g}" if ds else "no hits"
        lines.append(f"  {cls} {len(bests)}: {stats}")
    failures = [r for r in results if r.got != r.expected]
    lines.append(f"\nFailures ({len(failures)}): question | expected | got | best distance")
    lines += [f"  {r.question} | expected {r.expected} | got {r.got}"
              + (f" ({', '.join(r.options)})" if r.options else "")
              + f" | best {'none' if r.best is None else f'{r.best:.4g}'}" for r in failures]
    if swept:
        lines.append("\nSweep, one setting changed at a time, no model calls (unknown rows would need one):")
        lines += [f"  {name}={value}: " + ", ".join(f"{k} {_rate(*s[k])}" for k in TARGETS) + f", unknown {unknown}"
                  for name, value, s, unknown in swept]
    return "\n".join(lines)


def _class(expected: str, got: str) -> str:
    if got == expected:  # split so SETTINGS_MAX_DISTANCE can be set between the two
        return "correctly not handled" if got == NOT_SETTINGS else "correct"
    if expected == NOT_SETTINGS:
        return "not_settings handled"
    if got == NOT_SETTINGS:
        return "missed"
    return "asked instead" if got == CLARIFY else "wrong walkthrough"
