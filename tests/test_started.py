"""Did a hook start? The words are those the programs print, copied from a run of each."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from context_report.check import check
from context_report.cli import main
from context_report.produce.run import produce_statement
from context_report.produce.started import ended_by_a_fault, missing

#: The words and paths of Linux and macOS; on Windows nothing is started, so nothing is read there.
posix_only = pytest.mark.skipif(os.name == "nt", reason="hooks are not started on Windows")
ROOT = "${CLAUDE_PLUGIN_ROOT}"
HERE = Path("/p")


def _ended(code: int, said: str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess("x", code, "", said)


def _plugin(root: Path, files: dict[str, str], event: str = "Stop", **handler: Any) -> Path:
    hook = {"type": "command", **handler}
    files = {
        ".claude-plugin/plugin.json": '{"name": "p"}',
        "hooks/hooks.json": json.dumps({"hooks": {event: [{"hooks": [hook]}]}}),
        **files,
    }
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755 if name.endswith((".sh", ".py")) else 0o644)
    return root


@posix_only
@pytest.mark.parametrize(
    ("code", "said", "command", "lacks"),
    [
        (2, "sh: 0: cannot open /p/gone.sh: No such file", "sh /p/gone.sh", "/p/gone.sh"),
        (127, "bash: /p/gone.sh: No such file or directory", "bash /p/gone.sh", "/p/gone.sh"),
        (127, "/bin/sh: /p/gone.sh: No such file or directory", "/p/gone.sh", "/p/gone.sh"),
        (127, "sh: 1: /p/gone.sh: not found", "/p/gone.sh", "/p/gone.sh"),
        (127, "sh: line 1: gone: command not found", "gone", "gone"),
        (127, "zsh:1: command not found: gone", "gone", "gone"),
        (126, "sh: 1: /p/h.sh: Permission denied", "/p/h.sh", "/p/h.sh"),
        (2, "sh: 1: .: cannot open /p/y.sh: No such file", ". /p/y.sh", "/p/y.sh"),
        (
            2,
            "python3: can't open file '/p/gone.py': [Errno 2] No such file or directory",
            "python3 /p/gone.py",
            "/p/gone.py",
        ),
        (
            1,
            "node:\n\nError: Cannot find module '/p/gone.js'\n  code: 'M',\n  requireStack: []",
            "node /p/gone.js",
            "/p/gone.js",
        ),
        (
            2,
            'Can\'t open perl script "/p/gone.pl": No such file or directory',
            "perl /p/gone.pl",
            "/p/gone.pl",
        ),
        (
            1,
            "ruby: No such file or directory -- /p/gone.rb (LoadError)",
            "ruby /p/gone.rb",
            "/p/gone.rb",
        ),
        (1, "Could not open input file: /p/gone.php", "php /p/gone.php", "/p/gone.php"),
        (1, 'error: Module not found "/p/gone.ts"', "bun run /p/gone.ts", "/p/gone.ts"),
        (
            1,
            "Error: Cannot find module '/p/gone.js'\n  requireStack: [ 'internal/preload' ]",
            "node -r /p/gone.js -e 0",
            "/p/gone.js",
        ),
        (
            127,
            "timeout: failed to run command '/p/gone.sh': No such file or directory",
            "timeout 5 /p/gone.sh",
            "/p/gone.sh",
        ),
        (2, "error: Failed to spawn: `/p/gone.py`", 'uv run "/p/gone.py"', "/p/gone.py"),
        (
            2,
            "python3: can't open file \"/p/it's gone.py\": [Errno 2] No such file or directory",
            'python3 "/p/it\'s gone.py"',
            "/p/it's gone.py",
        ),
        (
            2,
            "python3: can't open file '/p/my gone.py': [Errno 2] No such file or directory",
            "python3 /p/my\\ gone.py",
            "/p/my gone.py",
        ),
        (
            127,
            "/usr/bin/env: \u2018gone\u2019: No such file or directory\n"
            "/usr/bin/env: use -[v]S to pass options in shebang lines",
            "/p/h.sh",
            "gone",
        ),
        # a name put together by the shell is in the plugin, if not in the command
        (2, "sh: 0: cannot open /p/gone.sh: No such file", 'f=gone; sh "/p/$f.sh"', "/p/gone.sh"),
        (2, "sh: 1: cd: can't cd to /p/gone", "cd /p/gone && ./h.sh", "/p/gone"),
        (0, "sh: 1: guard: not found", "guard || true", "guard"),
        (0, "sh: 1: guard: not found", "guard | cat", "guard"),
        (127, "", "sh /p/gone.sh 2>/dev/null", ""),
        # hidden by what follows it
        (0, "sh: 0: cannot open /p/gone.sh: No such file", "sh /p/gone.sh || true", "/p/gone.sh"),
        (
            0,
            "python3: can't open file '/p/gone.py': [Errno 2] No such file",
            'python3 "/p/gone.py"; exit 0',
            "/p/gone.py",
        ),
        # it started: the words are its own, or about something it looked for itself
        (2, "CHANGELOG entry not found: add one", 'echo "CHANGELOG entry not found" >&2', None),
        (2, "No such file: notes.md", "sh /p/h.sh", None),
        (127, "/p/h.sh: 2: jq: not found", "sh /p/h.sh", None),
        (127, "/p/h.sh: line 2: jq: command not found", "bash /p/h.sh", None),
        (
            1,
            "Error: Cannot find module 'x'\nRequire stack:\n  requireStack: [ '/p/h.js' ]",
            "node /p/h.js",
            None,
        ),
        (0, "sh: 1: nvm: not found", "nvm use; node /p/h.js", None),
        (2, "sh: 1: nvm: not found\nrefused", "nvm use; node /p/h.js", None),
        (0, "sh: 1: cannot open /p/state: No such file", 'read -r a < "/p/state"; /p/h.sh', None),
        (0, "bash: line 1: /p/local.env: No such file or directory", ". /p/local.env; x", None),
        (0, "", "true", None),
        (1, "", "false", None),
    ],
)
def test_only_an_interpreters_own_words_about_this_hook_say_it_did_not_start(
    code: int, said: str, command: str, lacks: str | None
) -> None:
    assert missing(_ended(code, said), command, None, HERE) == lacks


@pytest.mark.parametrize(
    ("code", "said", "misspelled"),
    [
        (2, 'sh: 1: Syntax error: end of file unexpected (expecting "fi")', True),
        (2, "sh: 1: Bad substitution", True),
        (2, "/p/h.sh: line 3: syntax error: unexpected end of file", True),
        (2, "bash: -c: line 1: unexpected EOF while looking for matching `\"'", True),
        (2, "notes.py: 3: syntax error in what you wrote", False),
        (2, "refused", False),
        (0, "sh: 1: Syntax error: x", False),
    ],
)
def test_a_shell_that_cannot_read_a_script_did_not_refuse_an_action(
    code: int, said: str, misspelled: object
) -> None:
    assert ended_by_a_fault(_ended(code, said), "sh /p/h.sh", None, HERE) is misspelled


@pytest.mark.parametrize(
    ("command", "status"),
    [
        ('echo "CHANGELOG entry not found: add one" >&2; exit 2', "ran"),
        (f'sh "{ROOT}/lacks.sh"', "failed"),
        (f'sh "{ROOT}/typo.sh"', "failed"),
        (f'python3 "{ROOT}/zizx-check.py"', "failed"),
        (f'"{ROOT}/silent.sh"', "failed"),
        (f'"{ROOT}/lacks-its-helper.sh"', "failed"),
        (f'"{ROOT}/no-program.sh"', "broken"),
        ('echo "not started: the server is already running" >&2', "ran"),
        ('echo "lint: syntax error in app.py" >&2; exit 2', "ran"),
        (f'f=gone; sh "{ROOT}/$f.sh"', "broken"),
        ("no-such-guard-xyz || true", "broken"),
        (f'cd "{ROOT}" && ./gone.sh || true', "broken"),
        ('echo "oops', "broken"),
        (f'python3 "{ROOT}/gone.py"; exit 0', "broken"),
        (f'python3 "{ROOT}/gone.py" | cat', "broken"),
        ("definitely-not-a-program-xyz", "broken"),
    ],
)
def test_what_running_a_hook_says(tmp_path: Path, command: str, status: str) -> None:
    files = {
        "lacks.sh": "echo started\nno-such-program-xyz\n",
        "typo.sh": "if true; then\n  exit 0\n",
        "zizx-check.py": "import subprocess, sys\nsys.exit(subprocess.call('zizx', shell=True))\n",
        "lacks-its-helper.sh": f'#!/bin/sh\nsh "{ROOT}/helper.sh"\n',
        "silent.sh": "#!/bin/sh\nno-such-program-xyz 2>/dev/null\n",
        "no-program.sh": "#!/usr/bin/env no-such-program-xyz\n",
    }
    plugin = _plugin(tmp_path / "p", files, command=command)
    result = check(plugin, run=True)
    assert result.hooks["Stop:0"]["status"] == status, result.findings


def test_a_missing_program_is_not_said_to_be_a_script(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {}, command="definitely-not-a-program-xyz --flag")
    [found] = check(plugin, run=True).findings
    assert found.fix == "install `definitely-not-a-program-xyz`, or bring it with the plugin"


@posix_only
def test_a_file_without_a_first_line_starts_only_through_a_shell(tmp_path: Path) -> None:
    files = {"h.sh": "exit 0\n"}
    direct = _plugin(tmp_path / "direct", files, command=f"{ROOT}/h.sh", args=[])
    shell = _plugin(tmp_path / "shell", files, command=f'"{ROOT}/h.sh"')
    for run in (False, True):
        [found] = check(direct, run=run).findings
        assert "has no `#!` line" in found.message
        assert check(shell, run=run).findings == []


def test_a_user_setting_belongs_in_the_arguments(tmp_path: Path) -> None:
    """https://code.claude.com/docs/en/plugins/manifest-reference: a shell command that holds one
    "fails with an error instead of running"."""
    shell = _plugin(tmp_path / "shell", {}, command="echo ${user_config.name}")
    [found] = check(shell).findings
    assert "refuses a shell command that holds a user setting" in found.message
    direct = _plugin(tmp_path / "args", {}, command="echo", args=["${user_config.name}"])
    for run in (False, True):
        assert check(direct, run=run).hooks["Stop:0"]["status"] == "unknown"
        assert check(direct, run=run).findings == []


def test_a_copilot_hook_gets_the_variables_it_sets_for_itself(tmp_path: Path) -> None:
    """https://docs.github.com/en/copilot/reference/hooks-reference documents `env` on a hook."""
    hook = {"type": "command", "bash": '"$PLUGIN_ROOT/$SUB/h.sh"', "env": {"SUB": "scripts"}}
    script = '#!/bin/sh\ncat > /dev/null\n[ "$SUB" = scripts ]\n'
    files = {
        "plugin.json": {"name": "p"},
        "hooks.json": {"version": 1, "hooks": {"preToolUse": [hook], "sessionEnd": [hook]}},
        "scripts/h.sh": script,
    }
    for name, body in files.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(body if isinstance(body, str) else json.dumps(body))
    (tmp_path / "scripts" / "h.sh").chmod(0o755)
    read = check(tmp_path, target="copilot")
    assert {h["status"] for h in read.hooks.values()} == {"unknown"}
    assert read.findings == []
    ran = check(tmp_path, target="copilot", run=True)
    assert {h["status"] for h in ran.hooks.values()} == {"ran"}, ran.findings
    stmt = produce_statement(subject=tmp_path, subject_kind="plugin", target="copilot", n=2)
    rows = {r["attribute"]: r["result"] for r in stmt["predicate"]["attributes"]}
    assert rows["reachability"] == rows["cost.latency_ms"] == "PASSED"


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_a_bare_hook_runs_in_a_copy_and_its_folder_is_not_in_the_report(tmp_path: Path) -> None:
    folder = tmp_path / "alice" / "hook"
    folder.mkdir(parents=True)
    (folder / "g.sh").write_text('cat > /dev/null\ntouch written\ntouch "$(dirname "$0")/too"\n')
    out = tmp_path / "report.json"
    argv = ["--subject", str(folder), "--kind", "hook", "--target", "claude_code", "--n", "2"]
    command = ["--hook-command", f"bash {folder}/g.sh", "--out", str(out)]
    assert main(["produce", *argv, *command]) == 0
    assert [p.name for p in folder.iterdir()] == ["g.sh"]
    text = out.read_text()
    assert "alice" not in text
    assert "bash <subject>/g.sh" in text
    rows = {r["attribute"]: r["result"] for r in json.loads(text)["predicate"]["attributes"]}
    assert rows["reachability"] == "PASSED"


def test_a_hook_that_removes_the_copy_costs_the_others_nothing(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {}, command=f'rm -r "{ROOT}"')
    hooks = json.loads((plugin / "hooks" / "hooks.json").read_text())
    hooks["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "true"}]})
    (plugin / "hooks" / "hooks.json").write_text(json.dumps(hooks))
    assert check(plugin, run=True).hooks["Stop:1"]["status"] == "ran"
    assert (plugin / "hooks" / "hooks.json").is_file()


def test_a_hook_inside_a_skill_is_started_like_any_other(tmp_path: Path) -> None:
    skill = "---\nname: s\ndescription: Does it.\nhooks:\n  Stop:\n    - hooks:\n"
    skill += "        - type: command\n          command: 'exit 3'\n---\nx\n"
    plugin = _plugin(tmp_path / "p", {"skills/s/SKILL.md": skill}, command="true")
    result = check(plugin, run=True)
    said = {k: v["status"] for k, v in result.hooks.items()}
    assert said == {"Stop:0": "ran", "Stop:1": "failed"}
    assert any(f.path == "skills/s/SKILL.md" for f in result.findings)
