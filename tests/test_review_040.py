"""What the independent review before 0.4.0 found: each of its cases, so that none comes back."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from context_report.check import check
from context_report.cli import main
from context_report.produce.conformance import findings
from context_report.produce.discover import MAX_HOOKS, discover_hooks
from context_report.produce.layout import facts
from context_report.produce.matcher import judge
from context_report.produce.run import produce_statement
from context_report.recompute import recompute

ROOT = "${CLAUDE_PLUGIN_ROOT}"
GONE = f'sh "{ROOT}/gone.sh"'


def _hook(command: str = "true", **more: Any) -> dict[str, Any]:
    return {**more, "hooks": [{"type": "command", "command": command}]}


def _plugin(root: Path, hooks: dict[str, Any] | None = None, **files: str) -> Path:
    files = {
        ".claude-plugin/plugin.json": '{"name": "p"}',
        **({"hooks/hooks.json": json.dumps({"hooks": hooks})} if hooks else {}),
        **files,
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def _skill(command: str = GONE, extra: str = "", description: str = "Does it.") -> str:
    hooks = json.dumps({"PreToolUse": [_hook(command, matcher="Bash")]})
    return f"---\nname: s\ndescription: {description}\n{extra}hooks: {hooks}\n---\nx\n"


def _said(pattern: str, target: str = "claude_code", event: str = "PreToolUse") -> str:
    found = judge(pattern, event, facts("rules")[target]["matchers"], target)
    return f"{found.severity}: {found.message}" if found else ""


# --- 1, 4: a matcher that keeps the check busy


@pytest.mark.parametrize(
    "pattern",
    [
        "(|||||)" * 28 + "!",
        "(a|a)" * 39 + "!",
        "((|)|(|))" * 20 + "!",
        "(|a|b)" * 9 + ".*" * 3 + "!",
        "|".join(f"nam{i}" for i in range(700_000)),
    ],
    ids=["empty branches", "same branches", "nested", "with repeats", "a very long list"],
)
def test_no_matcher_keeps_the_check_busy(tmp_path: Path, pattern: str) -> None:
    start = time.perf_counter()
    check(_plugin(tmp_path / "p", {"PreToolUse": [_hook(matcher=pattern)]}))
    assert time.perf_counter() - start < 10


def test_ordinary_groups_are_still_judged() -> None:
    assert _said("^(Edit|Write|NotebookEdit)$") == ""
    assert "picks no claude_code tool" in _said("^(edit|write)$")
    assert "picks no claude_code tool" in _said("(Foo|Bar).*(Baz|Qux)")


# --- 2: a hook that is there and is not mentioned


@pytest.mark.parametrize(
    "skill",
    [
        _skill(extra="# " + "x" * 20_000 + "\n"),
        _skill(extra="more: " + "[" * 101 + "]" * 101 + "\n"),
        _skill(description="Use it: when asked"),
        _skill(description="Use it: when asked").replace("hooks:", '"hooks" :'),
    ],
    ids=["a long comment", "deep brackets", "a colon", "a quoted field"],
)
def test_hooks_that_cannot_be_read_are_never_passed_over(tmp_path: Path, skill: str) -> None:
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": skill})
    assert any("may declare hooks" in f.message for f in check(plugin).findings)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    rows = {r["attribute"]: r["result"] for r in stmt["predicate"]["attributes"]}
    assert rows["conformance"] == "WARNED"
    assert rows["reachability"] == "Error"


def test_a_block_that_cannot_be_read_and_has_no_hooks_is_not_accused(tmp_path: Path) -> None:
    text = "---\nname: s\ndescription: Use it: when asked\n---\nhooks: are explained here\n"
    assert check(_plugin(tmp_path / "p", **{"skills/s/SKILL.md": text})).findings == []


# --- 3, 5: a skill on its own


def test_an_honest_report_on_a_skill_with_hooks_is_confirmed(tmp_path: Path) -> None:
    (tmp_path / "SKILL.md").write_text(_skill())
    how = {"subject": tmp_path, "subject_kind": "skill", "target": "claude_code"}
    stmt = produce_statement(**how, n=1)
    result = recompute(stmt, tmp_path)
    assert result.ok, result
    [row] = [r for r in stmt["predicate"]["attributes"] if r["attribute"] == "reachability"]
    assert row["result"] == "NotAvailable"
    assert "declares hooks" in row["reasoning"]


def test_the_hooks_of_a_skill_on_its_own_are_named_and_not_called_working(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "SKILL.md").write_text(_skill())
    assert main(["check", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "1 found: 0 can start, 0 broken, 1 can't be judged by reading\n" in out
    assert "check the plugin it belongs to" in out


def test_a_plugin_called_a_skill_is_still_refused(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {"PreToolUse": [_hook()]}, **{"SKILL.md": _skill("true")})
    (plugin / ".claude-plugin" / "plugin.json").unlink()
    stmt = produce_statement(subject=plugin, subject_kind="skill", target="claude_code", n=1)
    assert "the artifact is a plugin" in recompute(stmt, plugin).refused["reachability"]


# --- 6, 10, 15, 17: what a matcher picks


def test_never_is_said_only_when_every_name_is_a_known_one() -> None:
    assert _said("bash|edit").startswith("problem: ")
    assert _said("bash|MultiEdit").startswith("warning: ")


@pytest.mark.parametrize(
    "pattern", ["Edit, Write", "^(view|create)$", "^view$", "ba.*", "(bash)", "bas"]
)
def test_copilots_claude_events_hold_a_pattern_against_claudes_names(pattern: str) -> None:
    for event in ("PreToolUse", "PermissionRequest"):
        assert "picks no copilot tool" in _said(pattern, "copilot", event)


@pytest.mark.parametrize("pattern", ["bash", "Bash|view", "Ba.*", "^(Read|Write)$", "run_.*"])
def test_copilots_claude_events_take_both_names_written_out(pattern: str) -> None:
    assert _said(pattern, "copilot") == ""


def test_copilots_permission_request_is_an_event_it_has(tmp_path: Path) -> None:
    (tmp_path / "plugin.json").write_text('{"name": "p"}')
    (tmp_path / "hooks.json").write_text(json.dumps({"hooks": {"PermissionRequest": [_hook()]}}))
    assert check(tmp_path, target="copilot").findings == []


def test_a_repeated_anchor_is_no_fault_where_rust_reads_it() -> None:
    assert _said("^*", "codex_cli") == ""


# --- 7: commands for Windows


@pytest.mark.parametrize(
    "command",
    [
        r'& "$env:PLUGIN_ROOT\Scripts\run.ps1"',
        r'if exist "%PLUGIN_ROOT%\bin\fast.exe" ("%PLUGIN_ROOT%\bin\fast.exe") else (exit 0)',
        r'node x > "%PLUGIN_ROOT%\cache\out.js"',
        r'if (Test-Path "$env:PLUGIN_ROOT\a.ps1") { & "$env:PLUGIN_ROOT\a.ps1" }',
    ],
    ids=["other capitals", "if exist", "a file it writes", "Test-Path"],
)
def test_a_command_for_windows_that_copes_is_left_alone(tmp_path: Path, command: str) -> None:
    hook = {"hooks": [{"type": "command", "command": "true", "commandWindows": command}]}
    files = {
        ".codex-plugin/plugin.json": '{"name": "p"}',
        "hooks/hooks.json": json.dumps({"hooks": {"Stop": [hook]}}),
        "scripts/Run.ps1": "exit 0\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert check(tmp_path, target="codex_cli").findings == []


# --- 8, 14: hostile and very large plugins


def test_a_number_too_long_to_write_stops_nothing(tmp_path: Path) -> None:
    long = "0x" + "f" * 6000
    skill = _skill().replace('"command": "sh', f'"args": [{long}], "command": "sh')
    assert long in skill
    plugin = _plugin(tmp_path / "p", {"PreToolUs": [_hook()]}, **{"skills/s/SKILL.md": skill})
    said = [f.message for f in check(plugin).findings]
    assert any("`PreToolUs` is not" in m for m in said)
    assert any("may declare hooks" in m for m in said)
    text = f"---\nname: s\ndescription: {long}\n---\nx\n"
    assert not check(_plugin(tmp_path / "q", **{"skills/s/SKILL.md": text})).hooks


def test_exactly_the_most_hooks_are_read(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {"Stop": [_hook()] * MAX_HOOKS})
    assert len(discover_hooks(plugin, "claude_code")) == MAX_HOOKS
    plugin = _plugin(tmp_path / "q", {"Stop": [_hook()] * (MAX_HOOKS + 1)})
    assert any(
        "more than 5,000 hooks" in f.message for f in findings(plugin, "plugin", "claude_code")
    )


# --- 11, 16: verify


@pytest.mark.skipif(os.name == "nt", reason="needs a file without execute permission")
def test_windows_does_not_contradict_what_only_unix_can_see(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks = {"Stop": [_hook(f'"{ROOT}/h.sh"')]}
    plugin = _plugin(tmp_path / "p", hooks, **{"h.sh": "#!/bin/sh\n"})
    (plugin / "h.sh").chmod(0o644)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    module = sys.modules["context_report.recompute"]
    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
    result = recompute(stmt, plugin)
    assert result.ok
    assert "Windows" in result.not_recomputed["conformance"]
    assert "Windows" in result.not_recomputed["reachability"]


def test_a_command_for_a_plugins_report_is_refused_not_ignored(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plugin = _plugin(tmp_path / "p")
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    report = tmp_path / "r.json"
    report.write_text(json.dumps(stmt))
    line = ["verify", str(report), "--subject", str(plugin), "--run-hooks", "--hook-command", "x"]
    assert main(line) == 2
    assert "not for a report on a plugin" in capsys.readouterr().err
