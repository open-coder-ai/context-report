"""What a hook puts in the agent's context, and when: its output, read by the agent's own rules."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from context_report.produce import codex
from context_report.produce.codex import Text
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


def can_add(target: str, hook: Hook) -> bool:
    """Whether anything this hook says can reach the model."""
    rules = _rules(target)
    if not rules:
        return False
    background = _in_background(target, hook)
    fields = _fields(target, hook.event, background=background)
    return bool(fields) or hook.event in (*rules["plain"], *rules["exit_2"]["stderr"])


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


def _is(doc: Any, condition: list[Any]) -> bool:
    """Whether the field named first in `condition` holds just the value named second."""
    value = _at(doc, condition[0])
    return type(value) is type(condition[1]) and value == condition[1]


def _fields(target: str, event: str, *, background: bool) -> list[dict[str, Any]]:
    """The entries of `fields` that count for this event, in the background or not."""
    kind = "in_background" if background else ""
    return [
        f
        for f in _rules(target)["fields"]
        if event in f["events"] or ("*" in f["events"] and event not in f.get("except", ()))
        if f.get("only_in_background", False) <= background
        if not kind or f.get(kind) or f.get("only_in_background")
    ]


def _taken(target: str, event: str, doc: Any, *, background: bool = False) -> list[Text]:
    """The texts this client takes for its model from the JSON a hook printed."""
    own = _rules(target)["names_event"]
    if not isinstance(doc, dict) or (own and own[0] in doc and _at(doc, own) != event):
        return []
    return [
        (value, field.get("limit"))
        for field in _fields(target, event, background=background)
        if "only_if" not in field or _is(doc, field["only_if"])
        if isinstance(value := _at(doc, field["path"]), str) and value.strip()
    ]


def _undocumented(target: str, event: str, doc: Any) -> bool:
    """Whether this answer holds text of which the vendor does not say who reads it."""
    return any(
        "unknown_if" in f and _is(doc, f["unknown_if"]) and _at(doc, f["path"])
        for f in _fields(target, event, background=False)
    )


def _meant(doc: Any) -> bool:
    """Whether this JSON holds text for a model in the form of any agent."""
    if not isinstance(doc, dict):
        return False
    inner = [doc, *(v for v in doc.values() if isinstance(v, dict))]
    return any(isinstance(d.get(k), str) and d[k].strip() for d in inner for k in _MEANT)


def _in_background(target: str, hook: Hook) -> bool:
    known = _rules(target)["background"]
    return bool(known) and any(hook.handler.get(s) is True for s in known["settings"])


def _from_background(target: str, event: str, text: str) -> tuple[list[Text], Any]:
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


def _limit(target: str, which: str | None, hook: Hook) -> dict[str, Any] | None:
    """The limit that holds for a text, with what the hook's own entry says of it."""
    limit = _rules(target)["limit"] if which else None
    own = hook.handler.get(limit["setting"]) if limit and which == "own" else None
    if limit and isinstance(own, int) and not isinstance(own, bool) and own >= 0:
        return {**limit, "most": own} if own else None  # 0 asks for no limit
    return limit


def _one(text: str, which: str | None, target: str, hook: Hook) -> Added:
    """The tokens of this text that are passed on, and what became of the rest."""
    limit = _limit(target, which, hook)
    if limit and limit["unit"] == "characters" and len(text) > limit["most"]:
        said = f"{len(text):,} characters, more than the {limit['most']:,} {target} passes on"
        kept = limit["kept"]
        return Added(estimate(text[:kept], target), f"{said}: it keeps the first {kept:,}")
    if limit and limit["unit"] == "bytes":  # it counts so many bytes as one token
        size, most = len(text.encode("utf-8", "replace")), limit["most"] * limit["per_token"]
        if size > most:
            said = f"{size:,} bytes, more than the {most:,} ({limit['most']:,} tokens) {target}"
            kept = text.encode("utf-8", "replace")[:most].decode("utf-8", "ignore")
            return Added(estimate(kept, target), f"{said} passes on: it keeps a preview")
    if len(text) > _MOST_READ:
        said = f"{len(text):,} characters, more than any context holds"
        return Added(estimate(text[:_MOST_READ], target), said)
    return Added(estimate(text, target))


def _passed_on(texts: list[Text], target: str, hook: Hook) -> Added:
    parts = [_one(text, which, target, hook) for text, which in texts]
    return Added(sum(p.tokens or 0 for p in parts), next((p.cut for p in parts if p.cut), None))


