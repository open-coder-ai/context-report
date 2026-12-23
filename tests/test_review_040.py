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
    assert rows["reachability"] == "NotAvailable"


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


def _on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("context_report.recompute", "context_report.produce.static"):
        monkeypatch.setattr(sys.modules[name], "os", SimpleNamespace(name="nt"))


@pytest.mark.skipif(os.name == "nt", reason="needs a file without execute permission")
def test_windows_does_not_contradict_what_only_unix_can_see(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks = {"Stop": [_hook(f'"{ROOT}/h.sh"')]}
    plugin = _plugin(tmp_path / "p", hooks, **{"h.sh": "#!/bin/sh\n"})
    (plugin / "h.sh").chmod(0o644)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    _on_windows(monkeypatch)
    result = recompute(stmt, plugin)
    assert result.ok
    assert "the rest of the row agrees" in result.not_recomputed["conformance"]
    assert "Windows" in result.not_recomputed["reachability"]


@pytest.mark.parametrize("direct", [True, False])
def test_no_words_in_a_report_hide_a_false_row_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, direct: bool
) -> None:
    """The artifact decides what can't be seen there, and everything else must still agree."""
    command = f'"{ROOT}/h.sh"' if direct else "true"
    hooks = {"Stop": [_hook(command)], "PreToolUs": [_hook()]}
    plugin = _plugin(tmp_path / "p", hooks, **{"h.sh": "#!/bin/sh\n"})
    (plugin / "h.sh").chmod(0o755)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    [row] = [r for r in stmt["predicate"]["attributes"] if r["attribute"] == "conformance"]
    row["result"] = "PASSED"
    row["values"]["findings"] = []
    row["reasoning"] = "no script has no execute permission"
    _on_windows(monkeypatch)
    assert [d.attribute for d in recompute(stmt, plugin).mismatches] == ["conformance"]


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


# --- the second look


def test_many_events_that_are_no_lists_count_too(tmp_path: Path) -> None:
    start = time.perf_counter()
    result = check(_plugin(tmp_path / "p", {f"Prexyol{i}": 1 for i in range(100_000)}))
    assert time.perf_counter() - start < 5
    assert any("more than 5,000 hooks" in f.message for f in result.findings)


def test_many_missing_windows_scripts_in_a_large_folder_take_one_look(tmp_path: Path) -> None:
    command = " ".join(rf"$env:PLUGIN_ROOT\s\n{i}.ps1" for i in range(40))
    hook = {"hooks": [{"type": "command", "command": "true", "commandWindows": command}]}
    (tmp_path / "s").mkdir()
    for i in range(3000):
        (tmp_path / "s" / f"file{i}.ps1").touch()
    (tmp_path / ".codex-plugin").mkdir()
    (tmp_path / ".codex-plugin" / "plugin.json").write_text('{"name": "p"}')
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {"Stop": [hook] * 200}}))
    start = time.perf_counter()
    found = check(tmp_path, target="codex_cli").findings
    assert time.perf_counter() - start < 5
    assert len(found) == 40, "each script is told once"


@pytest.mark.parametrize("kind", ["mcp-server", "hook", "subagent", "instruction-file"])
def test_a_skill_with_hooks_cannot_be_reported_as_something_else(tmp_path: Path, kind: str) -> None:
    (tmp_path / "SKILL.md").write_text(_skill())
    how = {"subject": tmp_path, "target": "claude_code", "n": 1}
    stmt = produce_statement(**how, subject_kind=kind)
    for run_hooks in (False, True):
        result = recompute(stmt, tmp_path, run_hooks=run_hooks)
        assert "the artifact is a skill" in result.refused["reachability"]
        assert not result.ok


_UNREADABLE = [f"n: {'9' * 150}\n", "when: 2026-02-30\n"]
_WRITTEN = ['"\\x68ooks":', "!!str hooks:", "? hooks\n:", "'hooks':", "&a hooks:"]


