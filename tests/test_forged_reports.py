"""A report is written by the person who gains from it: every way found to make a false one pass."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from context_report.cli import main
from context_report.produce.cost import count_tokens
from context_report.produce.run import produce_statement
from context_report.recompute import MAX_SAMPLES
from context_report.statement import SUBJECT_KINDS, digest_path
from context_report.verify import verify_statement

ROOT = "${CLAUDE_PLUGIN_ROOT}"


def _plugin(root: Path, command: str, script: str | None = None) -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text('{"name": "p"}')
    (root / "hooks").mkdir()
    hook = {"hooks": [{"type": "command", "command": command}]}
    (root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [hook]}}))
    if script is not None:
        (root / "h.sh").write_text("#!/bin/sh\n" + script)
        (root / "h.sh").chmod(0o755)
    return root


def _produce(plugin: Path, kind: str = "plugin", **kw: Any) -> dict[str, Any]:
    return produce_statement(subject=plugin, subject_kind=kind, target="claude_code", n=1, **kw)


def _row(stmt: dict[str, Any], attribute: str) -> dict[str, Any]:
    return next(r for r in stmt["predicate"]["attributes"] if r["attribute"] == attribute)


def _verify(stmt: Any, plugin: Path, *flags: str) -> int:
    path = plugin.parent / "report.json"
    path.write_text(json.dumps(stmt))
    return main(["verify", str(path), "--subject", str(plugin), *flags])


@pytest.fixture
def sound(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    plugin = _plugin(tmp_path / "p", f'"{ROOT}/h.sh"', "cat > /dev/null\n")
    return plugin, _produce(plugin)


def test_an_honest_report_passes(sound: tuple[Path, dict]) -> None:
    plugin, stmt = sound
    assert _verify(stmt, plugin) == 0
    assert _verify(stmt, plugin, "--run-hooks") == 0


def test_asking_for_too_many_runs_does_not_switch_the_hooks_off(
    sound: tuple[Path, dict], capsys
) -> None:
    plugin, stmt = sound
    _row(stmt, "reachability")["result"] = "FAILED"  # false: this hook starts
    assert _verify(stmt, plugin, "--run-hooks") == 1
    _row(stmt, "cost.latency_ms")["conditions"]["n"] = MAX_SAMPLES + 1
    assert _verify(stmt, plugin, "--run-hooks") == 1
    out = capsys.readouterr().out.split("recomputed")[-1]
    assert "reachability: report says FAILED, the artifact gives PASSED" in out
    assert f"asks for {MAX_SAMPLES + 1} runs" in out


def test_asking_for_too_many_runs_is_refused_even_in_a_true_report(
    sound: tuple[Path, dict],
) -> None:
    plugin, stmt = sound
    _row(stmt, "cost.latency_ms")["conditions"]["n"] = MAX_SAMPLES + 1
    assert _verify(stmt, plugin, "--run-hooks") == 1


@pytest.mark.parametrize("manifest", [True, False])
@pytest.mark.parametrize("kind", sorted(set(SUBJECT_KINDS) - {"plugin"}))
def test_a_plugin_cannot_be_reported_as_something_nobody_can_check(
    tmp_path: Path, capsys, kind: str, manifest: object
) -> None:
    plugin = _plugin(tmp_path / "p", f'"{ROOT}/gone.sh"')
    (plugin / "SKILL.md").write_text("---\nname: s\ndescription: Does it.\n---\nx\n")
    if not manifest:
        (plugin / ".claude-plugin" / "plugin.json").unlink()
    stmt = _produce(plugin, kind, hook_command="true" if kind == "hook" else None)
    assert _row(stmt, "reachability")["result"] != "FAILED", "the lie: this hook cannot start"
    for flags in ((), ("--run-hooks",)):
        assert _verify(stmt, plugin, *flags) == 1
        said = capsys.readouterr().out
        assert f"the artifact is a plugin; the report names another kind: {kind}" in said


def test_a_missing_script_shows_without_running_anything(tmp_path: Path) -> None:
    """`check` said broken while the report's own conformance row said PASSED."""
    plugin = _plugin(tmp_path / "p", f'sh "{ROOT}/gone.sh"')
    stmt = _produce(plugin)
    assert _row(stmt, "conformance")["result"] == "FAILED"
    lie = copy.deepcopy(stmt)
    _row(lie, "conformance")["result"] = "PASSED"
    _row(lie, "reachability")["result"] = "PASSED"
    assert _verify(lie, plugin) == 1


def test_losing_the_execute_permission_is_noticed(sound: tuple[Path, dict]) -> None:
    """The digest does not cover it, because archives and Windows do not keep it; the rows do."""
    plugin, stmt = sound
    before = digest_path(plugin)
    (plugin / "h.sh").chmod(0o644)
    assert digest_path(plugin) == before
    assert _verify(stmt, plugin) == 1


def test_a_second_row_for_the_same_fact_is_refused(sound: tuple[Path, dict], capsys) -> None:
    plugin, stmt = sound
    stmt["predicate"]["attributes"].append(
        {"attribute": "efficacy", "basis": "claimed", "result": "PASSED"}
    )
    assert _verify(stmt, plugin) == 1
    assert "more than one `efficacy` row" in capsys.readouterr().out


