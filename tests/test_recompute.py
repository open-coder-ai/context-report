"""`verify --subject` derives the rows again; a report that disagrees with its artifact fails."""

from __future__ import annotations

import copy
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from context_report.cli import main
from context_report.produce.run import produce_statement
from context_report.recompute import MAX_SAMPLES, recompute

ALLOW = "import sys\nsys.stdin.read()\n"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    root = tmp_path / "plugin"
    (root / "skills" / "s").mkdir(parents=True)
    (root / "skills" / "s" / "SKILL.md").write_text(
        "---\nname: s\ndescription: d\n---\nbody text\n"
    )
    (root / "hooks").mkdir()
    (root / "guard.py").write_text(ALLOW)
    command = "python3 ${CLAUDE_PLUGIN_ROOT}/guard.py"
    hooks = {"PreToolUse": [{"hooks": [{"type": "command", "command": command}]}]}
    (root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": hooks}))
    return root


@pytest.fixture
def report(plugin: Path) -> dict:
    return produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=2)


def _row(stmt: dict, attribute: str) -> dict:
    return next(r for r in stmt["predicate"]["attributes"] if r["attribute"] == attribute)


def _verify(tmp_path: Path, stmt: dict, plugin: Path, *flags: str) -> int:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(stmt))
    return main(["verify", str(path), "--subject", str(plugin), *flags])


def test_an_honest_report_matches_in_another_checkout(report: dict, plugin: Path) -> None:
    elsewhere = plugin.parent / "clone" / "plugin"
    shutil.copytree(plugin, elsewhere)
    result = recompute(report, elsewhere, run_hooks=True)
    assert result.ok, [d.attribute for d in result.mismatches]
    assert result.not_recomputed == {}
    assert len(result.diffs) == 10, "every re-derivable row"


def test_without_leave_no_hook_runs_and_those_rows_are_named(report: dict, plugin: Path) -> None:
    marker = plugin.parent / "ran"
    (plugin / "guard.py").write_text(f"open({str(marker)!r}, 'w')\n")
    result = recompute(report, plugin)
    assert not marker.exists()
    assert set(result.not_recomputed) == {
        "reachability",
        "fault.malformedOutput",
        "cost.latency_ms",
    }
    assert all("--run-hooks" in why for why in result.not_recomputed.values())


def _fewer_tokens(stmt: dict) -> None:
    row = _row(stmt, "cost.context_tokens")
    row["measurement"].update(mean=1, min=1, max=1)


def _fewer_tokens_called_environment(stmt: dict) -> None:
    """A row cannot buy itself a looser comparison by calling itself environment-sensitive."""
    _fewer_tokens(stmt)
    _row(stmt, "cost.context_tokens").update(
        environmentSensitive=True, environment={"platform": "x", "cpu_count": 1}
    )


def _unmeasured_as_passed(stmt: dict) -> None:
    row = _row(stmt, "decision")
    row["result"] = "PASSED"
    row.pop("reasoning")


def _other_values(stmt: dict) -> None:
    _row(stmt, "cost.context_tokens")["values"]["onInvoke"] = 0


def _other_hash(stmt: dict) -> None:
    _row(stmt, "conformance")["inputHash"] = "sha256:" + "0" * 64


def _row_left_out(stmt: dict) -> None:
    rows = stmt["predicate"]["attributes"]
    rows.remove(_row(stmt, "conformance"))


@pytest.mark.parametrize(
    ("tamper", "says"),
    [
        (_fewer_tokens, "report says 1, the artifact gives 6"),
        (_fewer_tokens_called_environment, "cost.context_tokens"),
        (_unmeasured_as_passed, "report says PASSED, the artifact gives NotAvailable"),
        (_other_values, "its values differ"),
        (_other_hash, "computed from other inputs"),
        (_row_left_out, "conformance: the report leaves this row out"),
    ],
)
def test_a_tampered_report_fails(
    report: dict, plugin: Path, capsys, tamper: Callable[[dict], None], says: str
) -> None:
    tmp_path = plugin.parent
    assert _verify(tmp_path, report, plugin) == 0
    capsys.readouterr()
    forged = copy.deepcopy(report)
    tamper(forged)
    assert _verify(tmp_path, forged, plugin) == 1
    assert says in capsys.readouterr().out


def test_a_false_hook_result_is_caught_once_hooks_may_run(
    tmp_path: Path, report: dict, plugin: Path, capsys
) -> None:
    _row(report, "reachability")["result"] = "FAILED"
    assert _verify(tmp_path, report, plugin) == 0
    assert "reachability  re-derivable  FAILED  not recomputed" in capsys.readouterr().out
    assert _verify(tmp_path, report, plugin, "--run-hooks") == 1
    assert "report says FAILED, the artifact gives PASSED" in capsys.readouterr().out


