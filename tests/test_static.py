"""static.py: whether a hook can start, from its command and the plugin's files, running nothing."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from context_report.produce.discover import Hook
from context_report.produce.static import BROKEN, STARTS, UNKNOWN, resolve

ROOT = "${CLAUDE_PLUGIN_ROOT}"
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows uses neither the bit nor `#!`")


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    root = tmp_path / "my plugin"  # a space: the checkout's path must not change the answer
    (root / "scripts").mkdir(parents=True)
    good = root / "scripts" / "good.sh"
    good.write_text("#!/bin/sh\n")
    good.chmod(0o755)
    (root / "scripts" / "plain.sh").write_text("#!/bin/sh\n")
    (root / "scripts" / "plain.sh").chmod(0o644)
    crlf = root / "scripts" / "crlf.sh"
    crlf.write_bytes(b"#!/bin/sh\r\nexit 0\r\n")
    crlf.chmod(0o755)
    (root.parent / "outside.sh").write_text("#!/bin/sh\n")
    return root


def _resolve(plugin: Path, command: str, target: str = "claude_code", event: str = "Stop", **kw):
    return resolve(Hook(event, 0, command, "hooks/hooks.json", **kw), plugin, target)


@pytest.mark.parametrize(
    "command",
    [
        f"{ROOT}/scripts/good.sh",
        f'"{ROOT}/scripts/good.sh" --flag "a; b | c"',
        "$CLAUDE_PLUGIN_ROOT/scripts/good.sh",
        f"bash {ROOT}/scripts/plain.sh",
        f"MODE=fast python3 -u {ROOT}/scripts/plain.sh",
        f"/usr/bin/python3.12 {ROOT}/scripts/plain.sh",
    ],
)
def test_a_script_in_the_plugin_starts(plugin: Path, command: str) -> None:
    result = _resolve(plugin, command)
    assert (result.status, result.finding) == (STARTS, None), result.detail


@pytest.mark.parametrize(
    ("command", "says"),
    [
        (f"{ROOT}/scripts/gone.sh", "does not exist"),
        (f"python3 {ROOT}/scripts/gone.py", "does not exist"),
        (f"{ROOT}/scripts", "is a folder"),
        (f"bash {ROOT}/../outside.sh", "outside the plugin"),
        ("bash scripts/good.sh", "relative path"),
        ("./scripts/good.sh", "relative path"),
        pytest.param(f"{ROOT}/scripts/plain.sh", "no execute permission", marks=posix_only),
        pytest.param(f"{ROOT}/scripts/crlf.sh", "Windows line endings", marks=posix_only),
    ],
)
def test_a_hook_that_cannot_start_says_why_and_how_to_fix_it(
    plugin: Path, command: str, says: str
) -> None:
    result = _resolve(plugin, command)
    assert result.status == BROKEN
    assert says in result.finding.message
    assert result.finding.path == "hooks/hooks.json"
    assert result.finding.fix
    assert str(plugin) not in result.finding.message, "a finding must not hold this machine's path"


@pytest.mark.parametrize(
    "command",
    [
        f"[ -f {ROOT}/x ] && {ROOT}/x",
        f"{ROOT}/scripts/gone.sh || echo failed",
        f"cat $(dirname {ROOT})/x",
        "npx some-package",
        "jq .",
        "python3 -m some_module",
        "node -e 'x()'",
        "$HOME/bin/tool.sh",
        "/opt/tool/run.sh",
        "bash ./scripts/not-in-the-plugin.sh",
        'bash "unclosed',
        "",
    ],
)
def test_what_reading_cannot_settle_is_unknown_never_a_guess(plugin: Path, command: str) -> None:
    result = _resolve(plugin, command)
    assert (result.status, result.finding) == (UNKNOWN, None)
    assert result.detail


def test_shell_punctuation_is_plain_text_in_exec_form(plugin: Path) -> None:
    argv = (f"{ROOT}/scripts/good.sh", "a && b", "$(c)")
    assert _resolve(plugin, "shown only", argv=argv).status == STARTS


def test_cursor_starts_plugin_hooks_in_the_plugins_own_folder(plugin: Path) -> None:
    """So a relative path is right there, except for the two events run from the workspace."""
    good = "./scripts/good.sh"
    assert _resolve(plugin, good, "cursor", "sessionStart").status == STARTS
    assert _resolve(plugin, "./scripts/gone.sh", "cursor", "sessionStart").status == BROKEN
    assert _resolve(plugin, good, "cursor", "stop").status == BROKEN


def test_a_target_whose_start_folder_is_not_known_gets_no_verdict_on_relative_paths(
    plugin: Path,
) -> None:
    assert _resolve(plugin, "./scripts/good.sh", "copilot", "sessionStart").status == UNKNOWN
    assert _resolve(plugin, "./scripts/good.sh", "some_future_agent").status == UNKNOWN


@pytest.mark.parametrize("last", ["scripts/good.sh", "scripts/gone.sh"])
def test_a_backslash_does_not_escape_the_end_of_single_quotes(plugin: Path, last: str) -> None:
    command = f'"{ROOT}/scripts/good.sh" \'a\\\' && "{ROOT}/{last}"'
    assert _resolve(plugin, command).status == UNKNOWN, "there is a second command after the quote"
    assert _resolve(plugin, f'"{ROOT}/scripts/good.sh" "a\\" && b"').status == STARTS


def test_a_command_too_long_to_split_is_not_judged(plugin: Path) -> None:
    assert _resolve(plugin, f"{ROOT}/scripts/good.sh " + "x" * 20_000).status == UNKNOWN
