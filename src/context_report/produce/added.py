"""What a hook puts in the agent's context, and when: its output, read by the agent's own rules."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from context_report.produce.cost import estimate
from context_report.produce.discover import Hook
from context_report.produce.layout import facts
from context_report.produce.matcher import picks_value
from context_report.produce.payloads import REFUSES, printed

SESSION, PROMPT, TOOL, SEPARATE = "session", "prompt", "tool", "agent"
SKILL, OTHER = "skill", "other"
#: How each moment is told.
WHEN = {
    SESSION: "at the start of every session",
    PROMPT: "with every prompt",
    TOOL: "with a tool call",
    SEPARATE: "in a separate agent",
    SKILL: "while the skill that holds it is in use",
    OTHER: "now and then",
}
#: The names under which any of the agents takes text for its model.
_MEANT = ("additionalContext", "additional_context")
#: What makes a line of JSON an answer to the agent, and not text that happens to be JSON.
_ANSWERS = frozenset(
    {*_MEANT, "continue", "decision", "hookSpecificOutput", "reason", "stopReason", "systemMessage"}
)
#: No more than this is counted of one text: it is more than any context holds.
_MOST_READ = 1_000_000
#: A text for the model, and which limit holds for it: `default`, `own` or none.
_Text = tuple[str, "str | None"]


@dataclass(frozen=True)
class Added:
    """What one run of a hook put in the context."""

    #: None when the run can't tell.
    tokens: int | None
    #: Longer than the client passes on: what it said, and what became of it.
    cut: str | None = None
    #: It printed text for the model in a form this client does not read.
    lost: bool = False


def _rules(target: str) -> dict[str, Any]:
    return facts("context").get(target, {})


def _at(doc: Any, path: Iterable[str]) -> Any:
    for key in path:
        doc = doc.get(key) if isinstance(doc, dict) else None
    return doc


def can_add(target: str, event: str) -> bool:
    """Whether anything a hook on this event says can reach the model."""
    rules = _rules(target)
    if not rules:
        return False
    listed = [rules["plain"], rules["exit_2"]["stderr"], *(f["events"] for f in rules["fields"])]
    return any(event in events for events in listed)


def _picks(target: str, hook: Hook, value: str | None) -> bool:
    matchers = facts("rules")[target]["matchers"]
    return picks_value(hook.matcher, hook.event, value, matchers, target)


def moment(target: str, hook: Hook) -> str:
    """When the text of this hook comes: a session-start hook may be for a resumed one only."""
    if hook.inside_part:
        return SKILL
    rules = _rules(target)
    named = (m for m, events in rules.get("moments", {}).items() if hook.event in events)
    when = next(named, OTHER)
    return OTHER if when == SESSION and not _picks(target, hook, rules["startup"]) else when


def sample(target: str, hook: Hook) -> dict[str, Any]:
    """The fields the client sends for this event besides those every event has.

    A session-start hook that is only for one kind of start is told of that one.
    """
    fields = dict(_rules(target).get("samples", {}).get(hook.event, {}))
    if "source" in fields and not _picks(target, hook, fields["source"]):
        values = facts("rules")[target]["matchers"]["values"].get(hook.event, ())
        fields["source"] = next((v for v in values if _picks(target, hook, v)), fields["source"])
    return fields


def _parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _is_plain(text: str) -> bool:
    """Whether output that is no JSON object is text, and not an answer the client can't read."""
    if not (text.startswith("{") and text.endswith("}")):
        return True
    lines = [_parsed(ln) for ln in text.splitlines() if ln.strip()]
    whole = len(lines) > 1 and all(ln is not None for ln in lines)
    return whole and not any(isinstance(ln, dict) and _ANSWERS & ln.keys() for ln in lines)


def _taken(target: str, event: str, doc: Any, *, background: bool = False) -> list[_Text]:
    """The texts this client takes for its model from the JSON a hook printed."""
    rules = _rules(target)
    own = rules["names_event"]
    if not isinstance(doc, dict) or (own and own[0] in doc and _at(doc, own) != event):
        return []
    return [
        (value, field.get("limit"))
        for field in rules["fields"]
        if event in field["events"] and (field.get("in_background") or not background)
        if "only_if" not in field or _at(doc, field["only_if"][0]) == field["only_if"][1]
        if isinstance(value := _at(doc, field["path"]), str) and value.strip()
    ]


def _meant(doc: Any) -> bool:
    """Whether this JSON holds text for a model in the form of any agent."""
    if not isinstance(doc, dict):
        return False
    inner = [doc, *(v for v in doc.values() if isinstance(v, dict))]
    return any(isinstance(d.get(k), str) and d[k].strip() for d in inner for k in _MEANT)


