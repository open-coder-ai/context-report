"""One found line in plain words: what this plugin does, in about ten words.

The phrases are in `data/safety.json` under `says`. This words what was found; it finds nothing.
"""

from __future__ import annotations

import re
from typing import Any

_SHOWN = 60
_HOST = re.compile(r"\bhttps?://([A-Za-z0-9.-]{1,200})")
_URL = re.compile(r"\bhttps?://[^\s\"']{1,500}")
_PROGRAM = re.compile(
    r"[\w.@-]{1,60}\.(?:py|sh|bash|zsh|js|mjs|cjs|ts|ps1|psm1|bat|cmd|rb|pl|php)\b"
)
_PACKAGE = re.compile(
    r"\b(?:(?:npm|pnpm|yarn|bun)\s+(?:i|install|add)|npx|bunx|uvx|pipx\s+(?:install|run)"
    r"|(?:pip3?|brew|apt|apt-get|cargo|go|gem|uv\s+pip|uv\s+tool)\s+install|uv\s+add)"
    r"\s+(?:-{1,2}[\w-]{1,30}\s+){0,4}[\"']?([@A-Za-z][\w@./:-]{0,80})"
)
_SENDS = re.compile(r"(?:\s-d\b|--data|\bPOST\b|\.post\(|\bdata\s*=|\bbody\s*:)")


def short(text: str) -> str:
    return text if len(text) <= _SHOWN else text[: _SHOWN - 1] + "…"


def program(command: str) -> str:
    """The script a command runs, else the program it starts."""
    if found := _PROGRAM.search(_URL.sub(" ", command)):  # a name in an address is not run
        return short(found[0])
    first = next(iter(command.split(maxsplit=1)), "a command")
    return short(first.strip("\"'").rsplit("/", 1)[-1])


def when(phrases: dict[str, Any], event: str, matcher: Any) -> str:
    """When a hook of this event runs; only an unfiltered one is said to run every time."""
    known = phrases["when"].get(event.lower())
    if not known:
        return f"on {short(event)}"
    every, some = known
    return every if matcher in (None, "", "*") else some


def words(phrases: dict[str, Any], sentences: dict[str, str], ident: str, line: str) -> str:
    """What one line that was found does; the family's sentence when nothing closer can be said."""
    host = _HOST.search(line)
    if ident in ("net-out", "address", "download-run") and host:
        key = ident if ident != "net-out" else "sends" if _SENDS.search(line) else "contacts"
        return phrases[key].format(short(host[1]))
    if ident in ("keys-read", "check-off", "access-wider", "writes-outside", "agent-rules"):
        for pattern, phrase in phrases[ident]:
            if found := re.search(pattern, line):
                return phrase.format(short(found[found.lastindex or 0]))
    if ident == "new-package" and (found := _PACKAGE.search(line)):
        return phrases[ident].format(short(found[1]))
    return phrases["plain"].get(ident) or sentences[ident]
