"""conformance.py: a plugin or skill checked against its target's recorded structure rules."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from context_report.produce.conformance import conformance_row, findings
from context_report.rows import FAILED, NOT_AVAILABLE, PASSED, WARNED

GOOD_HOOK = {"hooks": [{"type": "command", "command": "true"}]}


def _plugin(root: Path, manifest: Any = None, hooks: Any = None, folder: str = ".claude-plugin"):
    (root / folder).mkdir(parents=True, exist_ok=True)
    text = manifest if isinstance(manifest, str) else json.dumps(manifest or {"name": "p"})
    (root / folder / "plugin.json").write_text(text)
    if hooks is not None:
        (root / "hooks").mkdir(exist_ok=True)
        text = hooks if isinstance(hooks, str) else json.dumps(hooks)
        (root / "hooks" / "hooks.json").write_text(text)
    return root


def _messages(root: Path, target: str = "claude_code") -> list[tuple[str, str]]:
    return [(f.severity, f.message) for f in findings(root, "plugin", target)]


def test_a_well_formed_plugin_passes(tmp_path: Path) -> None:
    _plugin(tmp_path, hooks={"description": "d", "hooks": {"PreToolUse": [GOOD_HOOK]}})
    row = conformance_row(tmp_path, "plugin", "claude_code")
    assert (row.result, row.reasoning, row.values["findings"]) == (PASSED, None, [])
    assert row.values["schemaVersion"].startswith("context-report/bundle-rules@")


@pytest.mark.parametrize(
    ("manifest", "hooks", "says"),
    [
        ('{"name": ', None, "is not valid JSON"),
        ("[]", None, "is not a JSON object"),
        ({"version": "1.0.0"}, None, "has no `name`"),
        ({"name": "my plugin"}, None, "spaces"),
        ({"name": "p", "hooks": "./gone.json"}, None, "does not exist"),
        ({"name": "p", "hooks": "../x.json"}, None, "outside the plugin"),
        (None, "not json{", "is not valid JSON"),
        (None, [], "is not a JSON object"),
        (None, {"PreToolUse": [GOOD_HOOK]}, 'no top-level "hooks" key'),
        (None, {"hooks": []}, "is not an object"),
        (None, {"hooks": {"PreToolUse": GOOD_HOOK}}, "is not a list"),
        (None, {"hooks": {"PreToolUze": [GOOD_HOOK]}}, "not a claude_code event"),
        (None, {"hooks": {"pretooluse": [GOOD_HOOK]}}, "not a claude_code event"),
        (None, {"hooks": {"Stop": [{"command": "true"}]}}, "has no `hooks` list"),
        (None, {"hooks": {"Stop": [{"hooks": [{"command": "x"}]}]}}, "has no `type`"),
        (None, {"hooks": {"Stop": [{"hooks": [{"type": "shell"}]}]}}, "unknown type 'shell'"),
        (None, {"hooks": {"Stop": [{"hooks": [{"type": "http"}]}]}}, "without `url`"),
        (None, {"hooks": {"Stop": [{"hooks": ["true"]}]}}, "is not an object"),
        (None, {"modules": ["./gone.js"]}, "names the module ./gone.js"),
    ],
)
def test_what_stops_part_of_a_claude_plugin_working_is_a_problem(
    tmp_path: Path, manifest: Any, hooks: Any, says: str
) -> None:
    _plugin(tmp_path, manifest, hooks)
    [(severity, message)] = _messages(tmp_path)
    assert severity == "problem"
    assert says in message
    assert conformance_row(tmp_path, "plugin", "claude_code").result == FAILED


def test_a_near_miss_event_name_is_corrected(tmp_path: Path) -> None:
    _plugin(tmp_path, hooks={"hooks": {"PreToolUze": [GOOD_HOOK]}})
    [finding] = findings(tmp_path, "plugin", "claude_code")
    assert finding.fix == "did you mean `PreToolUse`?"


def test_an_event_nothing_like_a_known_one_is_only_a_warning(tmp_path: Path) -> None:
    """The agent may have gained it since the list was read."""
    _plugin(tmp_path, hooks={"hooks": {"SomethingNew": [GOOD_HOOK]}})
    assert [s for s, _ in _messages(tmp_path)] == ["warning"]
    assert conformance_row(tmp_path, "plugin", "claude_code").result == WARNED


def test_a_hooks_file_may_hold_only_code_modules(tmp_path: Path) -> None:
    """Claude Code's mods: seen in anthropics/claude-plugins-official, theme-examples."""
    _plugin(tmp_path, hooks={"modules": ["./register.js"]})
    (tmp_path / "hooks" / "register.js").write_text("export function register(on) {}\n")
    assert _messages(tmp_path) == []