def test_another_version_of_the_tool_is_named_as_a_likely_cause(
    tmp_path: Path, report: dict, plugin: Path, capsys
) -> None:
    _fewer_tokens(report)
    report["predicate"]["producer"]["version"] = {"context-report": "0.0.9"}
    assert _verify(tmp_path, report, plugin) == 1
    assert "made by context-report 0.0.9" in capsys.readouterr().out


def test_a_command_named_only_by_the_report_is_never_run(tmp_path: Path) -> None:
    subject = tmp_path / "hook"
    subject.mkdir()
    (subject / "h.py").write_text(ALLOW)
    marker = tmp_path / "ran"
    stmt = produce_statement(
        subject=subject,
        subject_kind="hook",
        target="claude_code",
        hook_command=f"python3 {subject}/h.py",
        n=1,
    )
    _row(stmt, "reachability")["conditions"]["command"] = f"touch {marker}"
    result = recompute(stmt, subject, run_hooks=True)
    assert not marker.exists()
    assert "only the report names the command" in result.refused["reachability"]
    assert not result.ok, "the caller asked for every row, and this one rests on the report"
    assert recompute(stmt, subject).ok


def test_a_report_on_one_hook_is_confirmed_by_who_knows_the_command(tmp_path: Path, capsys) -> None:
    subject = tmp_path / "hook"
    subject.mkdir()
    (subject / "h.py").write_text(ALLOW)
    command = f"python3 {subject}/h.py"
    how = {"subject": subject, "subject_kind": "hook", "target": "claude_code"}
    stmt = produce_statement(**how, hook_command=command, n=1)
    result = recompute(stmt, subject, run_hooks=True, hook_command=command)
    assert result.ok
    assert not result.not_recomputed
    other = recompute(stmt, subject, run_hooks=True, hook_command="python3 /gone.py")
    assert "reachability" in {d.attribute for d in other.mismatches}
    path = tmp_path / "r.json"
    path.write_text(json.dumps(stmt))
    line = ["verify", str(path), "--subject", str(subject), "--hook-command", command]
    assert main([*line, "--run-hooks"]) == 0
    assert main(line) == 2
    assert "--hook-command needs --run-hooks" in capsys.readouterr().err


def test_a_report_cannot_ask_for_endless_samples(report: dict, plugin: Path) -> None:
    _row(report, "cost.latency_ms")["conditions"]["n"] = MAX_SAMPLES + 1
    result = recompute(report, plugin, run_hooks=True)
    assert "more than the 1000 allowed" in result.refused["cost.latency_ms"]
    assert not result.ok


def test_json_output_carries_the_recomputation(
    tmp_path: Path, report: dict, plugin: Path, capsys
) -> None:
    assert _verify(tmp_path, report, plugin, "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["recomputation"]["ok"] is True
    assert doc["ok"] is True


def test_without_a_subject_the_output_says_nothing_was_checked(
    tmp_path: Path, report: dict, capsys
) -> None:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    assert main(["verify", str(path)]) == 0
    assert "no row was checked against the artifact" in capsys.readouterr().out


OLD_REPORT = Path(__file__).parent / "fixtures" / "report-0.5.0.json"
OLD_FILES = {
    ".claude-plugin/plugin.json": '{"name": "p", "version": "1.0.0", "description": "d"}\n',
    "agents/a.md": "---\nname: a\ndescription: Does a\ntools: Read\n---\nword word\n",
    "skills/s/SKILL.md": "---\nname: s\ndescription: Does s\n---\nSee more.md.\n",
    "skills/s/more.md": "word word word\n",
}


@pytest.fixture
def old_plugin(tmp_path: Path) -> Path:
    for name, text in OLD_FILES.items():
        path = tmp_path / "p" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    return tmp_path / "p"


def test_a_report_the_released_0_5_0_made_is_still_checked(
    tmp_path: Path, old_plugin: Path, capsys
) -> None:
    old = json.loads(OLD_REPORT.read_text("utf-8"))
    assert old["predicate"]["producer"]["version"]["context-report"] == "0.5.0"
    assert _verify(tmp_path, old, old_plugin) == 0
    said = capsys.readouterr().out
    assert "matches; counted the old way: names and descriptions" in said
    assert recompute(old, old_plugin).noted.keys() == {"cost.context_tokens"}
    _fewer_tokens(old)
    assert _verify(tmp_path, old, old_plugin) == 1, "the old way is a way to count, not a pass"


def test_a_row_can_not_name_a_way_of_counting_of_its_own(
    tmp_path: Path, old_plugin: Path, capsys
) -> None:
    for surface in ("nothing", "always-on-as-listed", ["always-on"], None):
        old = json.loads(OLD_REPORT.read_text("utf-8"))
        _row(old, "cost.context_tokens")["conditions"]["surface"] = surface
        assert _verify(tmp_path, old, old_plugin) == 1
        assert "counted the old way" not in capsys.readouterr().out
