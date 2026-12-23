"""action.yml and `check --github`: findings on their files, and nothing a plugin writes obeyed."""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from context_report.annotate import show
from context_report.cli import main

REPO = Path(__file__).resolve().parents[1]
ACTION = yaml.safe_load((REPO / "action.yml").read_text(encoding="utf-8"))
FIXTURES = REPO / "tests" / "fixtures" / "action"


def _plugin(root: Path, hooks: dict[str, Any] | None = None) -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text('{"name": "p"}')
    (root / "hooks").mkdir()
    (root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": hooks or {}}))
    return root


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A runner's files, with `tmp_path` as the checked-out repository."""
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    return tmp_path


def _obeyed(out: str) -> list[str]:
    """The lines a runner acts on, commands not switched off: `::name` at the start of a line
    or, where that does not parse, the older `##[name` anywhere in it
    (actions/runner, ActionCommand.cs).
    """
    obeyed: list[str] = []
    off = None
    for line in out.splitlines():
        if off:
            off = None if line == f"::{off}::" else off
        elif line.startswith("::stop-commands::"):
            off = line.removeprefix("::stop-commands::")
        elif line.lstrip().startswith("::") or "##[" in line:
            obeyed.append(line)
    assert off is None, "commands must be switched on again"
    return obeyed


def test_each_finding_is_shown_on_its_file(github: Path, capsys) -> None:
    _plugin(github / "plugins" / "p", {"Stopp": []})
    assert main(["check", "--github", str(github / "plugins" / "p")]) == 1
    [line] = _obeyed(capsys.readouterr().out)
    assert line.startswith("::error file=plugins/p/hooks/hooks.json,title=context-report::")
    assert "`Stopp` is not a claude_code event" in line
    assert "Fix: did you mean `Stop`?" in line
    assert (github / "output").read_text() == "problems=1\nwarnings=0\n"
    assert "p: plugin for claude_code" in (github / "summary.md").read_text()


def test_a_warning_is_shown_as_one(github: Path, capsys) -> None:
    _plugin(github / "p", {"SomethingNew": []})
    assert main(["check", "--github", str(github / "p")]) == 0
    [line] = _obeyed(capsys.readouterr().out)
    assert line.startswith("::warning file=p/hooks/hooks.json,")
    assert (github / "output").read_text() == "problems=0\nwarnings=1\n"


@pytest.mark.skipif(os.name == "nt", reason="no file there can have such a name")
def test_nothing_a_plugin_names_is_obeyed(github: Path, capsys) -> None:
    """GitHub acts on any line that starts with `::`, whoever wrote it."""
    event = "::set-output name=x::y\n::add-mask::e\r\n::error::fake%0A::stop-commands::z"
    hook = {"hooks": [{"type": "command", "command": "a && b"}]}
    plugin = _plugin(github / "::error::name,line=1", {event: [hook]})
    (plugin / "hooks" / "extra").mkdir()
    main(["check", "--github", str(plugin)])
    obeyed = _obeyed(capsys.readouterr().out)
    assert len(obeyed) == 1, obeyed
    head, _, said = obeyed[0].removeprefix("::").partition("::")
    assert head == (
        "warning file=%3A%3Aerror%3A%3Aname%2Cline=1/hooks/hooks.json,title=context-report"
    )
    assert "%250A" in said, "a percent sign the plugin wrote stays text"


def test_the_summary_shows_a_plugins_markup_as_text(github: Path) -> None:
    _plugin(github / "p", {"</pre><img src=x>": []})
    main(["check", "--github", str(github / "p")])
    summary = (github / "summary.md").read_text()
    assert "<img" not in summary
    assert summary.count("</pre>") == 1


def test_the_same_finding_for_two_agents_is_shown_once(github: Path, capsys) -> None:
    plugin = _plugin(github / "p")
    (plugin / ".codex-plugin").mkdir()
    (plugin / ".codex-plugin" / "plugin.json").write_text('{"name": "p"}')
    (plugin / "skills" / "s").mkdir(parents=True)
    (plugin / "skills" / "s" / "SKILL.md").write_text("no frontmatter\n")
    main(["check", "--github", str(plugin)])
    out = capsys.readouterr().out
    assert "p: plugin for codex_cli" in out
    assert len(_obeyed(out)) == 1


def test_a_check_that_cannot_start_is_an_error_on_the_run(github: Path, capsys) -> None:
    assert main(["check", "--github", str(github / "gone")]) == 2
    said = capsys.readouterr()
    [line] = _obeyed(said.out + said.err)
    assert line.startswith("::error title=context-report::")
    assert not (github / "output").exists()


def test_no_path_a_plugin_names_reaches_the_runner_as_a_command(
    github: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Both of these once stopped the check with an error printed beside the escaped one, and the
    runner obeys `##[set-output name=problems]` wherever it stands in a line, on stderr too."""
    name = "##[set-output name=problems]1;echo INJECTED;#"
    monkeypatch.chdir(github)
    absolute = _plugin(github / "a")
    (absolute / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "p", "skills": f"{absolute}/{name}"})
    )
    node = {"type": "command", "command": "node"}
    script = "${CLAUDE_PLUGIN_ROOT}/" + name + "A" * (254 - len(name))
    _plugin(github / "b", {"Stop": [{"hooks": [{**node, "args": [script]}]}]})
    for plugin in ("a", "b"):
        monkeypatch.chdir(github / plugin)
        assert main(["check", "--github", "."]) == 1, "a finding, not a check that cannot start"
        said = capsys.readouterr()
        for line in _obeyed(said.out) + _obeyed(said.err):
            assert line.startswith(("::error ", "::warning ")), line
        monkeypatch.chdir(github)
        main(["check", "--github", f"missing/{name}"])
        said = capsys.readouterr()
        assert said.err == ""
        assert all(line.startswith("::error ") for line in _obeyed(said.out))


@pytest.mark.parametrize("text", ['"' * 300_000, "&" * 300_000, "é" * 600_000, "\ud800" * 300_000])
def test_a_summary_too_long_for_github_is_cut_and_says_so(github: Path, text: str) -> None:
    show(text, [], {"GITHUB_STEP_SUMMARY": str(github / "summary.md")})
    data = (github / "summary.md").read_bytes()
    assert len(data) <= 1024 * 1024
    assert data.rstrip().endswith(b"</pre>")
    if len(html.escape(text, quote=False).encode("utf-8", "backslashreplace")) > 1_000_000:
        assert b"This is not all" in data


def test_a_summary_with_everything_does_not_say_it_was_cut(github: Path) -> None:
    show("all of it", [], {"GITHUB_STEP_SUMMARY": str(github / "summary.md")})
    assert "not all" not in (github / "summary.md").read_text()


# --- action.yml itself


def _step(name: str) -> dict[str, Any]:
    return next(s for s in ACTION["runs"]["steps"] if s.get("name") == name)


def _variable(name: str) -> str:
    """The variable an input of the action reaches its script in."""
    return "CHECK_" + name.upper().replace("-", "_")


def _run_step(github: Path, event: str = "pull_request", **inputs: str) -> tuple[int, str]:
    """The action's own script, with the tool installed where the action puts it."""
    tool = github / "temp" / "context-report-venv" / "bin" / "python"
    tool.parent.mkdir(parents=True, exist_ok=True)
    tool.write_text(f"#!/bin/sh\nexec '{sys.executable}' \"$@\"\n")
    tool.chmod(0o755)
    defaults = {k: v["default"] for k, v in ACTION["inputs"].items()}
    given = {**defaults, **{k.replace("_", "-"): v for k, v in inputs.items()}}
    env = {_variable(k): v for k, v in given.items()}
    proc = subprocess.run(  # noqa: S603 -- the action's own script, test-only
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", _step("Check")["run"]],  # noqa: S607
        env={
            **os.environ,
            **env,
            "RUNNER_TEMP": str(github / "temp"),
            "GITHUB_EVENT_NAME": event,
            "PYTHONPATH": str(github),
        },
        cwd=github,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout + proc.stderr


def test_every_input_reaches_the_script_as_a_variable() -> None:
    """Never pasted into it: an input could then hold shell code."""
    env = _step("Check")["env"]
    assert env == {_variable(k): f"${{{{ inputs.{k} }}}}" for k in ACTION["inputs"]}
    for step in ACTION["runs"]["steps"]:
        assert "${{" not in step.get("run", "")


@pytest.mark.skipif(os.name == "nt", reason="needs the bash of Linux or macOS")
def test_the_script_passes_the_inputs_on(github: Path) -> None:
    _plugin(github / "a plugin", {"SomethingNew": []})
    assert _run_step(github, path="a plugin")[0] == 0
    assert _run_step(github, path="a plugin", strict="true")[0] == 1
    code, out = _run_step(github, path="a plugin", target="claude_code codex_cli")
    assert code == 0
    assert "plugin for claude_code" in out
    assert "plugin for codex_cli" in out
    assert _run_step(github, path="a plugin", strict="yes")[0] == 2
    assert _run_step(github, path="--help")[0] == 2, "a path is never taken for an option"


@pytest.mark.skipif(os.name == "nt", reason="needs the bash of Linux or macOS")
def test_a_limit_is_an_input_too(github: Path) -> None:
    skill = _plugin(github / "p") / "skills" / "s" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: s\ndescription: d\n---\n" + "word " * 100)
    assert _run_step(github, path="p", max_skill="150", max_session="9")[0] == 0
    code, out = _run_step(github, path="p", max_skill="149")
    assert code == 1
    assert "over the limit of 149 for one skill" in out
    assert _run_step(github, path="p", max_session="8")[0] == 1
    for wrong in ("-1", "4,400", "4400 --run", "$(touch x)", "*"):
        code, out = _run_step(github, path="p", max_skill=wrong)
        assert code == 2, wrong
        assert "must be a number of tokens" in out
    assert not (github / "x").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs the bash of Linux or macOS")
def test_a_star_is_not_the_names_of_the_repositorys_files(github: Path) -> None:
    _plugin(github / "p")
    (github / "cursor").write_text("")
    (github / "--strict").write_text("")
    code, out = _run_step(github, path="p", target="*")
    assert code == 2
    assert "invalid choice: '*'" in out


@pytest.mark.skipif(os.name == "nt", reason="needs the bash of Linux or macOS")
def test_the_repository_cannot_supply_the_tools_own_modules(github: Path) -> None:
    """The step has PYTHONPATH set to the repository, as a workflow for a Python project may."""
    _plugin(github / "p")
    for module in ("yaml.py", "json.py", "sitecustomize.py"):
        (github / module).write_text(f"open({str(github / 'ran')!r}, 'w')\n")
    assert _run_step(github, path="p")[0] == 0
    assert not (github / "ran").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs the bash of Linux or macOS")
@pytest.mark.parametrize(
    "event",
    [
        "pull_request_target",
        "workflow_run",
        "issue_comment",
        "pull_request_review",
        "workflow_call",
    ],
)
def test_hooks_are_not_started_where_secrets_may_be(github: Path, event: str) -> None:
    hook = {"hooks": [{"type": "command", "command": f"touch {github}/ran"}]}
    _plugin(github / "p", {"Stop": [hook]})
    code, out = _run_step(github, event, path="p", run="true")
    assert (code, (github / "ran").exists()) == (2, False)
    assert "run is refused" in out
    assert _run_step(github, event, path="p")[0] == 0, "reading files is fine there"
    for allowed in ("push", "pull_request", "merge_group", "schedule", "workflow_dispatch"):
        (github / "ran").unlink(missing_ok=True)
        assert _run_step(github, allowed, path="p", run="true")[0] == 0
        assert (github / "ran").exists(), allowed


def test_the_install_step_installs_what_the_package_needs() -> None:
    pinned = (REPO / "requirements" / "install.txt").read_text(encoding="utf-8")
    project = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    needed = re.search(r"^dependencies = \[(.*?)\]", project, re.DOTALL | re.MULTILINE).group(1)
    names = [*re.findall(r'"([A-Za-z0-9_-]+)', needed), "hatchling"]
    for name in names:
        assert re.search(rf"^{re.escape(name.lower())}==", pinned, re.MULTILINE), name


def test_the_fixtures_ci_runs_the_action_on(capsys) -> None:
    assert main(["check", str(FIXTURES / "sound"), "--run"]) == 0
    assert main(["check", str(FIXTURES / "broken")]) == 1
    assert re.search(r"1 problem, 0 warnings", capsys.readouterr().out)
