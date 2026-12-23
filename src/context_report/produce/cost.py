"""Producer for the two rows nobody measures today: real latency and real context weight."""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import platform
import re
import subprocess
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from context_report.produce.layout import facts
from context_report.produce.parts import (
    AGENT,
    LISTED,
    REFERENCE,
    Listing,
    Part,
    is_always_whole,
    list_form,
    runs_apart,
    split_text,
)
from context_report.produce.paths import MAX_BYTES
from context_report.produce.payloads import portable
from context_report.produce.start import start_hook, why_it_failed
from context_report.produce.started import missing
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
#: a row must come out the same on each. Chinese, Japanese and Korean count one token a character.
_WORD = "0-9A-Za-z_\u00aa\u00b5\u00ba\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u02ff\u0370-\u1fff"
TOKEN_RE = re.compile(rf"[{_WORD}]+|[^{_WORD}\s]")
METHOD = "approx-regex-v3"
_ONE_WORD, _MORE = 16, 3
_START = 100_000  #: how much of a file is read for its front matter, which is no longer than that
#: All that a plugin's parts may hold together: more than any context, and quick to count.
MAX_LOADED_BYTES = 10_000_000
#: The keys under which a part's body is counted: loaded when it is used, in an agent of its own,
#: or only if the agent opens the file.
_ON_USE, _APART, _IF_OPENED = "onInvoke", "separate", "ifOpened"
#: Which part of the context the headline number counts: with the agent's list as it writes it, and
#: as it was until 0.5, with the names and descriptions alone.
SURFACE, NAMES_ONLY = "always-on-as-listed", "always-on"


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

    Error when the command never started, timed out or had a bad cwd, and when no run
    exited 0 -- a benign payload should be allowed, so that timed the failure path. In the second
    case the numbers are kept for inspection; the result just does not vouch for them. A list given
    as `samples_ms` is filled with every run's own time.
    """
    stdin_blob = json.dumps(payload)
    named = named or command  # how the row writes it, without this machine's folders
    samples_ms = [] if samples_ms is None else samples_ms
    exit_codes: list[int] = []
    started_once = False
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
        started_once |= missing(proc, command, argv, Path(cwd or ".")) is None

    codes_seen = sorted(set(exit_codes))
    if not started_once:
        return not_measured(
            "cost.latency_ms",
            ERROR,
            reasoning=f"the command never started on any of {n} runs; nothing to time",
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
    """Each word is one, a long one more, and so is each other mark.

    Up to 16 characters are one word, and every 3 beyond them count as another: no model takes a
    name of a thousand characters for one token.
    """
    lengths = (m.end() - m.start() for m in TOKEN_RE.finditer(text))
    return sum(1 if n <= _ONE_WORD else 1 + -(-(n - _ONE_WORD) // _MORE) for n in lengths)


def percent(target: str) -> int:
    """How many tokens this agent's model takes for 100 of `count_tokens`, as it was measured."""
    return facts("context").get(target, {}).get("percent", 100)


def estimate(text: str, target: str) -> int:
    """`approx-regex-v3`: `count_tokens`, corrected for the model of this agent."""
    return (count_tokens(text) * percent(target) + 50) // 100


@dataclass
class _Counted:
    """What the files of an artifact come to, and those that could not be read."""

    per_file: dict[str, dict[str, int]] = field(default_factory=dict)
    hashed: list[tuple[str, str, str]] = field(default_factory=list)
    #: Skills that start an agent of their own.
    apart: list[str] = field(default_factory=list)
    #: Nothing is known of these.
    skipped: list[str] = field(default_factory=list)
    #: What these add to every session is counted, and what they add when used is not.
    unread_bodies: list[str] = field(default_factory=list)
    #: Beside a skill or named by it: nobody has to read those.
    no_text: list[str] = field(default_factory=list)


def _start_of(path: Path) -> tuple[str, bytes, int]:
    """The first part of a file as text and as bytes, and the size of all of it."""
    size = path.stat().st_size
    with path.open("rb") as f:
        data = f.read(_START)
    whole = size <= _START
    return codecs.getincrementaldecoder("utf-8")().decode(data, final=whole), data, size


