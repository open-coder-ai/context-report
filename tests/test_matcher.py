"""A hook's `matcher`: what is wrong with it is said, and what can't be told is not."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from context_report.check import check
from context_report.produce.conformance import _rules
from context_report.produce.discover import MAX_HOOKS, targets
from context_report.produce.matcher import judge

TARGETS = _rules()["targets"]


def _said(pattern: object, event: str = "PreToolUse", target: str = "claude_code") -> str:
    found = judge(pattern, event, TARGETS[target]["matchers"], target)
    return f"{found.severity}: {found.message} | {found.fix}" if found else ""


@pytest.mark.parametrize(
    "pattern",
    ["", "*", "**", "Bash", "Bash|bash", "^(Edit|Write)$", "Task", "mcp__a__b", "mcp__.*"],
)
def test_a_matcher_that_picks_something_is_not_mentioned(pattern: str) -> None:
    assert _said(pattern) == ""


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (
            "bash|edit",
            "problem: the matcher `bash|edit` picks no claude_code tool, so the hook nev",
        ),
        ("bash", "did you mean `Bash`?"),
        ("Bsh", "warning: the matcher `Bsh` picks no claude_code tool this tool knows"),
        ("mcp__db", "write it as `mcp__db__.*`"),
        ("(?i)bash", "warning: the matcher `(?i)bash` is not a valid pattern"),
        ("*Bash", "is not a valid pattern"),
        (["Bash"], "warning: its `matcher` is not text"),
        (None, "warning: its `matcher` is not text"),
    ],
)
def test_a_matcher_that_picks_nothing_is(pattern: object, expected: str) -> None:
    assert expected in _said(pattern)


@pytest.mark.parametrize(
    "pattern", ["(?<n>zz)", "[^]zz", "z.z" * 70, "(zz)+", "a?" * 9 + "zz", "[[a]zz", "mcp.zz"]
)
def test_a_pattern_that_cannot_be_judged_gets_no_finding(pattern: str) -> None:
    assert _said(pattern) == ""


@pytest.mark.parametrize("target", targets())
def test_no_pattern_takes_long(target: str) -> None:
    hostile = [
        "(a+)+$",
        r"(\w*)*!",
        r"((\w+)+)+!",
        ".*" * 90 + "!",
        r"\w+" * 5 + "!",
        "(" * 199,
        "a{9999}{9999}",
    ]
    start = time.perf_counter()
    for pattern in hostile:
        for event in TARGETS[target]["matchers"]["values"]:
            _said(pattern, event, target)
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize("target", targets())
def test_the_recorded_matchers_are_about_events_that_exist(target: str) -> None:
    rules = TARGETS[target]["matchers"]
    named = {*rules["values"], *rules["ignored_events"], *rules["exact_events"]}
    # `permissionRequest` and the like: every event with a matcher is one whose hooks run.
    assert named <= set(TARGETS[target]["events"]["names"])
    assert all(rules[v] for v in rules["values"].values() if isinstance(v, str))


def _plugin(root: Path, hooks: object, skill: str = "") -> Path:
    files = {".claude-plugin/plugin.json": {"name": "p"}, "hooks/hooks.json": {"hooks": hooks}}
    for name, body in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(json.dumps(body))
    if skill:
        (root / "skills" / "s").mkdir(parents=True)
        (root / "skills" / "s" / "SKILL.md").write_text(skill)
    return root


def _many(count: int) -> dict[str, object]:
    return {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}] * count}


def test_more_hooks_than_any_plugin_has_are_not_read(tmp_path: Path) -> None:
    assert check(_plugin(tmp_path / "most", _many(MAX_HOOKS - 1))).ok
    start = time.perf_counter()
    result = check(_plugin(tmp_path / "more", _many(100_000)))
    assert time.perf_counter() - start < 10
    assert ["more than 5,000 hooks" in f.message for f in result.findings] == [True]


_BOMB = (
    "a: &a [x, x, x, x, x, x, x, x, x]\n"
    + "".join(
        f"{b}: &{b} [{', '.join([f'*{a}'] * 9)}]\n"
        for a, b in zip("abcdefghi", "bcdefghij", strict=True)
    )
    + "hooks: *j"
)


@pytest.mark.parametrize(
    "hooks", [_BOMB, "hooks: &loop\n  Stop: *loop", "hooks: 7", "hooks:\n  1: [x]"]
)
def test_hostile_hooks_in_a_skill_are_told_and_cost_nothing(tmp_path: Path, hooks: str) -> None:
    skill = f"---\nname: s\ndescription: Does it.\n{hooks}\n---\nx\n"
    start = time.perf_counter()
    result = check(_plugin(tmp_path / "p", {}, skill))
    assert time.perf_counter() - start < 5
    assert any(f.path == "skills/s/SKILL.md" for f in result.findings)


def test_a_skill_on_its_own_has_its_hooks_checked(tmp_path: Path) -> None:
    text = "---\nname: s\ndescription: D.\nhooks:\n  PreToolUs:\n    - hooks: []\n---\nx\n"
    (tmp_path / "SKILL.md").write_text(text)
    found = check(tmp_path, target="claude_code").findings
    assert any("`PreToolUs` is not a claude_code event" in f.message for f in found)
