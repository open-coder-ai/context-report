"""What an artifact costs the agent's context, moment by moment, for the text, JSON and page."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from context_report.produce.added import SESSION, WHEN, can_add, moment, unmeasured, unstarted
from context_report.produce.cost import METHOD, percent
from context_report.produce.discover import Hook
from context_report.produce.layout import facts
from context_report.produce.parts import MCP_TOOLS, named
from context_report.rows import Row

_NAMED = 3  #: how many of the largest parts are named
#: One text's estimate may be this much too high: only beyond it is a skill called too long.
_MARGIN = 1.1


def _largest(per_file: Mapping[str, Mapping[str, int]], key: str) -> list[dict[str, Any]]:
    """The parts with the most text under `key`, largest first."""
    sizes = sorted(((f.get(key, 0), name) for name, f in per_file.items()), key=lambda s: -s[0])
    return [{"path": name, "tokens": n} for n, name in sizes if n]


def summary(  # noqa: PLR0913 -- what each part of it is taken from
    row: Row,
    target: str,
    left_out: list[str],
    *,
    hooks: Iterable[Hook] = (),
    others: Iterable[Hook] = (),
    added: Mapping[str, int] | None = None,
) -> dict[str, Any] | None:
    """`tokens` of a check; None when the artifact holds nothing that could reach the context.

    `left_out` is what the count of the files is known to miss. `added` is what each hook that ran
    put in the context, by hook id; None when none was run. `others` are hooks that are no command.
    """
    ran, added = added is not None, added or {}
    able = [h for h in hooks if can_add(target, h)]
    unheard = [h for h in able if h.hook_id not in added]
    never = [h for h in others if can_add(target, h)]
    skipped = (row.values or {}).get("skipped", [])
    if skipped:
        left_out = [*left_out, f"{named(skipped)}: not text, or too much to read here"]
    left_out = [*left_out, *unmeasured(target, unheard, ran=ran), *unstarted(target, never)]
    counted = [h for h in able if h.hook_id in added]
    if not (row.measurement or left_out or counted):
        return None
    per_file = row.values.get("perFile", {}) if row.measurement else {}
    used, separate = _largest(per_file, "onInvoke"), _largest(per_file, "separate")
    more = _largest(per_file, "ifOpened")
    kept = facts("context").get(target, {}).get("skill_kept")
    return {
        "alwaysOn": sum(f["alwaysOn"] for f in per_file.values()),
        "onInvoke": sum(p["tokens"] for p in used),
        "separate": sum(p["tokens"] for p in separate),
        "hooks": [
            {"hook": h.hook_id, "when": moment(target, h), "tokens": added[h.hook_id]}
            for h in counted
        ],
        "largest": used[:_NAMED],
        "separateAgents": len(separate),
        "runsApart": [p for p in separate if p["path"] in (row.values or {}).get("runsApart", ())],
        "largestSeparate": separate[:_NAMED],
        "ifOpened": sum(p["tokens"] for p in more),
        "filesBesideSkills": len(more),
        "largestIfOpened": more[:_NAMED],
        "keptOfASkill": kept,
        "longerThanKept": [p for p in used if kept and p["tokens"] > kept * _MARGIN],
        "atLeast": MCP_TOOLS in left_out
        or bool(skipped)
        or any(moment(target, h) == SESSION for h in [*unheard, *never]),
        "estimate": method(target),
        "notCounted": left_out,
    }


def method(target: str) -> dict[str, Any]:
    """How the numbers for this agent are made, and how far off they may be."""
    rules = facts("context").get(target, {})
    return {
        "method": METHOD,
        "percent": percent(target),
        "range": rules.get("percent_range"),
        "said": rules.get("percent_said", "never compared with a model of this agent"),
    }


def how(target: str) -> str:
    """The same in a sentence, for a reader who sees `about N tokens`."""
    known = method(target)
    times = f"{known['percent'] / 100:g}"
    return f"Tokens for {target} are estimates: words and marks times {times}, {known['said']}."


def in_every_session(tokens: Mapping[str, Any]) -> int:
    """The files' part and what hooks add at the start: what a session holds before any work."""
    return tokens["alwaysOn"] + sum(h["tokens"] for h in tokens["hooks"] if h["when"] == SESSION)


def headline(tokens: Mapping[str, Any]) -> str:
    """The two numbers in a sentence; `at least` when something unknown comes on top."""
    about = "at least about" if tokens["atLeast"] else "about"
    used = f", {tokens['onInvoke']:,} more as its parts are used" * bool(tokens["onInvoke"])
    return f"{about} {in_every_session(tokens):,} tokens in every session{used}"


def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def _named(parts: list[dict[str, Any]]) -> str:
    """The first few by name; how many more there are is said, not listed."""
    more = len(parts) - _NAMED
    named = ", ".join(f"{p['path']} ({p['tokens']:,})" for p in parts[:_NAMED])
    return named + (f" and {more} more" if more > 0 else "")


def _hook(hook_id: str) -> str:
    event, _, index = hook_id.rpartition(":")
    return f"{event} hook {int(index) + 1}"


def details(tokens: Mapping[str, Any], target: str) -> list[str]:
    """What stands behind the two numbers, a line each; empty when there is nothing to add."""
    out = []
    speaking = [h for h in tokens["hooks"] if h["tokens"]]
    for h in speaking:
        told = f"{_hook(h['hook'])} adds {h['tokens']:,} {WHEN[h['when']]}"
        out.append(told + (", counted above" if h["when"] == SESSION else ""))
    silent = len(tokens["hooks"]) - len(speaking)
    if silent:
        out.append(f"{_count(silent, 'hook')} added nothing when sent a test event")
    if tokens["onInvoke"] > sum(p["tokens"] for p in tokens["largest"][:1]):
        out.append(f"largest when used: {_named(tokens['largest'])}")
    if tokens["ifOpened"]:
        files = _count(tokens["filesBesideSkills"], "more file")
        out.append(
            f"{files} beside the skills or named by them: {tokens['ifOpened']:,} if the agent "
            f"opens them all; largest: {_named(tokens['largestIfOpened'])}"
        )
    if tokens["separate"]:
        agents = _count(tokens["separateAgents"], "separate agent")
        out.append(
            f"{agents}: {tokens['separate']:,} in contexts of their own, not in this session; "
            f"largest: {_named(tokens['largestSeparate'])}"
        )
    if tokens["runsApart"]:
        there = _named(tokens["runsApart"])
        out.append(f"run as a separate agent, with these tokens there: {there}")
    if tokens["longerThanKept"]:
        kept = f"only the first {tokens['keptOfASkill']:,} tokens of a skill are sure to stay"
        out.append(
            f"over {target}'s documented limit ({kept} when a long session is shortened): "
            + _named(tokens["longerThanKept"])
        )
    return out
