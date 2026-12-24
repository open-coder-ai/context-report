"""Writing the files the person asks for, which may lie in a folder someone else filled.

A file is never written through a link or over something this tool did not write, and it is
written beside its name and renamed, so a reader sees the old one or the new one.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from context_report.produce.paths import MAX_BYTES
from context_report.rows import PREDICATE_TYPE

#: Whether the text of a file that is there is something this tool wrote.
Ours = Callable[[str], bool]


class NotWrittenError(OSError):
    """The file was left as it was, and this says why."""


def link_in(path: str | Path, *, leaving: bool) -> tuple[Path, Path] | None:
    """The first link on the way to `path` and where it leads, or None.

    That is `path` itself, or a folder below the current one: links further up are the system's
    own, such as `/tmp` on a Mac. With `leaving`, a folder's link counts only when it leads out of
    the current folder.
    """
    here = Path.cwd().resolve()
    full = here / path
    for step in (*reversed(full.parents), full):
        if not os.path.islink(step):
            continue
        target = Path(os.path.realpath(step))
        if step == full or (
            Path(os.path.realpath(step.parent)).is_relative_to(here)
            and not (leaving and target.is_relative_to(here))
        ):
            return step, target
    return None


def refusal(path: str | Path, ours: Ours) -> str | None:
    """Why `path` would not be written, or None."""
    link = link_in(path, leaving=True)
    if link:
        return (
            f"{path} was not written: {link[0]} is a link to {link[1]}. Name a file behind no link"
        )
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(found.st_mode):
        return f"{path} was not written: it is not a regular file"
    if not found.st_size:
        return None
    if found.st_size <= MAX_BYTES and ours(Path(path).read_text("utf-8", errors="replace")):
        return None
    return (
        f"{path} was not written: what it holds was not written by context-report. "
        "Delete it, or name another file"
    )


def _new_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o644)


def write_text(path: str | Path, text: str, *, ours: Ours) -> None:
    """Write `text` to `path`, making its folders, unless `refusal` has a reason not to."""
    path = Path(path)
    why = refusal(path, ours)
    if why:
        raise NotWrittenError(why)
    path.parent.mkdir(parents=True, exist_ok=True)
    beside = path.parent / f".context-report-{secrets.token_hex(8)}.tmp"
    try:
        # "x": only a new file. Others may read it, and only its owner may write it.
        with open(beside, "x", encoding="utf-8", opener=_new_file) as f:
            f.write(text)
        if path.is_file():
            os.chmod(beside, stat.S_IMODE(os.stat(path).st_mode))
        os.replace(beside, path)
    finally:
        beside.unlink(missing_ok=True)


def json_that(holds: Callable[[Any], bool]) -> Ours:
    """A file of JSON that `holds` knows as one this tool writes."""

    def ours(text: str) -> bool:
        try:
            return holds(json.loads(text))
        except (ValueError, RecursionError):
            return False

    return ours


def starts_with(first: str) -> Ours:
    return lambda text: text.startswith(first)


#: A statement, of this version of the format.
is_statement = json_that(
    lambda doc: isinstance(doc, dict) and doc.get("predicateType") == PREDICATE_TYPE
)