def _in_background(target: str, hook: Hook) -> bool:
    known = _rules(target)["background"]
    return bool(known) and any(hook.handler.get(s) is True for s in known["settings"])


def _from_background(target: str, event: str, text: str) -> tuple[list[_Text], Any]:
    """What a hook that ran in the background tells the model, and the JSON that was in."""
    lines = text.splitlines() if _rules(target)["background"]["any_line"] else []
    docs = [d for d in map(_parsed, [text, *lines]) if isinstance(d, dict)]
    found = ((_taken(target, event, d, background=True), d) for d in docs)
    return next((f for f in found if f[0]), ([], next(iter(docs), None)))


def answered(target: str, hook: Hook, stdout: str) -> bool:
    """Whether this client takes the output as an answer, whatever exit code came with it."""
    if not _rules(target).get("json_decides") or _in_background(target, hook):
        return False
    return bool(_taken(target, hook.event, printed(target, stdout.strip())))


def _one(text: str, which: str | None, target: str, handler: dict[str, Any]) -> Added:
    """The tokens of this text that are passed on, and what became of the rest."""
    limit = _rules(target)["limit"] if which else None
    if limit and limit["unit"] == "characters" and len(text) > limit["most"]:
        said = f"{len(text):,} characters, more than the {limit['most']:,} {target} passes on"
        kept = limit["kept"]
        return Added(estimate(text[:kept], target), f"{said}: it keeps the first {kept:,}")
    tokens = estimate(text[:_MOST_READ], target)
    if limit and limit["unit"] == "tokens":
        most = limit["most"]
        own = handler.get(limit["setting"]) if which == "own" else None
        if isinstance(own, int) and not isinstance(own, bool) and own >= 0:
            most = own  # 0 asks for no limit
        if most and tokens > most:
            said = f"about {tokens:,} tokens, more than the {most:,} {target} passes on"
            return Added(most, f"{said}: it keeps a shorter preview")
    if len(text) > _MOST_READ:
        return Added(tokens, f"{len(text):,} characters, more than any context holds")
    return Added(tokens)


def _passed_on(texts: list[_Text], target: str, hook: Hook) -> Added:
    parts = [_one(text, which, target, hook.handler) for text, which in texts]
    return Added(sum(p.tokens or 0 for p in parts), next((p.cut for p in parts if p.cut), None))


def added(target: str, hook: Hook, exit_code: int, stdout: str, stderr: str = "") -> Added:
    """What a run of `hook` that ended like this put in the context, by the client's own rules."""
    rules = _rules(target)
    if not rules:
        return Added(None)
    text = stdout.strip()
    if _in_background(target, hook):
        if exit_code == REFUSES and hook.handler.get("asyncRewake") is True:
            return _passed_on([(stderr.strip() or text, None)], target, hook)
        taken, doc = _from_background(target, hook.event, text)
    else:
        doc = printed(target, text) if text else None
        taken = _taken(target, hook.event, doc)
        if exit_code == REFUSES and not taken:
            told = stderr.strip() if hook.event in rules["exit_2"]["stderr"] else ""
            known = rules["exit_2"]["known"]
            return _passed_on([(told, None)], target, hook) if known else Added(None)
        if exit_code not in (0, REFUSES) and not (rules["json_decides"] and taken):
            return Added(None)
        if text and not isinstance(doc, dict) and hook.event in rules["plain"] and _is_plain(text):
            taken = [(text, "default")]
    if not taken and _meant(doc):
        return Added(0, lost=True) if rules["told_when_lost"] else Added(None)
    return _passed_on(taken, target, hook)


def right_form(target: str, event: str) -> str:
    """How a hook on this event gives text to the model, for one that does it another way."""
    rules = _rules(target)
    free = [f for f in rules["fields"] if "only_if" not in f]
    for field in free:
        if event in field["events"]:
            doc: Any = "..."
            for key in reversed(field["path"]):
                doc = {key: doc}
            own = rules["names_event"]
            if own and own[0] in doc:
                doc[own[0]] = {own[1]: event, **doc[own[0]]}
            shown = f"print it as `{json.dumps(doc)}`"
            goes_on = event in rules["continues"]
            return shown + "; on this event that makes the agent go on working" * goes_on
    other = free[0]["events"][0]
    return f"{target} takes no such text on {event}; use an event that does, such as {other}"


def unmeasured(target: str, hooks: Iterable[Hook], *, ran: bool = False) -> list[str]:
    """What the count must say it leaves out: the text of these hooks, which nobody has heard."""
    n = sum(can_add(target, h.event) for h in hooks)
    if not n:
        return []
    which = "1 hook" if n == 1 else f"{n} hooks"
    if ran:
        return [f"what {which} may add: running {'it' if n == 1 else 'them'} here could not tell"]
    return [f"what {which} may add while the agent works: only `check --run` measures it"]
