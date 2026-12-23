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
from context_report.produce.payloads import printed

SESSION, PROMPT, TOOL, SEPARATE, OTHER = "session", "prompt", "tool", "agent", "other"
#: How each moment is told.
WHEN = {
    SESSION: "at the start of every session",
    PROMPT: "with every prompt",
    TOOL: "with a tool call",
    SEPARATE: "in a separate agent",
    OTHER: "now and then",
}
#: The names under which any of the agents takes text for its model.
_MEANT = ("additionalContext", "additional_context")


@dataclass(frozen=True)
class Added:
    """What one run of a hook put in the context."""

    tokens: int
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
    return event in rules.get("plain", ()) or any(
        event in f["events"] for f in rules.get("fields", ())
    )


def moment(target: str, hook: Hook) -> str:
    """When the text of this hook comes: a session-start hook may be for a resumed one only."""
    rules = _rules(target)
    named = (m for m, events in rules.get("moments", {}).items() if hook.event in events)
    when = next(named, OTHER)
    if when != SESSION:
        return when
    if hook.inside_part or not picks_value(
        hook.matcher, hook.event, rules["startup"], facts("rules")[target]["matchers"], target
    ):
        return OTHER
    return SESSION


def sample(target: str, event: str) -> dict[str, Any]:
    """The fields the client sends for this event besides those every event has."""
    return _rules(target).get("samples", {}).get(event, {})


def _for_the_model(target: str, event: str, stdout: str) -> tuple[list[str], bool]:
    """The texts this client takes from the output, and whether one it does not take was meant."""
    rules = _rules(target)
    text = stdout.strip()
    doc = printed(target, text) if text else None
    if not isinstance(doc, dict):
        broken = text.startswith("{") and text.endswith("}")
        return ([text] if text and event in rules["plain"] and not broken else []), False
    own = rules["names_event"]
    named = own is None or own[0] not in doc or _at(doc, own) == event
    taken = [
        value
        for field in rules["fields"]
        if named and event in field["events"]
        if "only_if" not in field or _at(doc, field["only_if"][0]) == field["only_if"][1]
        if isinstance(value := _at(doc, field["path"]), str) and value.strip()
    ]
    inner = [doc, *(v for v in doc.values() if isinstance(v, dict))]
    meant = any(isinstance(d.get(k), str) and d[k].strip() for d in inner for k in _MEANT)
    return taken, meant and not taken and rules["told_when_lost"]


def _within(text: str, target: str, handler: dict[str, Any]) -> tuple[int, str | None]:
    """The tokens of this text that are passed on, and what became of the rest."""
    limit = _rules(target)["limit"]
    whole = estimate(text, target)
    if limit is None:
        return whole, None
    most, kept = limit["most"], limit["kept"]
    own = handler.get(limit["setting"]) if limit["setting"] else None
    if isinstance(own, int) and not isinstance(own, bool) and own >= 0:
        if own == 0:
            return whole, None  # this hook asked for no limit
        most = kept = own
    if limit["unit"] == "characters":
        if len(text) <= most:
            return whole, None
        said = f"{len(text):,} characters, more than the {most:,} {target} passes on"
        return estimate(text[:kept], target), f"{said}: it keeps the first {kept:,}"
    if whole <= most:
        return whole, None
    said = f"about {whole:,} tokens, more than the {most:,} {target} passes on"
    return kept, f"{said}: it keeps a shorter preview"


def added(target: str, hook: Hook, exit_code: int, stdout: str) -> Added:
    """What a run of `hook` that ended like this put in the context, by the client's own rules.

    A hook that did not end with exit code 0 is counted as adding nothing: what its client does
    with the rest of the output is another matter for each event.
    """
    if exit_code != 0 or not _rules(target):
        return Added(0)
    texts, lost = _for_the_model(target, hook.event, stdout)
    parts = [_within(t, target, hook.handler) for t in texts]
    return Added(sum(n for n, _ in parts), next((c for _, c in parts if c), None), lost)


def right_form(target: str, event: str) -> str:
    """How a hook on this event gives text to the model, for one that does it another way."""
    for field in _rules(target).get("fields", ()):
        if event in field["events"] and "only_if" not in field:
            doc: Any = "..."
            for key in reversed(field["path"]):
                doc = {key: doc}
            own = _rules(target)["names_event"]
            if own and own[0] in doc:
                doc[own[0]] = {own[1]: event, **doc[own[0]]}
            return f"print it as `{json.dumps(doc)}`"
    takers = [e for f in _rules(target)["fields"] if "only_if" not in f for e in f["events"]]
    return f"{target} takes no such text on {event}; use an event that does, such as {takers[0]}"


def unmeasured(target: str, hooks: Iterable[Hook], *, ran: bool = False) -> list[str]:
    """What the count must say it leaves out: the text of these hooks, which nobody has heard."""
    n = sum(can_add(target, h.event) for h in hooks)
    if not n:
        return []
    which = "1 hook" if n == 1 else f"{n} hooks"
    if ran:
        return [f"what {which} would add, because {'it' if n == 1 else 'they'} did not work here"]
    return [f"what {which} may add while the agent works: only `check --run` measures it"]
