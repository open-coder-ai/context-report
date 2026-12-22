"""`check --run`: does each hook really run? Started as its client would, judged by its end."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from context_report.check import check
from context_report.cli import main
from context_report.produce import payloads, start
from context_report.produce.aggregate import aggregate_latency
from context_report.produce.discover import Hook
from context_report.produce.run import produce_statement
from context_report.produce.workdir import RUNNER_VARIABLES

ROOT = "${CLAUDE_PLUGIN_ROOT}"


def _claude(root: Path, command: str, event: str = "PreToolUse", **files: str) -> Path:
    hook = {"hooks": [{"type": "command", "command": command}]}
    return _write(
        root,
        {
            ".claude-plugin/plugin.json": {"name": "p"},
            "hooks/hooks.json": {"hooks": {event: [hook]}},
            **files,
        },
    )


def _write(root: Path, files: dict[str, Any]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if isinstance(body, str) else json.dumps(body))
        if name.endswith(".sh"):
            path.chmod(0o755)
    return root


def _status(plugin: Path, hook_id: str = "PreToolUse:0", **kw: Any) -> str:
    return check(plugin, **kw).hooks[hook_id]["status"]


def _rows(plugin: Path, target: str = "claude_code") -> dict[str, dict[str, Any]]:
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target=target, n=1)
    return {r["attribute"]: r for r in stmt["predicate"]["attributes"]}


def test_a_hook_that_starts_and_crashes_is_not_said_to_work(tmp_path: Path, capsys) -> None:
    """The script is there and is found: only running it shows the missing import."""
    plugin = _claude(
        tmp_path / "p", f'python3 "{ROOT}/h.py"', **{"h.py": "import no_such_module_xyz\n"}
    )
    assert _status(plugin) == "starts"
    result = check(plugin, run=True)
    assert result.hooks["PreToolUse:0"]["status"] == "failed"
    [found] = result.findings
    assert found.severity == "warning", "a hook may fail only because the event is a test"
    assert "No module named 'no_such_module_xyz'" in found.message
    main(["check", "--run", str(plugin)])
    assert "1 found: 0 ran, 1 failed, 0 broken" in capsys.readouterr().out


@pytest.mark.parametrize(("code", "status"), [(0, "ran"), (2, "ran"), (1, "failed"), (7, "failed")])
def test_exit_2_is_an_answer_and_other_codes_are_failures(
    tmp_path: Path, code: int, status: str
) -> None:
    plugin = _claude(tmp_path / "p", f"cat > /dev/null; exit {code}")
    assert _status(plugin, run=True) == status


@pytest.mark.parametrize(
    "ending", ["|| true", "|| :", "2>/dev/null || true", "|| exit 0", "2>&1 || true;"]
)
def test_an_ending_that_hides_failure_does_not_hide_a_missing_script(
    tmp_path: Path, ending: str
) -> None:
    gone = _claude(tmp_path / "gone", f'sh "{ROOT}/gone.sh" {ending}')
    assert _status(gone) == "broken"
    there = _claude(tmp_path / "there", f'sh "{ROOT}/h.sh" {ending}', **{"h.sh": "cat >/dev/null"})
    assert _status(there) == "starts"
    assert _status(there, run=True) == "ran"


def test_a_missing_script_deep_in_a_compound_command_is_seen_when_run(tmp_path: Path) -> None:
    plugin = _claude(tmp_path / "p", f'cd / && sh "{ROOT}/gone.sh" || true')
    assert _status(plugin) == "unknown"
    assert _status(plugin, run=True) == "broken"


@pytest.mark.parametrize(
    ("command", "status"),
    [
        ("bun run {}/there.ts", "starts"),
        ("bun run --silent {}/there.ts", "starts"),
        ("bun run {}/gone.ts", "broken"),
        ("bun run build", "unknown"),
        ("deno run -A {}/gone.ts", "broken"),
    ],
)
def test_run_before_a_file_name_names_a_script(tmp_path: Path, command: str, status: str) -> None:
    plugin = _claude(tmp_path / "p", command.format(f'"{ROOT}"'), **{"there.ts": "0\n"})
    assert _status(plugin) == status


def test_a_hook_finds_the_folders_its_client_gives_it(tmp_path: Path) -> None:
    """Claude Code tells authors to keep their data in CLAUDE_PLUGIN_DATA."""
    script = '#!/bin/sh\nset -eu\nmkdir -p "$CLAUDE_PLUGIN_DATA/c"\ncd "$CLAUDE_PROJECT_DIR"\n'
    plugin = _claude(tmp_path / "p", f'"{ROOT}/h.sh"', **{"h.sh": script})
    assert _status(plugin, run=True) == "ran"
    rows = _rows(plugin)
    assert rows["cost.latency_ms"]["result"] == "PASSED"
    env = rows["reachability"]["environment"]["env"]
    assert env["CLAUDE_PLUGIN_DATA"] == "<data>"
    assert env["CLAUDE_PROJECT_DIR"] == "<project>"


def test_a_hook_sees_nothing_of_the_ci_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in RUNNER_VARIABLES:
        monkeypatch.setenv(name, str(tmp_path / name))
    script = "#!/bin/sh\nenv > /tmp/x-$$; mv /tmp/x-$$ " + f"'{tmp_path}/seen'\n"
    plugin = _claude(tmp_path / "p", f'"{ROOT}/h.sh"', **{"h.sh": script})
    check(plugin, run=True)
    seen = {line.split("=", 1)[0] for line in (tmp_path / "seen").read_text().splitlines()}
    assert not seen & set(RUNNER_VARIABLES)
    assert os.environ["GITHUB_ENV"] == str(tmp_path / "GITHUB_ENV"), "restored afterwards"
    check(plugin, run=True, env={"GITHUB_TOKEN": "given"})
    assert "GITHUB_TOKEN=given" in (tmp_path / "seen").read_text()


def test_a_hook_on_an_event_that_does_not_exist_is_not_said_to_start(tmp_path: Path) -> None:
    typo = _claude(tmp_path / "typo", "true", event="PostToolUze")
    assert _status(typo, "PostToolUze:0") == "broken"
    new = _claude(tmp_path / "new", "true", event="SomethingNew")
    assert _status(new, "SomethingNew:0") == "unknown"


# --- Copilot and Cursor: more than one pre-tool event, each with its own input


def _copilot(root: Path, event: str, command: str) -> Path:
    hooks = {"version": 1, "hooks": {event: [{"type": "command", "bash": command}]}}
    return _write(root, {"plugin.json": {"name": "p"}, "hooks.json": hooks})


def test_each_copilot_spelling_is_sent_its_own_fields() -> None:
    """https://docs.github.com/en/copilot/reference/hooks-reference, `preToolUse` / `PreToolUse`."""
    camel, _ = payloads.pre_tool_payload("copilot", "ls", cwd="/x", event="preToolUse")
    assert camel == {
        "sessionId": "context-report",
        "timestamp": 0,
        "cwd": "/x",
        "toolName": "bash",
        "toolArgs": {"command": "ls"},
    }
    pascal, _ = payloads.pre_tool_payload("copilot", "ls", cwd="/x", event="PreToolUse")
    assert pascal["hook_event_name"] == "PreToolUse"
    assert pascal["tool_input"] == {"command": "ls"}
    assert "sessionId" in payloads.event_payload("copilot", "sessionStart", cwd="/x")
    assert "session_id" in payloads.event_payload("copilot", "SessionStart", cwd="/x")


