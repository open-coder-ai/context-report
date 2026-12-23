"""What an artifact costs the agent's context, moment by moment, for the text, JSON and page."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from context_report.produce.added import (
    SESSION,
    WHEN,
    can_add,
    can_speak,
    moment,
    unmeasured,
    unstarted,
)
from context_report.produce.cost import METHOD, percent
from context_report.produce.discover import Hook
from context_report.produce.findings import PROBLEM, Finding, warning
from context_report.produce.layout import facts
from context_report.produce.parts import MCP_TOOLS, named
from context_report.rows import Row

_NAMED = 3  #: how many of the largest parts are named
#: One text's estimate may be this much too high: only beyond it is a skill called too long.
_MARGIN = 1.1


#: What a limit is held against when an artifact holds nothing that could reach the context.
NOTHING: Mapping[str, Any] = {"alwaysOn": 0, "largestAlwaysOn": [], "hooks": [], "notCounted": []}


@dataclass(frozen=True)
class Limits:
    """The most tokens a user allows; None where there is no limit."""

    #: For each skill or command, when it is used.
    skill: int | None = None
    #: For all that stands in every session, what hooks add at the start included.
    session: int | None = None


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
    never = [h for h in others if can_speak(target, h)]
    skipped = (row.values or {}).get("skipped", [])
    if skipped:
        left_out = [*left_out, f"{named(skipped)}: not text, or too much to read here"]
    if (row.values or {}).get("unreadBodies"):
        told = named(row.values["unreadBodies"])
        left_out = [*left_out, f"what {told} adds when used: too much to read here"]
    if (row.values or {}).get("notText"):
        told = named(row.values["notText"])
        left_out = [*left_out, f"{told}: beside a skill or named by it, and not text"]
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
        "largestAlwaysOn": _largest(per_file, "alwaysOn")[:_NAMED],
        "listAdds": _list_adds(per_file, target),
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


def _list_adds(per_file: Mapping[str, Mapping[str, int]], target: str) -> str | None:
    """How much more the agent's list of skills and agents takes, if this artifact is in it."""
    listed = any(
        f["alwaysOn"] and (f.get("onInvoke") or f.get("separate")) for f in per_file.values()
    )
    return facts("context").get(target, {}).get("list_adds") if listed else None


def method(target: str) -> dict[str, Any]:
    """How the numbers for this agent are made, and how far off they may be."""
    rules = facts("context").get(target, {})
    return {
        "method": METHOD,
        "percent": percent(target),
        "range": rules.get("percent_range"),
        "said": rules.get("percent_said", "never compared with a model of this agent"),
    }


def likely(tokens: int, target: str) -> str:
    """Between which numbers this one is, if the text is like most that were measured."""
    known = method(target)
    if not known["range"]:
        return "never compared with a model"
    low, high = (round(tokens * edge / known["percent"]) for edge in known["range"])
    return f"most likely {low:,} to {high:,}" if low < high else "an estimate"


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


def over(  # noqa: PLR0913 -- what each limit is held against
    limits: Limits,
    row: Row,
    tokens: Mapping[str, Any],
    target: str,
    hooks: Iterable[Hook],
    *,
    others: Iterable[Hook] = (),
    ran: bool = False,
    mcp: str = "",
    away: list[str] | None = None,
    stopped: str | None = None,
) -> list[Finding]:
    """What is more than the user allows, and what keeps a limit from being checked.

    A limit that could not be checked is not met. What this tool never measures, or was not asked
    to, is a warning: the user knows of it, and `--strict` makes it count. `mcp` is the file that
    lists MCP servers, `away` the links to skills and commands that lead out of the plugin.
    """
    values, out = row.values or {}, []
    if limits == Limits():
        return out
    lost = values.get("skipped", [])
    if limits.skill is not None:  # that of every session is known without the bodies
        lost = [*lost, *values.get("unreadBodies", [])]
    if lost:
        text = f"{named(lost)}: not text, or too much to read here, so a limit can't be checked"
        out.append(_over(lost[0], text, "make it UTF-8 text, all parts under 10 MB together"))
    if stopped:
        text = f"the search for files the skills name stopped after {stopped}, so not all is known"
        out.append(_over("", text, "make the skills shorter, or name fewer files in them"))
    if away:
        text = f"{named(away)}: leads out of the plugin, so no limit can be checked for it"
        out.append(_over(away[0], text, "put the file itself into the plugin"))
    if limits.skill is not None:
        out.extend(
            _over(
                p["path"],
                f"about {p['tokens']:,} tokens when it is used in {target}, over the limit of "
                f"{limits.skill:,} for one skill",
                "shorten it, or move what is not always needed to files beside it, which cost "
                "something only when they are opened",
            )
            for p in _largest(values.get("perFile", {}), "onInvoke")
            if p["tokens"] > limits.skill
        )
    if limits.session is not None:
        at_start = [h for h in hooks if can_add(target, h) and moment(target, h) == SESSION]
        never = [h for h in others if can_speak(target, h) and moment(target, h) == SESSION]
        out.extend(_too_much_in_every_session(limits.session, tokens, target, at_start))
        out.extend(_unheard(limits.session, tokens, target, at_start, ran=ran))
        out.extend(_never_measured(limits.session, tokens, target, never, mcp))
    return out


