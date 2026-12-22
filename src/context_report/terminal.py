"""Print text that came from a file nobody here wrote."""

from __future__ import annotations

import sys


def printable(text: str) -> str:
    """`text` on one line, its control and other invisible characters spelled out.

    A plugin names its own events and files; printed raw, one could move the cursor or fake a line.
    """
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def emit(text: str) -> None:
    """Print, spelling out whatever this terminal's encoding cannot show."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(encoding, "backslashreplace").decode(encoding))  # noqa: T201