@pytest.mark.parametrize("event", ["preToolUse", "PreToolUse"])
def test_a_copilot_pre_tool_hook_is_measured_in_either_spelling(tmp_path: Path, event: str) -> None:
    rows = _rows(_copilot(tmp_path / "p", event, "cat > /dev/null"), "copilot")
    for attribute in ("reachability", "fault.malformedOutput", "cost.latency_ms"):
        assert rows[attribute]["result"] == "PASSED", attribute


def test_a_plugin_with_both_spellings_is_measured_as_a_whole(tmp_path: Path) -> None:
    hook = [{"type": "command", "bash": "cat > /dev/null"}]
    hooks = {"version": 1, "hooks": {"preToolUse": hook, "PreToolUse": hook}}
    plugin = _write(tmp_path / "p", {"plugin.json": {"name": "p"}, "hooks.json": hooks})
    rows = _rows(plugin, "copilot")
    assert set(rows["cost.latency_ms"]["values"]["perHook"]) == {"preToolUse:0", "PreToolUse:0"}
    shapes = [s["shape"] for s in rows["reachability"]["conditions"]["payload"]["shapes"]]
    assert shapes == ["copilot/preToolUse/v0.1", "copilot/PreToolUse/v0.1"]


def test_a_copilot_denial_at_the_top_level_is_a_denial(tmp_path: Path) -> None:
    said = json.dumps({"permissionDecision": "deny", "permissionDecisionReason": "no"})
    plugin = _copilot(tmp_path / "p", "preToolUse", f"cat > /dev/null; echo '{said}'")
    values = _rows(plugin, "copilot")["fault.malformedOutput"]["values"]
    assert values["wouldAllowAny"] is False