def _too_much_in_every_session(
    limit: int, tokens: Mapping[str, Any], target: str, at_start: list[Hook]
) -> list[Finding]:
    total = in_every_session(tokens)
    if total <= limit:
        return []
    heard = {h["hook"]: h["tokens"] for h in tokens["hooks"]}
    parts = [(p["tokens"], p["path"], p["path"]) for p in tokens["largestAlwaysOn"]]
    parts += [(heard.get(h.hook_id, 0), h.source, _hook(h.hook_id)) for h in at_start]
    parts = sorted((p for p in parts if p[0]), key=lambda p: -p[0])[:_NAMED]
    largest = ", ".join(f"{label} ({n:,})" for n, _, label in parts)
    text = f"about {total:,} tokens in every {target} session, over the limit of {limit:,}"
    fix = f"shorten the largest: {largest}; of a skill its name and description count here"
    return [_over(parts[0][1], text, fix)]


def _unheard(
    limit: int, tokens: Mapping[str, Any], target: str, at_start: list[Hook], *, ran: bool
) -> list[Finding]:
    """The session-start hooks whose text nobody has: a failure if they ran, else only a gap."""
    heard = {h["hook"] for h in tokens["hooks"]}
    out = []
    for h in (h for h in at_start if h.hook_id not in heard):
        text = f"what {_hook(h.hook_id)} adds to every {target} session is not known, so the limit "
        if ran:
            text += f"of {limit:,} could not be checked"
            fix = "it was started, and its end does not tell what it adds: make it work here"
            out.append(_over(h.source, text, fix))
        else:
            text += f"of {limit:,} may be passed"
            out.append(warning(h.source, text, "start the hooks too, with `--run`"))
    return out


def _never_measured(
    limit: int, tokens: Mapping[str, Any], target: str, never: list[Hook], mcp: str
) -> list[Finding]:
    """What adds to every session and is beyond this tool: one hook of the kind stands for all."""
    sources = [(h.source, f"a hook of the type `{h.command}` adds") for h in never[:1]]
    if MCP_TOOLS in tokens["notCounted"]:
        sources.append((mcp, "the plugin's MCP servers add"))
    fix = "look at it yourself, for example with the agent's own view of its context"
    return [
        warning(
            path,
            f"what {what} to every {target} session is never measured here, so the limit of "
            f"{limit:,} may be passed",
            fix,
        )
        for path, what in sources
    ]


def _over(path: str, message: str, fix: str) -> Finding:
    return Finding(PROBLEM, path, message, fix, over_limit=True)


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
    if tokens["listAdds"]:
        out.append(
            f"names and descriptions are counted; {target}'s own list of them adds "
            f"{tokens['listAdds']}"
        )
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
        free = (tokens.get("limits") or {}).get("skill") is not None
        out.append(
            f"run as a separate agent, with these tokens there: {there}" + ", not limited" * free
        )
    if tokens["longerThanKept"]:
        kept = f"only the first {tokens['keptOfASkill']:,} tokens of a skill are sure to stay"
        out.append(
            f"over {target}'s documented limit ({kept} when a long session is shortened): "
            + _named(tokens["longerThanKept"])
        )
    return out
