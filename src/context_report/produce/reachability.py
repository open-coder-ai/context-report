"""Reachability producer: does a registered hook command actually start from every cwd it must."""

from __future__ import annotations

import contextlib
import json
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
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


def _is_unreachable(proc: subprocess.CompletedProcess[str], command: str = "") -> bool:
    """True when the exit reflects the interpreter never finding the script, not the script."""
    if proc.returncode in (_EXIT_COMMAND_NOT_FOUND, _EXIT_NOT_EXECUTABLE):
        return True  # 127: not found; 126: found but no exec bit -- the hook never started
    stderr = proc.stderr or ""
    if proc.returncode == 0 and "||" in command and not proc.stdout:
        # `sh gone.sh || true` exits 0; only what the shell said tells that nothing ran.
        said = _first_stderr_line(proc)
        return any(frag in said for frag in _NOT_FOUND_STDERR_FRAGMENTS)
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


@dataclass(frozen=True)
class Attempt:
    """One run of a hook: from which folder, how it ended, and whether it started at all."""

    folder: str
    exit_code: int
    stderr: str
    started: bool


@contextlib.contextmanager
def _folders_around(artifact_root: Path) -> Iterator[tuple[dict[str, Path], str]]:
    """The folders a hook may be started in, and where the nested one came from.

    A measurement must not alter the artifact it measures: what this makes, it removes, and the
    folder above it only if that was not there before.
    """
    scratch_parent = artifact_root / "_context_report_tmp"
    parent_existed = scratch_parent.exists()
    nested, source = _find_or_make_nested_dir(artifact_root)
    try:
        with tempfile.TemporaryDirectory(prefix="context-report-outside-") as outside:
            yield (
                {
                    "root": artifact_root,
                    "nested": nested,
                    "parent": artifact_root.parent,
                    "outside": Path(outside),
                },
                source,
            )
    finally:
        if source == "created":
            shutil.rmtree(nested, ignore_errors=True)
            if not parent_existed:
                with contextlib.suppress(OSError):
                    scratch_parent.rmdir()


class HookError(Exception):
    """A run that gave no answer: it did not finish, or could not be run at all."""


def attempts(  # noqa: PLR0913 -- keyword-only; how a hook is started
    command: str,
    where: dict[str, Path],
    *,
    payload: dict[str, Any],
    folders: tuple[str, ...],
    argv: tuple[str, ...] | None = None,
    timeout_s: float = 10.0,
) -> list[Attempt]:
    """Run the hook once from each folder. Raises HookError when one run gives no answer."""
    out = []
    for label in folders:
        try:
            proc = start_hook(
                command, argv, stdin=json.dumps(payload), timeout=timeout_s, cwd=where[label]
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HookError(f"from cwd {label!r} the command {why_it_failed(exc)}") from exc
        started = not _is_unreachable(proc, command)
        out.append(Attempt(label, proc.returncode, proc.stderr or "", started))
    return out


def run_attempts(
    command: str,
    artifact_root: Path,
    *,
    payload: dict[str, Any],
    folders: tuple[str, ...],
    argv: tuple[str, ...] | None = None,
) -> list[Attempt]:
    with _folders_around(Path(artifact_root)) as (where, _):
        return attempts(command, where, payload=payload, folders=folders, argv=argv)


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
    sent = payload if payload is not None else DEFAULT_PAYLOAD
    inputs = (command, portable(sent), list(folders))
    try:
        with _folders_around(Path(artifact_root)) as (where, nested_dir_source):
            runs = attempts(
                command, where, payload=sent, folders=folders, argv=argv, timeout_s=timeout_s
            )
    except HookError as exc:
        return not_measured(ATTRIBUTE, ERROR, str(exc), inputs=inputs, binding=binding)
    unreachable_from = [r.folder for r in runs if not r.started]
    return Row(
        attribute=ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=FAILED if unreachable_from else PASSED,
        input_hash=input_hash(*binding, ATTRIBUTE, *inputs),
        conditions={
            "cwdTested": list(folders),
            "command": command,
            "nested_dir_source": nested_dir_source,
        },
        values={
            "reachable_from": [r.folder for r in runs if r.started],
            "unreachable_from": unreachable_from,
            "stderr_first_line": {r.folder: next(iter(r.stderr.splitlines()), "") for r in runs},
            "relative_script_path": _has_relative_script_path(command),
        },
        evidence=(),
    )
