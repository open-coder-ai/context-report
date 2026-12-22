"""`context-report check`: problems with fixes, nothing run unless asked, an exit code for CI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from context_report.check import check, kind_of, targets_of
from context_report.cli import main
from context_report.statement import digest_path

SKILL = "---\nname: s\ndescription: Does a thing\n---\n" + "word " * 50


def _plugin(root: Path, command: str | None = None, event: str = "PreToolUse") -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text('{"name": "p"}')
    (root / "skills" / "s").mkdir(parents=True)
    (root / "skills" / "s" / "SKILL.md").write_text(SKILL)
    if command:
        (root / "hooks").mkdir()
        hooks = {event: [{"hooks": [{"type": "command", "command": command}]}]}
        (root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": hooks}))
    return root


def _script(plugin: Path, name: str, body: str) -> None:
    path = plugin / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def test_a_sound_plugin_exits_zero(tmp_path: Path, capsys) -> None:
    plugin = _plugin(tmp_path / "p", "${CLAUDE_PLUGIN_ROOT}/ok.sh")
    _script(plugin, "ok.sh", "exit 0\n")
    assert main(["check", str(plugin)]) == 0
    out = capsys.readouterr().out
    assert "p: plugin for claude_code" in out
    assert "1 found: 1 can start, 0 broken" in out
    assert "about 4 tokens in every session, 50 more as its parts are used" in out
    assert "0 problems, 0 warnings" in out


def test_a_broken_hook_exits_one_with_the_fix(tmp_path: Path, capsys) -> None:
    plugin = _plugin(tmp_path / "p", "${CLAUDE_PLUGIN_ROOT}/gone.sh")
    assert main(["check", str(plugin)]) == 1
    out = capsys.readouterr().out
    assert "PROBLEM  hooks/hooks.json: PreToolUse hook 1 can't start: gone.sh does not exist" in out
    assert "fix: add the script or correct its path" in out


def test_nothing_runs_unless_asked(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    plugin = _plugin(tmp_path / "p", f"true; touch {marker}", event="SessionStart")
    before = check(plugin)
    assert before.hooks["SessionStart:0"]["status"] == "unknown"
    assert not marker.exists()
    after = check(plugin, run=True)
    assert after.hooks["SessionStart:0"]["status"] == "starts"
    assert marker.exists()


def test_run_finds_what_reading_cannot(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", "true && definitely-not-a-program-xyz", event="Stop")
    assert check(plugin).ok, "reading makes no claim about a compound command"
    result = check(plugin, run=True)
    assert not result.ok
    [finding] = result.findings
    assert "Stop hook 1 can't start: it does not start from any folder" in finding.message


def test_run_uses_a_copy_so_the_plugin_is_left_as_it_was(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", "${CLAUDE_PLUGIN_ROOT}/w.sh", event="SessionStart")
    _script(plugin, "w.sh", 'echo x > "$CLAUDE_PLUGIN_ROOT/written"\n')
    before = digest_path(plugin)
    assert check(plugin, run=True).hooks["SessionStart:0"]["status"] == "starts"
    assert digest_path(plugin) == before


def test_warnings_fail_only_under_strict(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p")
    (plugin / "skills" / "s" / "SKILL.md").write_text("no frontmatter\n")
    assert main(["check", str(plugin)]) == 0
    assert main(["check", str(plugin), "--strict"]) == 1


def test_a_plugin_is_checked_for_every_agent_it_has_a_manifest_for(tmp_path: Path, capsys) -> None:
    plugin = _plugin(tmp_path / "p", "true", event="SessionStart")
    (plugin / ".cursor-plugin").mkdir()
    (plugin / ".cursor-plugin" / "plugin.json").write_text('{"name": "p"}')
    assert targets_of(plugin) == ["claude_code", "cursor"]
    assert main(["check", str(plugin), "--json"]) == 1
    checked = {c["target"]: c for c in json.loads(capsys.readouterr().out)["checked"]}
    assert checked["claude_code"]["ok"] is True
    assert checked["cursor"]["ok"] is False, "Claude Code's event names are not Cursor's"


def test_a_marketplace_checks_the_plugins_it_keeps(tmp_path: Path, capsys) -> None:
    _plugin(tmp_path / "plugins" / "good")
    _plugin(tmp_path / "plugins" / "bad", "${CLAUDE_PLUGIN_ROOT}/gone.sh")
    (tmp_path / ".claude-plugin").mkdir()
    listing = tmp_path / ".claude-plugin" / "marketplace.json"
    entries = [
        {"name": "good", "source": "./plugins/good"},
        {"name": "bad", "source": "./plugins/bad"},
        {"name": "elsewhere", "source": {"source": "github", "repo": "o/r"}},
        {"name": "lost", "source": "./plugins/lost"},
    ]
    listing.write_text(json.dumps({"name": "m", "plugins": entries}))
    assert main(["check", str(tmp_path), "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert [(c["name"], c["ok"]) for c in doc["checked"]] == [("good", True), ("bad", False)]
    [lost] = doc["marketplace"]
    assert "'lost' points at ./plugins/lost" in lost["message"]

    listing.write_text("[]")
    assert main(["check", str(tmp_path)]) == 1
    assert "can't be read as a marketplace" in capsys.readouterr().out

    listing.write_text(json.dumps({"name": "m", "plugins": [entries[2]]}))
    assert main(["check", str(tmp_path)]) == 2, "checking nothing must not look like a pass"


def test_kinds_are_recognised(tmp_path: Path, capsys) -> None:
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(SKILL)
    assert kind_of(skill) == "skill"
    rules = tmp_path / "RULES.md"
    rules.write_text("Be brief.\n")
    assert kind_of(rules) == "instruction-file"
    assert main(["check", str(rules)]) == 0
    assert "about 3 tokens in every session" in capsys.readouterr().out

    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["check", str(empty)]) == 2
    assert "found no plugin manifest" in capsys.readouterr().err
    assert main(["check", str(tmp_path / "missing")]) == 2
    with pytest.raises(ValueError, match="--kind"):
        kind_of(tmp_path / "skill" / "SKILL.md" / "x")