@pytest.mark.parametrize("written", _WRITTEN)
@pytest.mark.parametrize("extra", _UNREADABLE, ids=["a long number", "no such day"])
def test_hooks_are_noticed_however_their_field_is_written(
    tmp_path: Path, extra: str, written: str
) -> None:
    skill = _skill(extra=extra).replace("hooks:", written, 1)
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": skill})
    assert any("may declare hooks" in f.message for f in check(plugin).findings)


def test_hooks_that_are_merged_in_are_noticed(tmp_path: Path) -> None:
    hooks = json.dumps({"PreToolUse": [_hook(GONE)]})
    text = f"---\nname: s\ndescription: D.\nbase: &b\n  hooks: {hooks}\n<<: *b\n---\nx\n"
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": text})
    assert any("may declare hooks" in f.message for f in check(plugin).findings)


def test_more_values_than_can_be_read_are_not_called_nothing(tmp_path: Path) -> None:
    lines = "a: &a [" + "x, " * 200 + "x]\n" + "b: &b [" + "*a, " * 200 + "*a]\nhooks: {Stop: *b}\n"
    (tmp_path / "SKILL.md").write_text(f"---\nname: s\ndescription: D.\n{lines}---\nx\n")
    said = [f.message for f in check(tmp_path, target="claude_code").findings]
    assert any("may declare hooks" in m for m in said)
    how = {"subject": tmp_path, "subject_kind": "skill", "target": "claude_code"}
    [row] = [
        r
        for r in produce_statement(**how, n=1)["predicate"]["attributes"]
        if r["attribute"] == "reachability"
    ]
    assert row["result"] == "NotAvailable"


def test_one_file_that_cannot_be_read_does_not_blank_the_other_hooks(tmp_path: Path) -> None:
    hooks = {"PreToolUse": [_hook()]}
    agent = "---\nname: a\ndescription: Use it: for commands, hooks: and skills\n---\nx\n"
    plugin = _plugin(tmp_path / "agent", hooks, **{"agents/a.md": agent})
    assert check(plugin).findings == []
    skill = _skill(description="Use it: when asked")
    for name, files in (("q", {"agents/a.md": agent}), ("r", {"skills/s/SKILL.md": skill})):
        plugin = _plugin(tmp_path / name, hooks, **files)
        stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
        rows = {r["attribute"]: r for r in stmt["predicate"]["attributes"]}
        assert rows["reachability"]["result"] == "PASSED"
        assert rows["cost.latency_ms"]["result"] == "PASSED"
        unread = rows["reachability"]["values"].get("notRead", [])
        assert unread == [f for f in files if f.startswith("skills/")]
        assert recompute(stmt, plugin, run_hooks=True).ok


def test_a_list_of_ordinary_patterns_is_judged() -> None:
    assert "picks no claude_code tool" in _said("bash.*|edit.*|write.*|read.*")
    assert "picks no claude_code tool" in _said("[^)]" + "(|||||)" * 20 + "!")


def test_the_time_for_all_matchers_of_a_plugin_is_limited(tmp_path: Path) -> None:
    hooks = [_hook(matcher=f"{'(a|b)*' * 32}x{i}") for i in range(4_990)]
    start = time.perf_counter()
    check(_plugin(tmp_path / "p", {"PreToolUse": hooks}))
    assert time.perf_counter() - start < 15


# --- the last look


@pytest.mark.parametrize(
    "pattern", [r"\bbash\b", "^[bB]ash_tool$", "^bash[a-z]*$", r"^\w+file$", "[Ee]xecute"]
)
def test_common_forms_of_a_pattern_are_judged(pattern: str) -> None:
    assert "picks no claude_code tool" in _said(pattern)
    assert _said(pattern.replace("ash", "[Aa]sh").replace("^b", "^[Bb]") + "|Bash") == ""


