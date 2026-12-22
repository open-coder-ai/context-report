"""Reachability producer: does a registered hook command actually start from every cwd it must."""

from __future__ import annotations

import contextlib
import json
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from context_report.produce.discover import starts_in_plugin
from context_report.produce.payloads import portable
from context_report.produce.start import start_hook, why_it_failed
from context_report.rows import ERROR, FAILED, PASSED, RE_DERIVABLE, Row, input_hash, not_measured

ATTRIBUTE = "reachability"

CWD_LABELS = ("root", "nested", "parent", "outside")

#: exit 127 is "command not found"; exit 2 with one of these stderr fragments is the
#: interpreter's own "can't find the script" message (CPython, Node, and POSIX sh all use one
#: of these phrasings). Any other exit means the process started and ran its own logic.
_NOT_FOUND_STDERR_FRAGMENTS = (
    "can't open file",  # python3
    "No such file",  # bash: "No such file or directory"; dash: "No such file"
    "not found",  # bash: "command not found"
    "Can't open perl script",
    "cannot open",  # dash: "sh: 1: cannot open <path>: No such file"
)

_SCRIPT_EXTENSIONS = (".py", ".sh", ".js", ".ts")
#: A token is anchored (not a bare relative path) if it starts with an absolute slash, a shell
#: variable/command-substitution sigil, or one of those sigils immediately inside a quote that a
#: hand-rolled tokenizer (unlike shlex) would leave in place.
_ANCHORED_PREFIXES = ("/", "$", '"$', "'$")

DEFAULT_PAYLOAD = {"tool_name": "Bash", "tool_input": {"command": "true"}}


_EXIT_COMMAND_NOT_FOUND = 127
_EXIT_NOT_EXECUTABLE = 126
_EXIT_ERROR = 2
_EXIT_FAILURE = 1
#: Interpreters that exit 1 for a missing script. Node says the same for a missing dependency, but
#: only for the script itself is nothing named as having required it.
_NOT_FOUND_ON_EXIT_1 = (("Cannot find module", "requireStack: []"), ("ruby: No such file",))


def start_folders(target: str, event: str) -> tuple[str, ...]:
    """The folders this client may start this event's hooks in: all four unless it is known."""
    return ("root",) if starts_in_plugin(target, event) else CWD_LABELS


def _is_unreachable(proc: subprocess.CompletedProcess[str]) -> bool:
    """True when the exit reflects the interpreter never finding the script, not the script."""
    if proc.returncode in (_EXIT_COMMAND_NOT_FOUND, _EXIT_NOT_EXECUTABLE):
        return True  # 127: not found; 126: found but no exec bit -- the hook never started
    stderr = proc.stderr or ""
    if proc.returncode == _EXIT_FAILURE:
        return any(all(f in stderr for f in said) for said in _NOT_FOUND_ON_EXIT_1)
    return proc.returncode == _EXIT_ERROR and any(
        frag in stderr for frag in _NOT_FOUND_STDERR_FRAGMENTS
    )


def _first_stderr_line(proc: subprocess.CompletedProcess[str]) -> str:
    """First line of stderr, or empty string when there was none."""
    stderr = proc.stderr or ""
    return stderr.splitlines()[0] if stderr else ""


def _has_relative_script_path(command: str) -> bool:
    """Static check: does `command` name a script by a path shell expansion can't anchor?

    Tokenizes with shlex so a quoted command substitution like `"$(git rev-parse
    --show-toplevel)/x.py"` stays one token instead of splitting on its internal spaces.
    """
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    return any(
        token.endswith(_SCRIPT_EXTENSIONS) and not token.startswith(_ANCHORED_PREFIXES)
        for token in tokens
    )


def _find_or_make_nested_dir(artifact_root: Path) -> tuple[Path, str]:
    """An existing dir two levels inside artifact_root, else one created under a tmp subdir."""
    for level1 in sorted(p for p in artifact_root.iterdir() if p.is_dir() and p.name != ".git"):
        for level2 in sorted(p for p in level1.iterdir() if p.is_dir()):
            return level2, "existing"
    created = artifact_root / "_context_report_tmp" / "nested"
    created.mkdir(parents=True, exist_ok=True)
    return created, "created"


def reachability_row(  # noqa: PLR0913 -- keyword-only; the probe's whole configuration
    command: str,
    artifact_root: Path,
    *,
    payload: dict[str, Any] | None = None,
    timeout_s: float = 10.0,
    folders: tuple[str, ...] = CWD_LABELS,
    argv: tuple[str, ...] | None = None,
    binding: tuple[object, ...] = (),
) -> Row:
    """Run `command` as a hook from each folder; PASSED only if it starts from every one of them.

    `folders` is all four unless the client is known to start this hook in one of them.
    """
    artifact_root = Path(artifact_root)
    resolved_payload = payload if payload is not None else DEFAULT_PAYLOAD
    payload_json = json.dumps(resolved_payload)
    scratch_parent = artifact_root / "_context_report_tmp"
    parent_existed = scratch_parent.exists()
    nested_dir, nested_dir_source = _find_or_make_nested_dir(artifact_root)
    try:
        return _measure(
            command=command,
            artifact_root=artifact_root,
            nested_dir=nested_dir,
            nested_dir_source=nested_dir_source,
            payload_json=payload_json,
            resolved_payload=resolved_payload,
            timeout_s=timeout_s,
            folders=folders,
            argv=argv,
            binding=binding,
        )
    finally:
        # A measurement must not alter the artifact it measures: remove what we created.
        # Only what this call made: the nested dir, and its parent if it did not exist before.
        if nested_dir_source == "created":
            shutil.rmtree(nested_dir, ignore_errors=True)
            if not parent_existed:
                with contextlib.suppress(OSError):
                    scratch_parent.rmdir()


def _measure(  # noqa: PLR0913 -- the run loop, split out so cleanup is a single finally
    *,
    command: str,
    artifact_root: Path,
    nested_dir: Path,
    nested_dir_source: str,
    payload_json: str,
    resolved_payload: dict[str, Any],
    timeout_s: float,
    folders: tuple[str, ...],
    argv: tuple[str, ...] | None,
    binding: tuple[object, ...] = (),
) -> Row:
    with tempfile.TemporaryDirectory(prefix="context-report-reachability-") as outside_dir:
        cwds = {
            "root": artifact_root,
            "nested": nested_dir,
            "parent": artifact_root.parent,
            "outside": Path(outside_dir),
        }
        reachable_from: list[str] = []
        unreachable_from: list[str] = []
        stderr_first_line: dict[str, str] = {}
        for label in folders:
            try:
                proc = start_hook(
                    command, argv, stdin=payload_json, timeout=timeout_s, cwd=cwds[label]
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                return not_measured(
                    ATTRIBUTE,
                    ERROR,
                    f"from cwd {label!r} the command {why_it_failed(exc)}",
                    inputs=(command, portable(resolved_payload), list(folders)),
                    binding=binding,
                )
            stderr_first_line[label] = _first_stderr_line(proc)
            (unreachable_from if _is_unreachable(proc) else reachable_from).append(label)

    result = PASSED if not unreachable_from else FAILED
    return Row(
        attribute=ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=result,
        input_hash=input_hash(
            *binding, ATTRIBUTE, command, portable(resolved_payload), list(folders)
        ),
        conditions={
            "cwdTested": list(folders),
            "command": command,
            "nested_dir_source": nested_dir_source,
        },
        values={
            "reachable_from": reachable_from,
            "unreachable_from": unreachable_from,
            "stderr_first_line": stderr_first_line,
            "relative_script_path": _has_relative_script_path(command),
        },
        evidence=(),
    )
