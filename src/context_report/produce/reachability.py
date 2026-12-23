"""Reachability producer: does a registered hook command actually start from every cwd it must."""

from __future__ import annotations

import contextlib
import json
import shlex
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from context_report.produce.discover import starts_in_plugin
from context_report.produce.payloads import portable
from context_report.produce.start import start_hook, why_it_failed
from context_report.produce.started import ended_by_a_fault, missing
from context_report.rows import ERROR, FAILED, PASSED, RE_DERIVABLE, Row, input_hash, not_measured

ATTRIBUTE = "reachability"

CWD_LABELS = ("root", "nested", "parent", "outside")

_SCRIPT_EXTENSIONS = (".py", ".sh", ".js", ".ts")
#: A token is anchored (not a bare relative path) if it starts with an absolute slash, a shell
#: variable/command-substitution sigil, or one of those sigils immediately inside a quote that a
#: hand-rolled tokenizer (unlike shlex) would leave in place.
_ANCHORED_PREFIXES = ("/", "$", '"$', "'$")

DEFAULT_PAYLOAD = {"tool_name": "Bash", "tool_input": {"command": "true"}}


def start_folders(target: str, event: str) -> tuple[str, ...]:
    """The folders this client may start this event's hooks in: all four unless it is known."""
    return ("root",) if starts_in_plugin(target, event) else CWD_LABELS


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


@dataclass(frozen=True)
class Attempt:
    """One run of a hook: from which folder, how it ended, and whether it started at all."""

    folder: str
    exit_code: int
    stderr: str
    #: What it could not start for want of, empty when nothing says what; None when it started.
    missing: str | None
    #: Ended by a shell or interpreter that gave up, not by the hook's own decision.
    fault: bool = False
    stdout: str = ""

    @property
    def started(self) -> bool:
        return self.missing is None


@contextlib.contextmanager
def _folders_around(artifact_root: Path) -> Iterator[dict[str, Path]]:
    """The folders a hook may be started in. The nested one is made, and removed again."""
    tidy = {"ignore_cleanup_errors": True}  # a hook may have removed one itself
    with (
        tempfile.TemporaryDirectory(prefix="context-report-", dir=artifact_root, **tidy) as made,
        tempfile.TemporaryDirectory(prefix="context-report-outside-") as outside,
    ):
        nested = Path(made) / "nested"
        nested.mkdir()
        yield {
            "root": artifact_root,
            "nested": nested,
            "parent": artifact_root.parent,
            "outside": Path(outside),
        }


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
        lacks = missing(proc, command, argv, where["root"])
        fault = ended_by_a_fault(proc, command, argv, where["root"])
        out.append(Attempt(label, proc.returncode, proc.stderr, lacks, fault, proc.stdout))
    return out


def run_attempts(
    command: str,
    artifact_root: Path,
    *,
    payload: dict[str, Any],
    folders: tuple[str, ...],
    argv: tuple[str, ...] | None = None,
) -> list[Attempt]:
    try:
        with _folders_around(Path(artifact_root)) as where:
            return attempts(command, where, payload=payload, folders=folders, argv=argv)
    except OSError as exc:
        raise HookError("the folders to start it in could not be made") from exc


def reachability_row(  # noqa: PLR0913 -- keyword-only; the probe's whole configuration
    command: str,
    artifact_root: Path,
    *,
    payload: dict[str, Any] | None = None,
    timeout_s: float = 10.0,
    folders: tuple[str, ...] = CWD_LABELS,
    argv: tuple[str, ...] | None = None,
    named: str | None = None,
    binding: tuple[object, ...] = (),
) -> Row:
    """Run `command` as a hook from each folder; PASSED only if it starts from every one of them.

    `folders` is all four unless the client is known to start this hook in one of them. `named` is
    how the row writes the command, when what runs names this machine's folders.
    """
    sent = payload if payload is not None else DEFAULT_PAYLOAD
    named = named or command
    inputs = (named, portable(sent), list(folders))
    try:
        with _folders_around(Path(artifact_root)) as where:
            runs = attempts(
                command, where, payload=sent, folders=folders, argv=argv, timeout_s=timeout_s
            )
    except (HookError, OSError) as exc:
        exc = exc if isinstance(exc, HookError) else "the folders to start it in could not be made"
        return not_measured(ATTRIBUTE, ERROR, str(exc), inputs=inputs, binding=binding)
    unreachable_from = [r.folder for r in runs if not r.started]
    return Row(
        attribute=ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=FAILED if unreachable_from else PASSED,
        input_hash=input_hash(*binding, ATTRIBUTE, *inputs),
        conditions={
            "cwdTested": list(folders),
            "command": named,
        },
        values={
            "reachable_from": [r.folder for r in runs if r.started],
            "unreachable_from": unreachable_from,
            "stderr_first_line": {r.folder: next(iter(r.stderr.splitlines()), "") for r in runs},
            "relative_script_path": _has_relative_script_path(command),
        },
        evidence=(),
    )
