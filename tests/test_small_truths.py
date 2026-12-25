"""Three small things that were said, or left unsaid, that were not so."""

from __future__ import annotations

from pathlib import Path

from context_report.check import check


def _plugin(root: Path, files: dict[str, str]) -> Path:
    for name, text in {".claude-plugin/plugin.json": '{"name": "p"}', **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def _said(root: Path) -> str:
    return " ".join(f["says"] for f in check(root).safety["facts"])


def test_an_agent_that_rules_tools_out_does_not_get_every_tool(tmp_path: Path) -> None:
    head = "---\nname: r\ndescription: Reads\n"
    ruled = _plugin(tmp_path / "a", {"agents/r.md": head + "disallowedTools: Bash\n---\nx\n"})
    assert "except those they rule out" in _said(ruled)
    open_ = _plugin(tmp_path / "b", {"agents/r.md": head + "---\nx\n"})
    assert "except" not in _said(open_)


def test_a_forced_output_style_is_said_to_cost_every_session(tmp_path: Path) -> None:
    style = "---\nname: h\ndescription: d\nforce-for-plugin: true\n---\nSpeak plainly.\n"
    root = _plugin(tmp_path, {"output-styles/h.md": style})
    said = check(root).tokens["notCounted"]
    assert said == ["output-styles/h.md, which this plugin forces on, so it is in every session"]


def test_a_skill_linked_from_outside_is_said_to_be_left_out_of_the_count(tmp_path: Path) -> None:
    other = _plugin(tmp_path / "other", {"skills/s/SKILL.md": "---\ndescription: d\n---\nx\n"})
    root = _plugin(tmp_path / "app", {})
    _plugin(tmp_path, {".claude-plugin/marketplace.json": '{"plugins": []}'})
    (root / "skills").mkdir()
    (root / "skills" / "s").symlink_to(other / "skills" / "s")
    [said] = check(root).tokens["notCounted"]
    assert said == "what skills/s leads to, outside the plugin; Claude Code may read it"


def test_a_matcher_for_anything_is_every_tool_call(tmp_path: Path) -> None:
    command = '{"type": "command", "command": "true"}'
    hooks = f'{{"hooks": {{"PreToolUse": [{{"matcher": ".*", "hooks": [{command}]}}]}}}}'
    assert "before every tool call" in _said(_plugin(tmp_path, {"hooks/hooks.json": hooks}))


def test_what_monitors_print_is_named_as_not_counted(tmp_path: Path) -> None:
    monitors = '[{"name": "m", "command": "tail -f log", "description": "d"}]'
    root = _plugin(tmp_path, {"monitors/monitors.json": monitors})
    said = check(root).tokens["notCounted"]
    assert said == ["what the plugin's monitors print, which reaches the session"]
