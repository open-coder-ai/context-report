"""Does a hook's `matcher` pick anything? Judged by the vendor's rules, without running anything.

Only what is certain, or close to it, is said: a pattern this module cannot follow gets no finding.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from context_report.produce.findings import Finding, problem, warning
from context_report.produce.pattern import InvalidPatternError, Pattern, UnknownPatternError

#: `*`, `**` and nothing at all pick everything, for every client.
_ALL = ("", "*", "**")
#: Patterns that pick every name: where a matcher is ignored, they ask for what happens anyway.
_EVERYTHING = (".*", "^.*", ".*$", "^.*$")
_EXACT = re.compile(r"[A-Za-z0-9_\-, |]+")
_NARROW_EXACT = re.compile(r"[A-Za-z0-9_|]+")
_GLOBAL_FLAGS = re.compile(r"\(\?[a-z]+\)")
#: Rust, and with it Codex, reads a repeated `^` or `$` that JavaScript refuses.
_REPEATED_ANCHOR = re.compile(r"[\^$][*+?]")
#: Longer patterns are not tried, and only so many of the names one lists are compared.
_LONGEST = 200
_MOST_NAMES = 20
#: The most steps counted for all the matchers of one plugin, a few seconds at worst. After it a
#: matcher is not judged, and `Judge.left_out` says so.
_MOST_STEPS = 20_000_000
_COMPARING = 20_000  #: what looking for the closest name counts as
_BARE_SERVER = re.compile(r"mcp__(?:(?!__).)+")
_SHOWN = 80


def _alternatives(pattern: str) -> list[str]:
    """The names a pattern spells out, without anchors and brackets around them."""
    return [w for part in re.split(r"[|,]", pattern) if (w := part.strip(" ^$()"))]


def _is_exact(pattern: str, event: str, rules: dict[str, Any]) -> bool:
    """Whether the client compares names, rather than reading a regular expression."""
    if event in rules["narrow_exact_events"]:
        return bool(_NARROW_EXACT.fullmatch(pattern))
    return event in rules["exact_events"] and bool(_EXACT.fullmatch(pattern))


def _bare_server(words: list[str]) -> str | None:
    """The MCP server these names are of, when not one of them names a tool."""
    return words[0] if words and all(_BARE_SERVER.fullmatch(w) for w in words) else None


class Judge:
    """Judges the matchers of one plugin for one client, by the `matchers` of the client's rules."""

    def __init__(self, rules: dict[str, Any], target: str) -> None:
        self._rules = rules
        self._target = target
        self._left = _MOST_STEPS
        self._known: dict[tuple[str, str], Finding | None] = {}
        #: How many matchers there was no time for.
        self.left_out = 0

    def __call__(self, pattern: Any, event: str) -> Finding | None:
        """What is wrong with this `matcher`. The finding names no file: the caller knows which."""
        if not isinstance(pattern, str):
            return warning("", "its `matcher` is not text", "write it as text")
        if (event, pattern) not in self._known:
            self._known[event, pattern] = self._judge(pattern, event)
        return self._known[event, pattern]

    def _spend(self, steps: int) -> bool:
        """Whether there is still time for this; if so it is taken off."""
        if steps > self._left:
            return False
        self._left -= steps
        return True

    def _judge(self, pattern: str, event: str) -> Finding | None:
        if pattern in _ALL:
            return None
        shown = pattern[:_SHOWN]
        if event in self._rules["ignored_events"]:
            if pattern in _EVERYTHING:
                return None
            return warning(
                "",
                f"{self._target} ignores the matcher `{shown}` for {event}: the hook runs every "
                "time",
                "remove the matcher, and let the hook itself decide",
            )
        exact = _is_exact(pattern, event, self._rules)
        try:
            read = None if exact else self._read(pattern)
        except UnknownPatternError:
            return None
        except InvalidPatternError as exc:
            return warning(
                "",
                f"the matcher `{shown}` is not a valid pattern, so the hook may never run",
                "correct the pattern; use * alone to match everything",
                str(exc),
            )
        return self._nothing_picked(pattern, event, read)

    def _read(self, pattern: str) -> Pattern:
        if len(pattern) > _LONGEST:
            raise UnknownPatternError("too long")
        if self._rules["javascript"]:
            if _GLOBAL_FLAGS.search(pattern):
                raise InvalidPatternError("JavaScript has no `(?i)`")
            if _REPEATED_ANCHOR.search(pattern) and "\\" not in pattern and "[" not in pattern:
                raise InvalidPatternError("nothing to repeat")
        return Pattern(pattern)

    def _picks(self, read: Pattern, event: str, names: list[str]) -> bool | None:
        """Whether the pattern picks one of the names; None when there is no time left to tell."""
        names = self._rules.get("patterns", {}).get(event, names)
        if not self._spend(read.size * sum(len(n) + 1 for n in names)):
            return None
        return any(read.picks(n, whole=self._rules["whole_name"]) for n in names)

    def _likely(self, words: list[str], names: list[str]) -> str | None:
        """The name the author probably meant."""
        by_lower = {n.lower(): n for n in names}
        for word in words[:_MOST_NAMES]:
            if word.lower() in by_lower:
                return by_lower[word.lower()]
            if not self._spend(_COMPARING):
                return None
            lower = word[:_SHOWN].lower()
            close = difflib.get_close_matches(lower, by_lower, n=1, cutoff=0.8)
            if close:
                return by_lower[close[0]]
        return None

    def _nothing_picked(self, pattern: str, event: str, read: Pattern | None) -> Finding | None:
        """The finding for a matcher that picks none of the values this event is known to have.

        `read` is the pattern, or None when the client compares whole names.
        """
        values = self._rules["values"].get(event)
        if values is None:
            return None
        of_tools = isinstance(values, str)  # the name of a list that several events share
        names = self._rules[values] if of_tools else values
        shown, words = pattern[:_SHOWN], _alternatives(pattern)
        if of_tools and "mcp" in pattern.lower():
            server = None if read else _bare_server(words)
            if server is None:
                return None  # which tools an MCP server has is not known here
            text = f"the matcher `{shown}` names an MCP server and no tool, so the hook never runs"
            return problem("", text, f"write it as `{server[:_SHOWN]}__.*`")
        picked = bool(set(words) & set(names)) if read is None else self._picks(read, event, names)
        self.left_out += picked is None
        if picked is not False:
            return None
        meant = self._likely(words, names)
        what = "tool" if of_tools else f"{event} value"
        text = f"the matcher `{shown}` picks no {self._target} {what}"
        fix = f"did you mean `{meant}`?" if meant else f"use names such as {', '.join(names[:6])}"
        lower = {n.lower() for n in names}
        if read is None and words and all(w.lower() in lower for w in words):
            return problem("", f"{text}, so the hook never runs", fix)
        return warning("", f"{text} this tool knows, so the hook may never run", fix)


def judge(pattern: Any, event: str, rules: dict[str, Any], target: str) -> Finding | None:
    """`Judge` for a single matcher."""
    return Judge(rules, target)(pattern, event)


def picks_value(
    pattern: Any, event: str, value: str | None, rules: dict[str, Any], who: str
) -> bool:
    """Whether this matcher lets `value` through; True as well where that can't be told."""
    everything = not isinstance(pattern, str) or pattern in _ALL or value is None
    if everything or event in rules["ignored_events"]:
        return True
    if _is_exact(pattern, event, rules):
        return value in _alternatives(pattern)
    try:
        return Judge(rules, who)._read(pattern).picks(value, whole=rules["whole_name"])
    except InvalidPatternError:
        return False
    except UnknownPatternError:
        return True