def _by_codex(target: str, hook: Hook, exit_code: int, text: str, stderr: str) -> Added:
    background = _in_background(target, hook)
    if exit_code == REFUSES and not background:
        told = stderr.strip() if hook.event in codex.ON_EXIT_2 else ""
        return _passed_on([(told, codex.ON_EXIT_2.get(hook.event))] if told else [], target, hook)
    if exit_code != 0:
        return Added(None)
    found, refused = codex.texts(hook.event, text, background=background)
    meant = hook.event in _rules(target)["plain"] or _meant(_parsed(text))
    return Added(0, lost=meant) if refused else _passed_on(found, target, hook)


def added(target: str, hook: Hook, exit_code: int, stdout: str, stderr: str = "") -> Added:
    """What a run of `hook` that ended like this put in the context, by the client's own rules."""
    rules = _rules(target)
    if not rules:
        return Added(None)
    text = stdout.strip()
    read = _by_codex if rules.get("reader") == "codex" else _by_the_rules
    return read(target, hook, exit_code, text, stderr)


def _by_the_rules(target: str, hook: Hook, exit_code: int, text: str, stderr: str) -> Added:
    """The same, by what is recorded of this client in its file."""
    rules = _rules(target)
    if _in_background(target, hook):
        if exit_code == REFUSES and hook.handler.get("asyncRewake") is True:
            return _passed_on([(stderr.strip() or text, None)], target, hook)
        return _answer(target, hook, *_from_background(target, hook.event, text))
    doc = printed(target, text) if text else None
    taken = _taken(target, hook.event, doc)
    if exit_code != 0 and (not taken or (exit_code != REFUSES and not rules["json_decides"])):
        return _on_failure(target, hook, exit_code, stderr)
    if text and not isinstance(doc, dict) and hook.event in rules["plain"]:
        return _passed_on([(text, "default")], target, hook) if _is_plain(text) else _lost(target)
    return _answer(target, hook, taken, doc)


def _lost(target: str) -> Added:
    """Text for the model in a form this client does not read, where that is documented."""
    return Added(0, lost=True) if _rules(target)["told_when_lost"] else Added(None)


def _on_failure(target: str, hook: Hook, exit_code: int, stderr: str) -> Added:
    """What the model gets of a hook that ended with an error and gave no answer."""
    known = _rules(target)["exit_2"]
    if exit_code != REFUSES or not known["known"]:
        return Added(None)
    told = stderr.strip() if hook.event in known["stderr"] else ""
    return _passed_on([(told, None)], target, hook)


def _answer(target: str, hook: Hook, taken: list[Text], doc: Any) -> Added:
    if not taken and _undocumented(target, hook.event, doc):
        return Added(None)
    if not taken and _meant(doc):
        return _lost(target)
    result = _passed_on(taken, target, hook)
    before = sum(estimate(t, target) for t in _replaced(target, hook, doc))
    return replace(result, tokens=max(0, (result.tokens or 0) - before))


def _replaced(target: str, hook: Hook, doc: Any) -> list[str]:
    """The texts sent to the hook that its answer stands in for: only the rest is added."""
    sent = sample(target, hook)
    entries = _fields(target, hook.event, background=False)
    named = [f["instead_of"] for f in entries if "instead_of" in f and _at(doc, f["path"])]
    return [str(sent.get(n, "")) for n in named]


def right_form(target: str, event: str) -> str:
    """How a hook on this event gives text to the model, for one that does it another way."""
    rules = _rules(target)
    free = [
        f for f in rules["fields"] if not {"only_if", "instead_of", "only_in_background"} & f.keys()
    ]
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


def can_speak(target: str, hook: Hook) -> bool:
    """The same as `can_add` for a hook that is no command: some events run only some kinds."""
    runs = _rules(target).get("kinds_on", {}).get(hook.event)
    return can_add(target, hook) and (runs is None or hook.command in runs)


def unstarted(target: str, hooks: Iterable[Hook]) -> list[str]:
    """What hooks that are no command may add: `Hook.command` holds their kind."""
    able = [h for h in hooks if can_speak(target, h)]
    if not able:
        return []
    kinds = ", ".join(sorted({h.command for h in able}))
    which = "1 hook that is" if len(able) == 1 else f"{len(able)} hooks that are"
    return [f"what {which} no command ({kinds}) may add: this tool starts only commands"]


def unmeasured(target: str, hooks: Iterable[Hook], *, ran: bool = False) -> list[str]:
    """What the count must say it leaves out: the text of these hooks, which nobody has heard."""
    n = sum(can_add(target, h) for h in hooks)
    if not n:
        return []
    which = "1 hook" if n == 1 else f"{n} hooks"
    if ran:
        return [f"what {which} may add: running {'it' if n == 1 else 'them'} here could not tell"]
    return [f"what {which} may add while the agent works: only `check --run` measures it"]