def _count_parts(named: list[tuple[str, str, Path]], target: str, listing: Listing) -> _Counted:
    """Count the start of every part first, where its name and description are, then the bodies.

    What stands in every session is small, so no body, however long, may keep it from being counted.
    Of the bodies the smallest come first: one giant hides no other.
    """
    out = _Counted()
    bodies: list[tuple[bool, int, str, str, Path, str]] = []
    for name, kind, path in named:
        try:
            start, data, size = _start_of(path)
        except (OSError, UnicodeDecodeError):
            (out.no_text if kind == REFERENCE else out.skipped).append(name)
            continue
        always, _ = split_text(kind, start, target, name, listing)
        body = _APART if runs_apart(kind, start, target) else _ON_USE
        body = _IF_OPENED if kind == REFERENCE else body
        out.apart += [name] * (body == _APART and kind != AGENT)
        out.per_file[name] = {"alwaysOn": estimate(always, target)}
        out.hashed.append((name, kind, "start:" + hashlib.sha256(data).hexdigest()))
        bodies.append((not is_always_whole(kind, start), size, name, kind, path, body))
    room = MAX_LOADED_BYTES
    for later, size, name, kind, path, body in sorted(bodies):
        # what lies beside a skill has a limit of its own, in `beside`
        most = MAX_BYTES if kind == REFERENCE else min(room, MAX_BYTES)
        data = _whole(path) if size <= most else None
        if data is None:
            _give_up(out, name, kind, later=later)
            continue
        room -= size * (kind != REFERENCE)
        always, on_use = split_text(kind, data.decode("utf-8"), target, name, listing)
        out.per_file[name] = {"alwaysOn": estimate(always, target), body: estimate(on_use, target)}
        out.hashed.append((name, kind, hashlib.sha256(data).hexdigest()))
    for names in (out.skipped, out.unread_bodies, out.no_text):
        names.sort()
    return out


def _whole(path: Path) -> bytes | None:
    """All of a file, or None when it is not text."""
    try:
        data = path.read_bytes()
        data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return data


def _give_up(out: _Counted, name: str, kind: str, *, later: bool) -> None:
    """The body can't be read: what is known of the part is its listing, if that is all of it."""
    if later and kind != REFERENCE:
        out.unread_bodies.append(name)
        return
    del out.per_file[name]
    (out.no_text if kind == REFERENCE else out.skipped).append(name)


def context_tokens_row(  # noqa: PLR0913 -- keyword-only; the count's whole configuration
    parts: list[Part],
    *,
    root: Path | None = None,
    target: str = "claude_code",
    method: str = METHOD,
    surface: str = SURFACE,
    plugin: str | None = None,
    left_out: list[str] | None = None,
    binding: tuple[object, ...] = (),
) -> Row:
    """Estimate the tokens `parts` add to every session, and what they add only when used.

    `measurement` is the always-on count: a skill, command or agent is listed by its name and
    description, and its body is loaded only when it is used. The bodies are counted apart, in
    `values.onInvoke`, because adding the two describes no session that ever happens. An agent's
    own prompt is in `values.separate`: it fills a context of its own, never this session's. What
    lies beside a skill is in `values.ifOpened`: it costs something only if the agent opens it.

    `plugin` is the name the agent puts before each listed part. `surface` is `NAMES_ONLY` to count
    as this tool did until 0.5.

    Files are named relative to `root` (the subject) in `values.perFile` and the `inputHash`, so
    the row recomputes to the same hash wherever the subject is checked out. A file that cannot be
    read as utf-8 is listed under `values.skipped`, one of which only the listing was read under
    `values.unreadBodies`, and anything known to be missing from the count under
    `values.notCounted`. If no file is readable, the row is `NotApplicable`.
    """
    # A file reached under two names is one file.
    found = {_subject_relative(p.path, root): (p.kind, p.path) for p in parts}
    named = [(name, kind, path) for name, (kind, path) in sorted(found.items())]
    written = surface == SURFACE
    seen = _count_parts(named, target, Listing(plugin, as_written=written))
    per_file, hashed = seen.per_file, sorted(seen.hashed)
    listed = any(kind in LISTED and per_file.get(n, {}).get("alwaysOn") for n, kind, _ in named)
    if written and listed and (more := list_form(target).get("more")):
        left_out = [*(left_out or []), more]

    if not per_file:
        none = not_measured(
            "cost.context_tokens",
            NOT_APPLICABLE,
            reasoning="; not counted: ".join(["no text files to count", *(left_out or [])]),
            inputs=([name for name, _, _ in named],),
            binding=binding,
        )
        return replace(none, values={"skipped": seen.skipped}) if seen.skipped else none

    scale = percent(target)
    whole = {
        key: sum(f.get(key, 0) for f in per_file.values())
        for key in ("alwaysOn", _ON_USE, _APART, _IF_OPENED)
    }
    total = whole.pop("alwaysOn")
    values: dict[str, object] = {
        **whole,
        "perFile": per_file,
    }
    lists = {
        "runsApart": seen.apart,
        "skipped": seen.skipped,
        "unreadBodies": seen.unread_bodies,
        "notText": seen.no_text,
    }
    values |= {key: names for key, names in lists.items() if names}
    if left_out:
        values["notCounted"] = list(left_out)

    return Row(
        attribute="cost.context_tokens",
        basis=RE_DERIVABLE,
        result=PASSED,
        input_hash=input_hash(
            *binding,
            "cost.context_tokens",
            hashed,
            method,
            scale,
            surface,
            *([plugin] if written else []),
        ),
        measurement=Measurement(
            unit="tokens", n=1, mean=total, min=total, max=total, percentiles={}
        ),
        conditions={
            "tokenizer": method,
            "percent": scale,
            "surface": surface,
            "files": len(per_file),
        },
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
