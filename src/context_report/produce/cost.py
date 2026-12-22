"""Producer for the two rows nobody measures today: real latency and real context weight."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import time
from pathlib import Path

from context_report.produce.parts import Part, split_text
from context_report.produce.paths import too_large
from context_report.produce.payloads import portable
from context_report.produce.start import start_hook, why_it_failed
from context_report.rows import (
    ERROR,
    NOT_APPLICABLE,
    PASSED,
    RE_DERIVABLE,
    Measurement,
    Row,
    input_hash,
    not_measured,
)

#: Letters and digits by fixed ranges, not `\w`: that follows the interpreter's Unicode version, and
#: a row must come out the same on each. Scripts written without spaces count one token a character.
_WORD = "0-9A-Za-z_\u00aa-\u02ff\u0370-\u1fff"
TOKEN_RE = re.compile(rf"[{_WORD}]+|[^{_WORD}\s]")
METHOD = "approx-regex-v2"
#: Which part of the context the headline number counts.
SURFACE = "always-on"

# Shell exit codes meaning the command never actually ran: 127 is "not found", 126 is "found but
# not executable". If every run hits one of these, the hook was never invoked and there is
# nothing to time.
_NOT_EXECUTABLE = 126
_NOT_FOUND = 127
_NEVER_STARTED_CODES = frozenset({_NOT_EXECUTABLE, _NOT_FOUND})


def pretooluse_payload(tool: str = "Bash", command: str = "ls") -> dict:
    """A PreToolUse-shaped stdin payload: {"tool_name": ..., "tool_input": {"command": ...}}."""
    return {"tool_name": tool, "tool_input": {"command": command}}


def latency_rows(  # noqa: PLR0913 -- keyword-only; this is the measurement's whole configuration
    command: str,
    payload: dict,
    *,
    n: int = 50,
    timeout_s: float = 30.0,
    cwd: str | None = None,
    env_note: dict | None = None,
    argv: tuple[str, ...] | None = None,
    samples_ms: list[float] | None = None,
    named: str | None = None,
    binding: tuple[object, ...] = (),
) -> Row:
    """Run `command` n times, feeding it `payload` on stdin, and time each run in milliseconds.

    Each run is one `start_hook(command, stdin=json.dumps(payload), ...)`, timed
    wall-clock with `time.perf_counter`. A run that times out aborts the whole measurement --
    there is no partial, silently-truncated result -- and is reported as an honest `not_measured`
    row instead of a fabricated number.

    Error when the command never started (all runs 126/127, timeout, or bad cwd) and when no run
    exited 0 -- a benign payload should be allowed, so that timed the failure path. In the second
    case the numbers are kept for inspection; the result just does not vouch for them. A list given
    as `samples_ms` is filled with every run's own time.
    """
    stdin_blob = json.dumps(payload)
    named = named or command  # how the row writes it, without this machine's folders
    samples_ms = [] if samples_ms is None else samples_ms
    exit_codes: list[int] = []
    for _ in range(n):
        started = time.perf_counter()
        try:
            proc = start_hook(command, argv, stdin=stdin_blob, timeout=timeout_s, cwd=cwd)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return not_measured(
                "cost.latency_ms",
                ERROR,
                reasoning=f"the command {why_it_failed(exc)}",
                inputs=(named, portable(payload), n),
                conditions={"n": n},
                binding=binding,
            )
        samples_ms.append((time.perf_counter() - started) * 1000)
        exit_codes.append(proc.returncode)

    codes_seen = sorted(set(exit_codes))
    if codes_seen and set(codes_seen) <= _NEVER_STARTED_CODES:
        if len(codes_seen) == 1:
            code = codes_seen[0]
            reason = "not found" if code == _NOT_FOUND else "not executable"
            detail = f"shell exit {code} ({reason})"
        else:
            detail = f"shell exits {codes_seen} (not found / not executable)"
        return not_measured(
            "cost.latency_ms",
            ERROR,
            reasoning=f"command never started: {detail} on all {n} runs; nothing to time",
            inputs=(named, portable(payload), n),
            conditions={"n": n},
            binding=binding,
        )

    # A benign payload should be allowed, i.e. exit 0. If no run did, the numbers time the
    # failure path (a missing script, a crashing interpreter), not the hook's decision path.
    never_succeeded = 0 not in exit_codes
    return Row(
        attribute="cost.latency_ms",
        basis=RE_DERIVABLE,
        result=ERROR if never_succeeded else PASSED,
        reasoning=(
            f"no run exited 0 with a benign payload (exit codes {codes_seen}); the timing is "
            "of the failure path, not the hook, and is kept only for inspection"
            if never_succeeded
            else None
        ),
        input_hash=input_hash(*binding, "cost.latency_ms", named, portable(payload), n),
        environment_sensitive=True,
        environment={
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            **(env_note or {}),
        },
        measurement=Measurement.from_samples(samples_ms, "ms"),
        conditions={"n": n, "warmup_excluded": False, "shell": True},
        values={"exit_codes": sorted(set(exit_codes))},
    )


def count_tokens(text: str) -> int:
    """`approx-regex-v2`: each run of word characters is one token, and so is each other mark."""
    return sum(1 for _ in TOKEN_RE.finditer(text))


def context_tokens_row(  # noqa: PLR0913 -- keyword-only; the count's whole configuration
    parts: list[Part],
    *,
    root: Path | None = None,
    target: str = "claude_code",
    method: str = METHOD,
    left_out: list[str] | None = None,
    binding: tuple[object, ...] = (),
) -> Row:
    """Estimate the tokens `parts` add to every session, and what they add only when used.

    `measurement` is the always-on count: a skill, command or agent is listed by its name and
    description, and its body is loaded only when it is used. The bodies are counted apart, in
    `values.onInvoke`, because adding the two describes no session that ever happens.

    Files are named relative to `root` (the subject) in `values.perFile` and the `inputHash`, so
    the row recomputes to the same hash wherever the subject is checked out. A file that cannot be
    read as utf-8 is listed under `values.skipped`, and anything known to be missing from the
    count under `values.notCounted`. If no file is readable, the row is `NotApplicable`.
    """
    per_file: dict[str, dict[str, int]] = {}
    skipped: list[str] = []
    hashed: list[tuple[str, str, str]] = []
    # A file reached under two names is one file.
    found = {_subject_relative(p.path, root): (p.kind, p.path) for p in parts}
    named = [(name, kind, path) for name, (kind, path) in sorted(found.items())]
    for name, kind, path in named:
        try:
            if too_large(path):
                skipped.append(name)
                continue
            data = path.read_bytes()
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(name)
            continue
        always, on_invoke = split_text(kind, text, target)
        per_file[name] = {"alwaysOn": count_tokens(always), "onInvoke": count_tokens(on_invoke)}
        hashed.append((name, kind, hashlib.sha256(data).hexdigest()))

    if not per_file:
        return not_measured(
            "cost.context_tokens",
            NOT_APPLICABLE,
            reasoning="no text files to count",
            inputs=([name for name, _, _ in named],),
            binding=binding,
        )

    total = sum(f["alwaysOn"] for f in per_file.values())
    values: dict[str, object] = {
        "onInvoke": sum(f["onInvoke"] for f in per_file.values()),
        "perFile": per_file,
    }
    if skipped:
        values["skipped"] = skipped
    if left_out:
        values["notCounted"] = list(left_out)

    return Row(
        attribute="cost.context_tokens",
        basis=RE_DERIVABLE,
        result=PASSED,
        input_hash=input_hash(*binding, "cost.context_tokens", hashed, method, SURFACE),
        measurement=Measurement(
            unit="tokens", n=1, mean=total, min=total, max=total, percentiles={}
        ),
        conditions={"tokenizer": method, "surface": SURFACE, "files": len(per_file)},
        values=values,
    )


def _subject_relative(path: Path, root: Path | None) -> str:
    """`path` as a name relative to the subject root; a file subject is named by its basename."""
    if root is None:
        return path.name
    root = Path(root)
    base = root if root.is_dir() else root.parent
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name