def test_a_second_subject_is_refused(sound: tuple[Path, dict]) -> None:
    plugin, stmt = sound
    stmt["subject"].append({"name": "other", "digest": {"sha256": "0" * 64}})
    result = verify_statement(stmt, subject_path=str(plugin))
    assert not result.ok
    assert result.subject_digest_matches is False


def test_a_name_in_the_report_cannot_write_a_line_of_its_own(
    sound: tuple[Path, dict], capsys
) -> None:
    plugin, stmt = sound
    stmt["subject"][0]["name"] = "p\nreachability  re-derivable  PASSED  matches\n\x1b[2J"
    stmt["predicate"]["target"]["name"] = "claude_code"
    _verify(stmt, plugin)
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("p\\nreachability")
    assert "\x1b" not in out


def test_an_unreadable_report_cannot_write_to_the_terminal(tmp_path: Path, capsys) -> None:
    assert main(["verify", str(tmp_path / "\x1b[2J.json")]) == 2
    assert "\x1b" not in capsys.readouterr().err


def test_verifying_and_measuring_leave_the_real_plugin_alone(tmp_path: Path) -> None:
    script = 'cat > /dev/null; touch "$CLAUDE_PLUGIN_ROOT/written"\n'
    plugin = _plugin(tmp_path / "p", f'"{ROOT}/h.sh"', script)
    stmt = _produce(plugin)
    assert not (plugin / "written").exists()
    assert _verify(stmt, plugin, "--run-hooks") == 0
    assert not (plugin / "written").exists()


def test_a_report_holds_no_folder_and_no_value_of_this_machine(tmp_path: Path) -> None:
    """Reports are made to be published."""
    plugin = _plugin(tmp_path / "alice" / "p", f'"{ROOT}/h.sh"', "cat > /dev/null\n")
    text = json.dumps(_produce(plugin, env={"API_TOKEN": "hunter2"}))
    assert "alice" not in text
    assert "hunter2" not in text
    assert '"API_TOKEN": "<given>"' in text


def test_the_digest_is_what_a_shell_computes(tmp_path: Path) -> None:
    """`a-b` sorts before `a/b` by bytes; sorting by folder first gave another digest."""
    import hashlib  # noqa: PLC0415 -- the independent computation

    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b").write_text("1")
    (tmp_path / "a-b").write_text("2")
    lines = "".join(
        f"{name}\0{hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()}\n"
        for name in ("a-b", "a/b")
    )
    assert digest_path(tmp_path) == hashlib.sha256(lines.encode()).hexdigest()


@pytest.mark.parametrize("n", [1, 2, 20])
@pytest.mark.parametrize("script", [None, "exit 1\n", "cat > /dev/null\n"])
def test_an_honest_report_passes_however_bad_its_news(
    tmp_path: Path, n: int, script: str | None
) -> None:
    """A report on a broken hook was refused unless its hooks had been timed exactly once."""
    plugin = _plugin(tmp_path / "p", f'"{ROOT}/h.sh"', script)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=n)
    assert _verify(stmt, plugin, "--run-hooks") == 0


def test_an_honest_report_on_a_server_nobody_started_passes(tmp_path: Path) -> None:
    server = tmp_path / "server"
    server.mkdir()
    (server / "server.py").write_text("0\n")
    stmt = _produce(server, "mcp-server")
    for flags in ((), ("--run-hooks",)):
        assert _verify(stmt, server, *flags) == 0
    _row(stmt, "reachability").update(result="PASSED")
    assert _verify(stmt, server, "--run-hooks") == 1


@pytest.mark.parametrize("name", ["hooks.json", "plugin.json"])
def test_a_file_that_is_not_this_agents_does_not_make_a_skill_a_plugin(
    tmp_path: Path, name: str
) -> None:
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: s\ndescription: Does it.\n---\nx\n")
    (skill / name).write_text('{"name": "something-else"}')
    assert _verify(_produce(skill, "skill"), skill, "--run-hooks") == 0


def test_a_report_holds_in_a_clone_too(tmp_path: Path) -> None:
    """Git keeps no empty folder, and the digest does not see one: nor may a row."""
    plugin = _plugin(tmp_path / "p", f'"{ROOT}/h.sh"', "cat > /dev/null\n")
    manifest = '{"name": "p", "commands": "./extra", "agents": ["./more"]}'
    (plugin / ".claude-plugin" / "plugin.json").write_text(manifest)
    clone = tmp_path / "clone"
    shutil.copytree(plugin, clone)
    for folder in ("extra", "more", "skills/s", "rules", "a/b"):
        (plugin / folder).mkdir(parents=True)
    assert _verify(_produce(plugin), clone, "--run-hooks") == 0


def test_the_report_names_the_folder_it_is_in(
    sound: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(sound[0])
    assert _produce(Path("."))["subject"][0]["name"] == "p"


def test_letters_newer_than_an_interpreter_count_the_same_on_each() -> None:
    assert count_tokens("caf\u00e9 na\u00efve \u0441\u043b\u043e\u0432\u043e, x_1") == 5
    assert count_tokens("\u00abmot\u00bb") == 3
    assert count_tokens("\U00011f04\U00011f05 \U0002ebf0") == 3, "added in Unicode 15"
