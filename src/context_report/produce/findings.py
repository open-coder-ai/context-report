"""What a check found: each thing wrong, what it causes and how to fix it."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PROBLEM = "problem"  #: part of the artifact does not work
WARNING = "warning"  #: it may not work, or not as written


@dataclass(frozen=True)
class Finding:
    """`path` is relative to the artifact, so the same artifact gives the same finding anywhere."""

    severity: str
    path: str
    message: str
    fix: str
    #: What a parser said. Shown by `check`, kept out of rows: Python and YAML versions word it
    #: differently, and a row must come out the same everywhere.
    detail: str = field(default="", compare=False)
    #: Nothing is broken: it is more than a limit the user set for `check`. Never in a row.
    over_limit: bool = field(default=False, compare=False)

    def to_dict(self) -> dict[str, str]:
        """The finding as it goes into a row."""
        return {k: v for k, v in asdict(self).items() if k not in ("detail", "over_limit")}


@dataclass(frozen=True)
class Checked:
    """One artifact checked for one agent."""

    name: str
    kind: str
    target: str
    findings: list[Finding]
    #: hook id -> its status, and why. Read only: starts, broken or unknown. With `--run`: ran,
    #: failed, broken or unknown.
    hooks: dict[str, dict[str, str]]
    #: always-on and on-invoke token estimates; None when the artifact has no text to count.
    tokens: dict[str, Any] | None
    #: the folder each finding's `path` starts from.
    folder: str = "."
    #: What its files can do on the computer: facts, warnings, and what was not looked at.
    safety: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return not any(f.severity == PROBLEM for f in self.findings)


def problem(path: str, message: str, fix: str, detail: str = "") -> Finding:
    return Finding(PROBLEM, path, message, fix, detail)


def warning(path: str, message: str, fix: str, detail: str = "") -> Finding:
    return Finding(WARNING, path, message, fix, detail)