def test_folders_misplaced_beside_the_manifest_are_a_warning(tmp_path: Path) -> None:
    _plugin(tmp_path)
    (tmp_path / ".claude-plugin" / "skills" / "s").mkdir(parents=True)
    assert _messages(tmp_path) == [], "an empty folder is not there: git does not keep it"
    (tmp_path / ".claude-plugin" / "skills" / "s" / "SKILL.md").write_text("x")
    [(severity, message)] = _messages(tmp_path)
    assert severity == "warning"
    assert "only the manifest is read" in message


def test_a_claude_hooks_file_does_not_work_in_cursor(tmp_path: Path) -> None:
    """A Cursor manifest that names no hooks file gets hooks/hooks.json: Claude Code's."""
    _plugin(tmp_path, hooks={"hooks": {"SessionStart": [GOOD_HOOK]}}, folder=".cursor-plugin")
    [finding] = findings(tmp_path, "plugin", "cursor")
    assert "`SessionStart` is not a cursor event" in finding.message
    # Found in our own session-verdict: following "did you mean" alone would break Claude Code.
    assert "If this file is also for claude_code" in finding.fix
    assert "name one written for cursor under `hooks` in .cursor-plugin/plugin.json" in finding.fix
    assert finding.fix.startswith("did you mean `sessionStart`? ")


def test_cursor_and_copilot_need_a_manifest_and_claude_does_not(tmp_path: Path) -> None:
    assert _messages(tmp_path) == []
    for target in ("cursor", "copilot"):
        [(severity, message)] = _messages(tmp_path, target)
        assert severity == "problem"
        assert "is missing" in message


def test_a_hook_type_the_agent_skips_is_a_problem(tmp_path: Path) -> None:
    prompt = {"hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "ok?"}]}]}}
    _plugin(tmp_path, hooks=prompt)
    assert _messages(tmp_path) == [], "Claude Code runs prompt hooks"
    [(_, message)] = _messages(tmp_path, "codex_cli")
    assert "codex_cli skips" in message


@pytest.mark.parametrize(
    ("name", "text", "severity", "says"),
    [
        ("skills/s/SKILL.md", "just text", "warning", "no `---` block"),
        ("skills/s/SKILL.md", "---\nname: s\n---\n", "warning", "no `description`"),
        ("skills/s/SKILL.md", f"---\ndescription: {'x' * 1600}\n---\n", "warning", "cuts it at"),
        ("agents/a.md", "---\nname: a\n---\n", "warning", "no `description`"),
        ("commands/c.md", "---\n[\n---\n", "problem", "drops every field"),
    ],
)
def test_frontmatter_the_model_will_not_see(
    tmp_path: Path, name: str, text: str, severity: str, says: str
) -> None:
    _plugin(tmp_path)
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_text(text)
    [found] = _messages(tmp_path)
    assert found[0] == severity
    assert says in found[1]


def test_a_command_needs_no_frontmatter(tmp_path: Path) -> None:
    _plugin(tmp_path)
    (tmp_path / "commands").mkdir()
    (tmp_path / "commands" / "c.md").write_text("Do the thing.\n")
    assert _messages(tmp_path) == []


def test_a_skill_on_its_own_is_checked_too(tmp_path: Path) -> None:
    assert conformance_row(tmp_path, "skill", "claude_code").result == FAILED  # no SKILL.md
    (tmp_path / "SKILL.md").write_text("---\nname: s\ndescription: d\n---\nbody\n")
    assert conformance_row(tmp_path, "skill", "claude_code").result == PASSED


@pytest.mark.parametrize(
    ("kind", "target", "says"),
    [("mcp-server", "claude_code", "mcp-server"), ("plugin", "some_future_agent", "some_future")],
)
def test_with_no_rules_the_row_says_so(tmp_path: Path, kind: str, target: str, says: str) -> None:
    row = conformance_row(tmp_path, kind, target)
    assert row.result == NOT_AVAILABLE
    assert says in row.reasoning


@pytest.mark.parametrize("part", ["skills/s/SKILL.md", "commands/c.md"])
def test_a_missing_description_is_told_as_each_agent_treats_it(tmp_path: Path, part: str) -> None:
    """Claude Code still lists such a part, by the first line of its text."""
    _plugin(tmp_path)
    (tmp_path / part).parent.mkdir(parents=True)
    (tmp_path / part).write_text("---\nname: s\n---\nDoes the thing.\n")
    (said,) = [message for _, message in _messages(tmp_path) if "description" in message]
    assert said == (
        "has no `description`: Claude Code shows the first line of its text instead, which may not "
        "say when to use it"
    )
    if part.startswith("skills"):
        (other,) = [m for _, m in _messages(tmp_path, "codex_cli") if "description" in m]
        assert other == "has no `description`, which is how the model decides to use it"
