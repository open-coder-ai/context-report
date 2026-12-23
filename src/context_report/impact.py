"""What an artifact costs the agent's context, moment by moment, for the text, JSON and page."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from context_report.produce.added import SESSION, WHEN, can_add, moment, unmeasured
from context_report.produce.discover import Hook
from context_report.produce.findings import PROBLEM, Finding, warning
from context_report.produce.layout import facts
from context_report.produce.parts import MCP_TOOLS
from context_report.rows import Row

_NAMED = 3  #: how many of the largest parts are named
#: One text's estimate may be this much too high: only beyond it is a skill called too long.
_MARGIN = 1.1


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


def summary(
    row: Row,
    target: str,
    left_out: list[str],
    *,
    hooks: Iterable[Hook] = (),
    added: Mapping[str, int] | None = None,
) -> dict[str, Any] | None:
    """`tokens` of a check; None when the artifact holds nothing that could reach the context.

    `left_out` is what the count of the files is known to miss. `added` is what each hook that ran
    put in the context, by hook id; None when none was run.
    """
    ran, added = added is not None, added or {}
    able = [h for h in hooks if can_add(target, h.event)]
    unheard = [h for h in able if h.hook_id not in added]
    left_out = [*left_out, *unmeasured(target, unheard, ran=ran)]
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
        "largest": used[:_NAMED],
        "separateAgents": len(separate),
        "largestSeparate": separate[:_NAMED],
        "ifOpened": sum(p["tokens"] for p in more),
        "filesBesideSkills": len(more),
        "largestIfOpened": more[:_NAMED],
        "keptOfASkill": kept,
        "longerThanKept": [p for p in used if kept and p["tokens"] > kept * _MARGIN],
        "atLeast": MCP_TOOLS in left_out or any(moment(target, h) == SESSION for h in unheard),
        "notCounted": left_out,
    }


def in_every_session(tokens: Mapping[str, Any]) -> int:
    """The files' part and what hooks add at the start: what a session holds before any work."""
    return tokens["alwaysOn"] + sum(h["tokens"] for h in tokens["hooks"] if h["when"] == SESSION)


def headline(tokens: Mapping[str, Any]) -> str:
    """The two numbers in a sentence; `at least` when something unknown comes on top."""
    about = "at least about" if tokens["atLeast"] else "about"
    used = f", {tokens['onInvoke']:,} more as its parts are used" * bool(tokens["onInvoke"])
    return f"{about} {in_every_session(tokens):,} tokens in every session{used}"


def over(
    limits: Limits, row: Row, tokens: Mapping[str, Any], target: str, hooks: Iterable[Hook]
) -> list[Finding]:
    """What is more than the user allows.

    A hook nobody has heard could pass the limit for every session unseen: that is a warning.
    """
    out = []
    if limits.skill is not None:
        out.extend(
            _over(
                p["path"],
                f"about {p['tokens']:,} tokens when it is used in {target}, over the limit of "
                f"{limits.skill:,} for one skill",
                "shorten it, or move what is not always needed to files beside it, which cost "
                "something only when they are opened",
            )
            for p in _largest(row.values.get("perFile", {}), "onInvoke")
            if p["tokens"] > limits.skill
        )
    if limits.session is not None:
        out.extend(_over_in_every_session(limits.session, tokens, target, hooks))
    return out


def _over_in_every_session(
    limit: int, tokens: Mapping[str, Any], target: str, hooks: Iterable[Hook]
) -> list[Finding]:
    heard = {h["hook"]: h["tokens"] for h in tokens["hooks"]}
    at_start = [h for h in hooks if can_add(target, h.event) and moment(target, h) == SESSION]
    total = in_every_session(tokens)
    if total > limit:
        parts = [(p["tokens"], p["path"], p["path"]) for p in tokens["largestAlwaysOn"]]
        parts += [(heard.get(h.hook_id, 0), h.source, _hook(h.hook_id)) for h in at_start]
        parts = sorted((p for p in parts if p[0]), key=lambda p: -p[0])[:_NAMED]
        named = ", ".join(f"{label} ({n:,})" for n, _, label in parts)
        text = f"about {total:,} tokens in every {target} session, over the limit of {limit:,}"
        fix = f"shorten the largest: {named}; of a skill its name and description count here"
        return [_over(parts[0][1], text, fix)]
    unheard = [h for h in at_start if h.hook_id not in heard]
    if not unheard:
        return []
    text = (
        f"what {_hook(unheard[0].hook_id)} adds to every {target} session is not known, so the "
        f"limit of {limit:,} may be passed"
    )
    fix = "start the hooks too, with `--run`; if they were started, make this one work"
    return [warning(unheard[0].source, text, fix)]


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
            f"{files} beside the skills: {tokens['ifOpened']:,} if the agent opens them all; "
            f"largest: {_named(tokens['largestIfOpened'])}"
        )
    if tokens["separate"]:
        agents = _count(tokens["separateAgents"], "separate agent")
        out.append(
            f"{agents}: {tokens['separate']:,} in contexts of their own, not in this session; "
            f"largest: {_named(tokens['largestSeparate'])}"
        )
    if tokens["longerThanKept"]:
        kept = f"only the first {tokens['keptOfASkill']:,} tokens of a skill are sure to stay"
        out.append(
            f"over {target}'s documented limit ({kept} when a long session is shortened): "
            + _named(tokens["longerThanKept"])
        )
    return out