def test_matchers_there_was_no_time_for_are_said(tmp_path: Path) -> None:
    sound = "^(Bash|Edit|Write|NotebookEdit|WebFetch|WebSearch|Glob|Grep|Read|Skill|TodoWrite|{})$"
    hooks = [_hook(matcher=sound.format(f"mine{i}")) for i in range(30)]
    found = check(_plugin(tmp_path / "p", {"PreToolUse": [*hooks, _hook(matcher="^bash$")]}))
    assert ["`^bash$` picks no" in f.message for f in found.findings] == [True]
    slow = [_hook(matcher=f"{'(a|b)*' * 32}x{i}") for i in range(4_000)]
    found = check(_plugin(tmp_path / "q", {"PreToolUse": slow}))
    assert "were not checked" in found.findings[-1].message


def test_an_instruction_file_may_say_hooks(tmp_path: Path) -> None:
    text = tmp_path / "CLAUDE.md"
    text.write_text("---\nhooks: see docs/hooks.md\n---\nBe brief.\n")
    how = {"subject": text, "subject_kind": "instruction-file", "target": "claude_code"}
    assert recompute(produce_statement(**how, n=1), text).ok


def test_one_hook_of_a_skill_may_be_reported_by_itself(tmp_path: Path) -> None:
    (tmp_path / "SKILL.md").write_text(_skill("true"))
    how = {"subject": tmp_path, "subject_kind": "hook", "target": "claude_code"}
    stmt = produce_statement(**how, hook_command="true", n=1)
    assert recompute(stmt, tmp_path, run_hooks=True, hook_command="true").ok
    assert not recompute(stmt, tmp_path, run_hooks=True).ok


@pytest.mark.skipif(os.name == "nt", reason="needs a file without execute permission")
@pytest.mark.parametrize("change", ["result", "finding"])
def test_on_windows_a_row_must_fit_its_own_findings_and_name_every_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    odd = _hook(f'"{ROOT}/h.sh"', matcher="bash has no execute permission")
    hooks = {"PreToolUse": [odd]} if change == "finding" else {"Stop": [_hook(f'"{ROOT}/h.sh"')]}
    plugin = _plugin(tmp_path / "p", hooks, **{"h.sh": "#!/bin/sh\n"})
    (plugin / "h.sh").chmod(0o755)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    [row] = [r for r in stmt["predicate"]["attributes"] if r["attribute"] == "conformance"]
    assert bool(row["values"]["findings"]) == (change == "finding")
    row["result"] = "PASSED" if change == "finding" else "FAILED"
    row["values"]["findings"] = []
    _on_windows(monkeypatch)
    assert [d.attribute for d in recompute(stmt, plugin).mismatches] == ["conformance"]


def test_a_long_escape_and_a_nested_field(tmp_path: Path) -> None:
    broken = "description: D.\nmore: [a,\n\tb]\n"
    hooks = json.dumps({"Stop": [_hook(GONE)]})
    for i, (line, told) in enumerate(
        [(f'"\\U00000068ooks": {hooks}\n', True), ("metadata:\n  hooks: none\n", False)]
    ):
        text = f"---\nname: s\n{broken}{line}---\nx\n"
        found = check(_plugin(tmp_path / str(i), **{"skills/s/SKILL.md": text})).findings
        assert any("may declare hooks" in f.message for f in found) == told


@pytest.mark.skipif(os.name == "nt", reason="needs a link")
def test_a_windows_script_behind_a_link_in_the_plugin_is_there(tmp_path: Path) -> None:
    hook = {"type": "command", "command": "true", "commandWindows": r"%PLUGIN_ROOT%\bin\run.cmd"}
    for name, text in {
        ".codex-plugin/plugin.json": '{"name": "p"}',
        "hooks/hooks.json": json.dumps({"hooks": {"Stop": [{"hooks": [hook]}]}}),
        "real/run.cmd": "exit 0\n",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "bin").symlink_to("real")
    assert check(tmp_path, target="codex_cli").findings == []