# --- several hooks on one tool call


def test_the_delay_of_a_call_is_its_own_sum_not_a_sum_of_worst_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two hooks, each slow once and never together: no call waits for both."""
    slow_last = [1] * 19 + [101]
    clock = iter([t for ms in slow_last + slow_last[::-1] for t in (0, ms / 1000)])
    monkeypatch.setattr("context_report.produce.cost.time.perf_counter", lambda: next(clock))
    done = subprocess.CompletedProcess("true", 0, "", "")
    monkeypatch.setattr("context_report.produce.cost.start_hook", lambda *_, **__: done)
    hooks = [Hook("PreToolUse", i, "true") for i in range(2)]
    total = aggregate_latency(hooks, {}, n=20, cwd=str(tmp_path), env_note=None).measurement
    assert [round(v) for v in (total.min, total.percentiles["95"], total.max)] == [2, 102, 102]


def test_a_broken_hook_on_another_event_starts_from_no_folder(tmp_path: Path) -> None:
    plugin = _claude(tmp_path / "p", "cat > /dev/null")
    hooks = json.loads((plugin / "hooks" / "hooks.json").read_text())
    gone = {"hooks": [{"type": "command", "command": f'sh "{ROOT}/gone.sh"'}]}
    hooks["hooks"]["PostToolUse"] = [gone]
    (plugin / "hooks" / "hooks.json").write_text(json.dumps(hooks))
    row = _rows(plugin)["reachability"]
    assert row["result"] == "FAILED"
    assert row["values"]["reachable_from"] == []
    assert row["values"]["unreachable_from"] == ["root", "nested", "parent", "outside"]


def test_on_windows_no_hook_is_started_and_the_reason_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    ran = tmp_path / "ran"
    (tmp_path / "p" / ".claude-plugin").mkdir(parents=True)
    (tmp_path / "p" / ".claude-plugin" / "plugin.json").write_text('{"name": "p"}')
    (tmp_path / "p" / "hooks").mkdir()
    hook = {"hooks": [{"type": "command", "command": f"touch {ran}"}]}
    (tmp_path / "p" / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {"Stop": [hook]}}))
    monkeypatch.setattr(start, "os", SimpleNamespace(name="nt"))
    assert main(["check", str(tmp_path / "p"), "--run"]) == 2
    assert "not supported on Windows yet" in capsys.readouterr().err
    assert main(["check", str(tmp_path / "p")]) == 0
    assert not ran.exists()
