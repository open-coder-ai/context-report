"""One thing wrong with an artifact: where it is, what it causes, and how to fix it."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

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

    def to_dict(self) -> dict[str, str]:
        """The finding as it goes into a row."""
        return {k: v for k, v in asdict(self).items() if k != "detail"}


def problem(path: str, message: str, fix: str, detail: str = "") -> Finding:
    return Finding(PROBLEM, path, message, fix, detail)


def warning(path: str, message: str, fix: str, detail: str = "") -> Finding:
    return Finding(WARNING, path, message, fix, detail)
