"""Rows that come out the same everywhere, hide nothing, and cost a bounded time to derive."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from context_report.check import check
from context_report.cli import main
from context_report.frontmatter import split_loosely
from context_report.produce.run import produce_statement
from context_report.produce.start import start_hook
from context_report.recompute import recompute
from context_report.rows import FAILED
from context_report.statement import digest_path

ROOT = "${CLAUDE_PLUGIN_ROOT}"
SKILL_TEXT = "---\nname: s\ndescription: d\n---\nbody\n"


def _plugin(root: Path, hooks: Any = None, manifest: Any = None) -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest or {"name": "p"}))
    if hooks is not None:
        (root / "hooks").mkdir()
        text = hooks if isinstance(hooks, str) else json.dumps({"hooks": hooks})
        (root / "hooks" / "hooks.json").write_text(text)
    return root


def _hook(command: str, event: str = "PreToolUse", **fields: Any) -> dict[str, Any]:
    return {event: [{"hooks": [{"type": "command", "command": command, **fields}]}]}


def _messages(plugin: Path) -> str:
    return "\n".join(f"{f.path}: {f.message}" for f in check(plugin).findings)


def _produce(plugin: Path, target: str = "claude_code") -> dict[str, Any]:
    return produce_statement(subject=plugin, subject_kind="plugin", target=target, n=1)


def _rows(stmt: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["attribute"]: r for r in stmt["predicate"]["attributes"]}


def test_a_schema_url_does_not_switch_off_the_path_checks(tmp_path: Path) -> None:
    """Claude Code ignores `$schema`; only the Agent Plugins format has no component paths."""
    url = "https://json.schemastore.org/claude-code-plugin-manifest.json"
    plugin = _plugin(tmp_path / "p", manifest={"$schema": url, "name": "p", "skills": "./gone"})
    assert "which does not exist" in _messages(plugin)

    other = tmp_path / "q"
    other.mkdir()
    url = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    manifest = {"$schema": url, "name": "q", "skills": "./gone"}
    (other / "plugin.json").write_text(json.dumps(manifest))
    assert check(other, target="copilot").findings == []

    for lookalike in (
        "https://example.com/?agent-plugins.org",
        "http://x.agent-plugins.org.example",
    ):
        manifest["$schema"] = lookalike
        (other / "plugin.json").write_text(json.dumps(manifest))
        assert not check(other, target="copilot").ok, lookalike


def test_no_row_holds_the_words_of_a_parser(tmp_path: Path) -> None:
    """They change between Python versions, and an honest report would then fail elsewhere."""
    plugin = _plugin(tmp_path / "p", '{"hooks": {},}')
    (plugin / ".mcp.json").write_text("{,}")
    (plugin / "skills" / "s").mkdir(parents=True)
    (plugin / "skills" / "s" / "SKILL.md").write_text("---\n[\n---\n")
    shown = [f.detail for f in check(plugin).findings if f.detail]
    assert len(shown) == 3, "`check` still shows them"
    stmt = json.dumps(_produce(plugin))
    assert not [d for d in shown if json.dumps(d)[1:-1] in stmt]


def test_a_broken_plugin_gives_these_exact_rows_on_every_python(tmp_path: Path) -> None:
    """Pinned text, not a comparison: CI runs this on each supported version, and all must agree."""
    plugin = _plugin(tmp_path / "p", '{"hooks": {},}')
    (plugin / "skills" / "s").mkdir(parents=True)
    (plugin / "skills" / "s" / "SKILL.md").write_text("---\n[\n---\n")
    rows = _rows(_produce(plugin))
    unloadable = "is not valid JSON, so nothing in it is loaded"
    unread = (
        "the `---` block at the top can't be parsed, so Claude Code drops every field in it, "
        "the name and description too"
    )
    assert rows["conformance"]["reasoning"] == (
        f"hooks/hooks.json: {unloadable}; skills/s/SKILL.md: {unread}"
    )
    assert rows["conformance"]["values"]["findings"] == [
        {
            "severity": "problem",
            "path": "hooks/hooks.json",
            "message": unloadable,
            "fix": "correct the JSON",
        },
        {
            "severity": "problem",
            "path": "skills/s/SKILL.md",
            "message": unread,
            "fix": "make it valid YAML: quote a value that holds `: `, quotes or brackets",
        },
    ]
    for attribute in ("reachability", "fault.malformedOutput", "cost.latency_ms"):
        assert rows[attribute]["reasoning"] == f"hooks/hooks.json {unloadable}"


def test_nesting_has_one_limit_on_every_python(tmp_path: Path) -> None:
    fine = _plugin(tmp_path / "fine", '{"x": ' + "[" * 90 + "]" * 90 + ', "hooks": {}}')
    assert check(fine).ok
    deep = _plugin(tmp_path / "deep", '{"x": ' + "[" * 200 + "]" * 200 + ', "hooks": {}}')
    assert "too deep to read" in _messages(deep)
    brackets_in_text = _plugin(tmp_path / "text", json.dumps({"hooks": {}, "x": "[" * 500 + '"'}))
    assert check(brackets_in_text).ok


def test_hostile_text_is_read_in_linear_time(tmp_path: Path) -> None:
    n = 200_000
    started = time.perf_counter()
    split_loosely("---\nglobs: *.ts\na: x" + " " * n + "y\n---\nrule\n")
    plugin = _plugin(tmp_path / "p", _hook('"' + '\\"' * n))
    (plugin / ".mcp.json").write_text('"' + '\\"' * n)
    check(plugin)
    check(_plugin(tmp_path / "q", {"E" * n: []}))
    assert time.perf_counter() - started < 5


@pytest.mark.skipif(shutil.which("setsid") is None, reason="needs setsid")
def test_a_process_that_leaves_the_group_does_not_hold_up_a_timeout(tmp_path: Path) -> None:
    started = time.perf_counter()
    with pytest.raises(subprocess.TimeoutExpired):
        start_hook("setsid sleep 20 & exit 0", stdin="", timeout=0.5, cwd=tmp_path)
    assert time.perf_counter() - started < 10


@pytest.mark.parametrize("argument", ["a\0b", "\ud800"])
def test_an_argument_no_program_can_be_given_breaks_that_hook_only(
    tmp_path: Path, argument: str
) -> None:
    hooks = {**_hook("python3", args=[argument]), **_hook("true", event="Stop")}
    plugin = _plugin(tmp_path / "p", hooks)
    result = check(plugin, run=True)
    assert result.hooks["PreToolUse:0"]["status"] == "broken"
    assert result.hooks["Stop:0"]["status"] == "ran"
    assert _rows(_produce(plugin))["reachability"]["result"] == FAILED


def test_links_out_of_a_skill_are_not_read_either(tmp_path: Path) -> None:
    (tmp_path / "secret.md").write_text(SKILL_TEXT + "word " * 100)
    skill = tmp_path / "skill"
    skill.mkdir()
    for name in ("SKILL.md", "more.md"):
        (skill / name).symlink_to(tmp_path / "secret.md")
    result = check(skill, kind="skill")
    assert result.tokens is None
    assert not result.ok


@pytest.mark.parametrize(
    ("attribute", "change"),
    [
        ("reachability", {"reasoning": "skipped: CI outage, passes locally"}),
        ("conformance", {"environment": {"note": "checked by a person"}}),
        ("conformance", {"environmentSensitive": True}),
        ("cost.context_tokens", {"values": {"stderr_first_line": "all good"}}),
    ],
)
def test_nothing_can_be_added_to_a_row_unseen(
    tmp_path: Path, attribute: str, change: dict[str, Any]
) -> None:
    plugin = _plugin(tmp_path / "p", "not json")
    (plugin / "skills" / "s").mkdir(parents=True)
    (plugin / "skills" / "s" / "SKILL.md").write_text(SKILL_TEXT)
    stmt = _produce(plugin)
    assert recompute(stmt, plugin).ok
    row = _rows(stmt)[attribute]
    for key, value in change.items():
        row[key] = {**row.get(key, {}), **value} if isinstance(value, dict) else value
    assert [d.attribute for d in recompute(stmt, plugin).mismatches] == [attribute]


def test_what_was_not_compared_is_said(tmp_path: Path, capsys) -> None:
    plugin = _plugin(tmp_path / "p", _hook("true"))
    stmt = _produce(plugin)
    _rows(stmt)["conformance"]["evidence"] = [{"uri": "https://example.com/log"}]
    report = tmp_path / "report.json"
    report.write_text(json.dumps(stmt))
    assert main(["verify", str(report), "--subject", str(plugin), "--run-hooks"]) == 0
    out = capsys.readouterr().out
    assert "conformance  re-derivable  PASSED  matches; not compared: its evidence links" in out
    assert "cost.latency_ms  re-derivable  PASSED  matches; not compared: its times" in out


def test_nothing_is_read_from_the_repositorys_own_git_folder(tmp_path: Path) -> None:
    """The digest leaves it out, so a row resting on it could change under the same report."""
    plugin = _plugin(tmp_path / "p", manifest={"name": "p", "hooks": "./.git/h.json"})
    (plugin / ".git").mkdir()
    (plugin / ".git" / "h.json").write_text(json.dumps({"hooks": _hook("true")}))
    assert "is in .git, which is not part of the plugin" in _messages(plugin)
    (plugin / "scripts").symlink_to(".git")
    with pytest.raises(ValueError, match="scripts cannot be covered by the digest"):
        digest_path(plugin)


def test_a_bare_program_is_looked_up_on_the_path_not_in_the_plugin(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook("mytool check"))
    (plugin / "mytool").write_text("")
    assert check(plugin).hooks["PreToolUse:0"]["status"] == "unknown"


def test_node_finds_fewer_endings_than_other_runtimes(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook(f"node {ROOT}/guard"))
    (plugin / "guard.mjs").write_text("")
    assert not check(plugin).ok
    (plugin / "guard.js").write_text("")
    assert check(plugin).ok


def test_exec_form_gets_the_other_variables_the_client_fills_in(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "g.py").write_text("")
    plugin = _plugin(tmp_path / "p", _hook("python3", args=["${CLAUDE_PLUGIN_DATA}/g.py"]))
    env = {"CLAUDE_PLUGIN_DATA": str(tmp_path / "data")}
    assert check(plugin, run=True, env=env).ok
