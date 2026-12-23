"""Print text that came from a file nobody here wrote.

A CI runner reads what is printed and obeys some of it: a line that starts with `::`, and `##[` in
any place. So every text of a plugin goes through `printable`, and every line of an output again.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from typing import Any


def spelled_out(text: str) -> str:
    """`text` on one line, its control and other invisible characters spelled out, and no `##[`."""
    shown = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)
    return shown.replace("##[", "#\\x23[")


def printable(text: str) -> str:
    """The same, fit to start a line too.

    A plugin names its own events and files; printed raw, one could move the cursor, fake a line, or
    give a CI runner a command.
    """
    shown = spelled_out(text)
    start = len(shown) - len(shown.lstrip())
    return f"{shown[:start]}\\x3a{shown[start + 1 :]}" if shown.startswith("::", start) else shown


def lines(each: Iterable[str]) -> str:
    """These lines as one text. None can become two, or a command, whatever stands in it."""
    return "\n".join(printable(line) for line in each)


def as_json(doc: Any) -> str:
    """The document for a script. JSON spells out what cannot be seen; `##[` it would leave."""
    return json.dumps(doc, indent=2).replace("##[", "#\\u0023[")


def emit(text: str) -> None:
    """Print, spelling out whatever this terminal's encoding cannot show."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(encoding, "backslashreplace").decode(encoding))  # noqa: T201
