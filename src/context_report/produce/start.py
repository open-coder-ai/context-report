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
_PLUGIN_ROOT = re.compile(r"\$\{(\w*PLUGIN_ROOT)\}")


def _expand(word: str) -> str:
    """The client replaces its plugin-root variable in each word; nothing else is expanded."""
    return _PLUGIN_ROOT.sub(lambda m: os.environ.get(m.group(1), m.group(0)), word)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    """End the hook and whatever it started."""
    if hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()
    proc.communicate()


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
        return subprocess.CompletedProcess(target, NOT_FOUND, "", f"{exc.filename}: not found")
    except OSError as exc:  # no execute bit, or a file the system does not know how to run
        return subprocess.CompletedProcess(target, NOT_EXECUTABLE, "", str(exc.strerror))
    try:
        out, err = proc.communicate(stdin.encode("utf-8", "replace"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        raise
    return subprocess.CompletedProcess(
        target, proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    )
