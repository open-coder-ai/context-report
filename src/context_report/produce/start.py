"""Start a hook the way its client does, and report how it ended without ever raising on output."""

from __future__ import annotations

import contextlib
import errno
import os
import re
import signal
import subprocess
from pathlib import Path

NOT_FOUND, NOT_EXECUTABLE = 127, 126
_CLIENT_VARIABLE = re.compile(r"\$\{(\w*PLUGIN_ROOT|\w*PLUGIN_DATA|CLAUDE_PROJECT_DIR)\}")
_GRACE_S = 5.0


class NotOnWindowsError(ValueError):
    """Hooks are not started here: each agent starts them its own way on Windows, and what a shell
    or an interpreter says there when it can't has not been recorded."""

    def __init__(self) -> None:
        super().__init__(
            "starting a plugin's hooks is not supported on Windows yet: use Linux, macOS or WSL. "
            "Checking without starting them works"
        )


class NotStarted(subprocess.CompletedProcess[str]):
    """The system itself refused to start the program, so none of the text is the program's."""


def why_it_failed(exc: Exception) -> str:
    """A hook that could not be measured, in words that are the same on every machine."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"did not finish in {exc.timeout:g} seconds"
    return "could not be run"


def _expand(word: str) -> str:
    """The client replaces its own variables in each word; nothing else is expanded."""
    return _CLIENT_VARIABLE.sub(lambda m: os.environ.get(m.group(1), m.group(0)), word)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    """End the hook and its process group, without waiting for one that left the group."""
    if hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe:
            with contextlib.suppress(OSError):  # unsent input to a hook that is gone
                pipe.close()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(_GRACE_S)


def start_hook(
    command: str,
    argv: tuple[str, ...] | None = None,
    *,
    stdin: str,
    timeout: float,
    cwd: str | Path | None,
) -> subprocess.CompletedProcess[str]:
    """Run `command` in a shell or, when the hook gives its arguments apart, run `argv` directly.

    A program that cannot be started directly is reported with the exit code a shell would give.
    Raises TimeoutExpired, or OSError when `cwd` itself is unusable.
    """
    if os.name == "nt":
        raise NotOnWindowsError()
    target = command if argv is None else [_expand(w) for w in argv]
    if cwd is not None and not Path(cwd).is_dir():
        raise NotADirectoryError(errno.ENOTDIR, "no such working directory", str(cwd))
    try:
        proc = subprocess.Popen(  # noqa: S603 -- the hook's own command, run as the client runs it
            target,
            shell=argv is None,  # nosemgrep -- the registered hook command, as the client runs it
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        return NotStarted(target, NOT_FOUND, "", f"{exc.filename}: not found")
    except ValueError:  # a NUL, or half a character: no program can be given either
        return NotStarted(target, NOT_EXECUTABLE, "", "not a usable command")
    except OSError as exc:  # no execute bit, or a file the system does not know how to run
        return NotStarted(target, NOT_EXECUTABLE, "", str(exc.strerror))
    try:
        out, err = proc.communicate(stdin.encode("utf-8", "replace"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        raise
    return subprocess.CompletedProcess(
        target, proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    )
