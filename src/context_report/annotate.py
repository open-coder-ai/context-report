"""Show what `check` found where GitHub shows it: on the file, in the run summary, as outputs.

A plugin's own names reach these lines, and a runner obeys any line that starts with `::`, so
everything that came from the plugin is printed with commands switched off or escaped.
"""

from __future__ import annotations

import html
import os
import secrets
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from context_report.produce.findings import PROBLEM, Finding
from context_report.terminal import emit, printable

#: GitHub refuses a summary over 1 MiB; a character can take four bytes.
_LONGEST_SUMMARY = 200_000


@dataclass(frozen=True)
class Placed:
    """A finding and the folder its `path` starts from."""

    folder: Path
    finding: Finding


def _escaped(text: str) -> str:
    """The text after `::error ...::`, on one line."""
    return printable(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escaped_property(text: str) -> str:
    """A value between the commas of `::error file=...,title=...::`."""
    return _escaped(text).replace(":", "%3A").replace(",", "%2C")


def _commands(placed: list[Placed], workspace: Path) -> Iterator[str]:
    """One annotation per finding; the same one for several agents is shown once."""
    seen: set[tuple[str, str, str]] = set()
    for p in placed:
        f = p.finding
        where = Path(os.path.abspath(p.folder.resolve() / f.path))
        inside = where.is_relative_to(workspace.resolve())
        name = where.relative_to(workspace.resolve()).as_posix() if inside else ""
        if (name, f.severity, f.message) in seen:
            continue
        seen.add((name, f.severity, f.message))
        level = "error" if f.severity == PROBLEM else "warning"
        place = f"file={_escaped_property(name)}," if name else ""
        detail = f" ({f.detail})" if f.detail else ""
        said = _escaped(f"{f.message}{detail}. Fix: {f.fix}")
        yield f"::{level} {place}title=context-report::{said}"


def _append(path: str | None, text: str) -> None:
    if path:
        with Path(path).open("a", encoding="utf-8", errors="backslashreplace") as f:
            f.write(text)


def show(text: str, placed: list[Placed], environ: Mapping[str, str]) -> None:
    """Print `text`, annotate each finding, and write the run summary and the outputs."""
    token = secrets.token_hex(16)  # nothing in `text` can know it, so nothing can switch them on
    emit(f"::stop-commands::{token}")
    emit(text)
    emit(f"::{token}::")
    workspace = Path(environ.get("GITHUB_WORKSPACE") or ".")
    for command in _commands(placed, workspace):
        emit(command)
    problems = sum(p.finding.severity == PROBLEM for p in placed)
    shown = html.escape(text[:_LONGEST_SUMMARY])
    _append(environ.get("GITHUB_STEP_SUMMARY"), f"### context-report check\n\n<pre>{shown}</pre>\n")
    _append(
        environ.get("GITHUB_OUTPUT"), f"problems={problems}\nwarnings={len(placed) - problems}\n"
    )


def show_error(message: str) -> None:
    """A check that could not start."""
    emit(f"::error title=context-report::{_escaped(message)}")
