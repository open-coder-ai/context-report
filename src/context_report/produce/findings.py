"""One thing wrong with an artifact: where it is, what it causes, and how to fix it."""

from __future__ import annotations

from dataclasses import asdict, dataclass

PROBLEM = "problem"  #: part of the artifact does not work
WARNING = "warning"  #: it may not work, or not as written


@dataclass(frozen=True)
class Finding:
    """`path` is relative to the artifact, so the same artifact gives the same finding anywhere."""

    severity: str
    path: str
    message: str
    fix: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def problem(path: str, message: str, fix: str) -> Finding:
    return Finding(PROBLEM, path, message, fix)


def warning(path: str, message: str, fix: str) -> Finding:
    return Finding(WARNING, path, message, fix)
