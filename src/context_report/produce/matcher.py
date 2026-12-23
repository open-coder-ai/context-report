"""Does a hook's `matcher` pick anything? Judged by the vendor's rules, without running anything.

Only what is certain, or close to it, is said: a pattern this module cannot follow gets no finding.
"""

from __future__ import annotations

import difflib
import re
import warnings
from functools import lru_cache
from typing import Any

from context_report.produce.findings import Finding, problem, warning

#: `*`, `**` and nothing at all pick everything, for every client.
_ALL = ("", "*", "**")
_EXACT = re.compile(r"[A-Za-z0-9_\-, |]+")
_NARROW_EXACT = re.compile(r"[A-Za-z0-9_|]+")
#: What every dialect refuses. Others, such as a named group, are written differently in each.
_REFUSED = (
    "nothing to repeat",
    "missing ), unterminated subpattern",
    "unbalanced parenthesis",
    "unterminated character set",
)
_GLOBAL_FLAGS = re.compile(r"\(\?[a-z]+\)")
#: Longer patterns are not tried, and only so many of the names one lists are compared.
_LONGEST = 200
_MOST_NAMES = 20
#: The most ways of matching one name that a pattern may have, counted by `_ways`.
_MOST_WAYS = 100_000
_NAME_LENGTH = 40
_REPEAT = re.compile(r"[*+?{]")
_REPEATED_GROUP = re.compile(r"\)[*+?{]")
#: Rust, and with it Codex, reads a repeated `^` or `$` that the others refuse.
_REPEATED_ANCHOR = re.compile(r"[\^$][*+?]")
_BARE_SERVER = re.compile(r"mcp__(?:(?!__).)+")
_SHOWN = 80


def _alternatives(pattern: str) -> list[str]:
    """The names a pattern spells out, without anchors and brackets around them."""
    return [w for part in re.split(r"[|,]", pattern) if (w := part.strip(" ^$()"))]


def _ways(pattern: str) -> int:
    """No fewer than the ways this pattern can match one name, which is what trying it may take.

    A repeat may end at any character. Each group may take any of its branches, empty ones too:
    many of those are as slow as a repeat around a group.
    """
    depth = branches = groups = 0
    for c in pattern:
        if c == "(":
            depth += 1
            groups += 1
        elif c == ")":
            depth -= 1
        elif c == "|" and depth > 0:
            branches += 1
    return int(_NAME_LENGTH ** len(_REPEAT.findall(pattern)) * (branches + 1) ** groups)


@lru_cache(maxsize=1024)
def _compiled(pattern: str) -> tuple[re.Pattern[str] | None, str | None]:
    """The pattern, or why no client can read it; neither when this module can't tell."""
    if len(pattern) > _LONGEST or "[]" in pattern or "[^]" in pattern:
        return None, None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            compiled = re.compile(pattern)
    except re.error as exc:
        return None, exc.msg if exc.msg in _REFUSED else None
    except (Warning, OverflowError, RecursionError):
        return None, None
    slow = _REPEATED_GROUP.search(pattern) or _ways(pattern) > _MOST_WAYS
    return (None if slow else compiled), None


def _is_exact(pattern: str, event: str, rules: dict[str, Any]) -> bool:
    """Whether the client compares names, rather than reading a regular expression."""
    if event in rules["narrow_exact_events"]:
        return bool(_NARROW_EXACT.fullmatch(pattern))
    return event in rules["exact_events"] and bool(_EXACT.fullmatch(pattern))


def _refusal(pattern: str, event: str, rules: dict[str, Any]) -> str | None:
    """What makes the pattern no regular expression, for a client that would read it as one."""
    if _is_exact(pattern, event, rules):
        return None
    if rules["javascript"] and _GLOBAL_FLAGS.search(pattern):
        return "JavaScript has no `(?i)`"
    if not rules["javascript"] and _REPEATED_ANCHOR.search(pattern):
        return None
    return _compiled(pattern)[1]


def _picks(pattern: str, event: str, names: list[str], rules: dict[str, Any]) -> bool | None:
    """Whether the pattern picks one of `names`; None when that can't be told."""
    if _is_exact(pattern, event, rules):
        return bool(set(_alternatives(pattern)) & set(names))
    compiled, _ = _compiled(pattern)
    if compiled is None:
        return None
    test = compiled.fullmatch if rules["whole_name"] else compiled.search
    return any(test(name) for name in rules.get("patterns", {}).get(event, names))


def _likely(pattern: str, names: list[str]) -> tuple[str | None, bool]:
    """The name the author probably meant, and whether every name given is a known one but for its
    capitals: only then is it certain that nothing is picked."""
    by_lower = {n.lower(): n for n in names}
    words = _alternatives(pattern)
    certain = all(w.lower() in by_lower for w in words)
    for word in words[:_MOST_NAMES]:
        if word.lower() in by_lower:
            return by_lower[word.lower()], certain
        close = difflib.get_close_matches(word[:_SHOWN].lower(), by_lower, n=1, cutoff=0.8)
        if close:
            return by_lower[close[0]], False
    return None, False


def _bare_server(pattern: str, event: str, rules: dict[str, Any]) -> str | None:
    """The MCP server a pattern names and no tool of it, where only a whole tool name would do."""
    words = _alternatives(pattern) if _is_exact(pattern, event, rules) else []
    return words[0] if words and all(_BARE_SERVER.fullmatch(w) for w in words) else None


def _nothing_picked(pattern: str, event: str, rules: dict[str, Any], target: str) -> Finding | None:
    """The finding for a pattern that picks none of the values this event is documented to have."""
    values = rules["values"].get(event)
    if values is None:
        return None
    of_tools = isinstance(values, str)  # the name of a list that several events share
    names = rules[values] if of_tools else values
    shown = pattern[:_SHOWN]
    if of_tools and "mcp" in pattern.lower():
        server = _bare_server(pattern, event, rules)
        if server is None:
            return None  # which tools an MCP server has is not known here
        text = f"the matcher `{shown}` names an MCP server and no tool, so the hook never runs"
        return problem("", text, f"write it as `{server[:_SHOWN]}__.*`")
    if _picks(pattern, event, names, rules) is not False:
        return None
    meant, only_capitals = _likely(pattern, names)
    text = f"the matcher `{shown}` picks no {target} {'tool' if of_tools else event + ' value'}"
    fix = f"did you mean `{meant}`?" if meant else f"use names such as {', '.join(names[:6])}"
    if only_capitals and _is_exact(pattern, event, rules):
        return problem("", f"{text}, so the hook never runs", fix)
    return warning("", f"{text} this tool knows, so the hook may never run", fix)


def judge(pattern: Any, event: str, rules: dict[str, Any], target: str) -> Finding | None:
    """What is wrong with an entry's `matcher`, by the `matchers` of the target's rules.

    The finding names no file: the caller knows which.
    """
    if not isinstance(pattern, str):
        return warning("", "its `matcher` is not text", "write it as text")
    if pattern in _ALL:
        return None
    shown = pattern[:_SHOWN]
    if event in rules["ignored_events"]:
        return warning(
            "",
            f"{target} ignores the matcher `{shown}` for {event}: the hook runs every time",
            "remove the matcher, and let the hook itself decide",
        )
    refusal = _refusal(pattern, event, rules)
    if refusal:
        return warning(
            "",
            f"the matcher `{shown}` is not a valid pattern, so the hook may never run",
            "correct the pattern; use * alone to match everything",
            refusal,
        )
    return _nothing_picked(pattern, event, rules, target)
