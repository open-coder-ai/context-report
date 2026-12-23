"""How Codex reads what a hook printed: it refuses a whole answer for one field it does not know.

This follows its own source, not only its documentation, which leaves some of it out:
https://github.com/openai/codex, `codex-rs/hooks/src` (`schema.rs`, `engine/output_parser.rs` and
`events/`), at commit 46819280253eb9f1eb4a2d4ea19b50cccaa055a9 of 2026-12-23.
"""

from __future__ import annotations

import json
from typing import Any

#: A text for the model, and which limit holds for it: `default`, `own` or none.
Text = tuple[str, "str | None"]

_INNER = "hookSpecificOutput"
_TEXT, _FLAG, _ANY = "text", "flag", "any"
_COMMON = {
    "continue": _FLAG,
    "stopReason": _TEXT,
    "suppressOutput": _FLAG,
    "systemMessage": _TEXT,
}
_CONTEXT = {"additionalContext": _TEXT}
_BLOCK = {"decision": ("block",), "reason": _TEXT}
#: event -> the fields of its own, and those of `hookSpecificOutput`; None where that is refused.
_SHAPES: dict[str, tuple[dict[str, Any], dict[str, Any] | None]] = {
    "SessionStart": ({}, _CONTEXT),
    "SubagentStart": ({}, _CONTEXT),
    "UserPromptSubmit": (_BLOCK, _CONTEXT),
    "PreToolUse": (
        {"decision": ("approve", "block"), "reason": _TEXT},
        {
            **_CONTEXT,
            "permissionDecision": ("allow", "deny", "ask"),
            "permissionDecisionReason": _TEXT,
            "updatedInput": _ANY,
        },
    ),
    "PermissionRequest": ({}, {"decision": _ANY}),
    "PostToolUse": (_BLOCK, {**_CONTEXT, "updatedMCPToolOutput": _ANY}),
    "Stop": (_BLOCK, None),
    "SubagentStop": (_BLOCK, None),
}
_DECISION = {
    "behavior": ("allow", "deny"),
    "updatedInput": _ANY,
    "updatedPermissions": _ANY,
    "message": _TEXT,
    "interrupt": _FLAG,
}
_NAMES = frozenset({*_SHAPES, "PreCompact", "PostCompact", "Interrupt"})
_PLAIN = ("SessionStart", "SubagentStart", "UserPromptSubmit")
#: On exit code 2 the model reads stderr here, and which limit holds for that.
ON_EXIT_2 = {
    "PreToolUse": None,
    "PermissionRequest": None,
    "PostToolUse": "default",
    "Stop": "default",
    "SubagentStop": "default",
}


def _fits(value: Any, kind: Any) -> bool:
    if kind == _FLAG:
        return isinstance(value, bool)
    if kind == _TEXT:
        return value is None or isinstance(value, str)
    return kind == _ANY or value is None or value in kind


def _all_fit(doc: dict[str, Any], fields: dict[str, Any]) -> bool:
    return all(k in fields and _fits(v, fields[k]) for k, v in doc.items())


def _accepted(event: str, doc: Any) -> bool:
    """Whether every field is one Codex knows for this event, and of the right kind."""
    if not isinstance(doc, dict):
        return False
    own, inner_fields = _SHAPES[event]
    rest = {k: v for k, v in doc.items() if k != _INNER}
    inner = doc.get(_INNER)
    if not _all_fit(rest, {**_COMMON, **own}) or (_INNER in doc and inner_fields is None):
        return False
    if inner is None:
        return True
    if not isinstance(inner, dict) or inner.get("hookEventName") not in _NAMES:
        return False
    if not _all_fit({k: v for k, v in inner.items() if k != "hookEventName"}, inner_fields or {}):
        return False
    decision = inner.get("decision")
    return (
        event != "PermissionRequest"
        or decision is None
        or (isinstance(decision, dict) and "behavior" in decision and _all_fit(decision, _DECISION))
    )


def _said(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _wrong_before_a_tool(doc: dict[str, Any], inner: dict[str, Any]) -> bool:
    """What Codex knows for these two events and refuses all the same."""
    if doc.get("continue") is False or doc.get("stopReason") is not None:
        return True
    if doc.get("suppressOutput") is True:
        return True
    choice, why = inner.get("permissionDecision"), inner.get("permissionDecisionReason")
    changed = inner.get("updatedInput") is not None
    if choice is not None or why is not None or changed:
        if choice == "deny":
            return changed or not _said(why)
        return choice == "ask" or (choice == "allow") != changed or choice is None
    if doc.get("decision") == "block":
        return not _said(doc.get("reason"))
    return doc.get("decision") is not None or doc.get("reason") is not None


def _before_a_tool(doc: dict[str, Any], inner: dict[str, Any]) -> tuple[list[Text], bool]:
    if _wrong_before_a_tool(doc, inner):
        return [], True
    denied = inner.get("permissionDecision") == "deny"
    reason = inner.get("permissionDecisionReason") if denied else None
    if doc.get("decision") == "block" and not denied:
        reason = doc.get("reason")
    return [(_said(inner.get("additionalContext")), "own"), (_said(reason), None)], False


def _after_a_tool(doc: dict[str, Any], inner: dict[str, Any]) -> tuple[list[Text], bool]:
    stopped, blocked = doc.get("continue") is False, doc.get("decision") == "block"
    reason = _said(doc.get("reason"))
    wrong = doc.get("suppressOutput") is True or inner.get("updatedMCPToolOutput") is not None
    wrong = wrong or (blocked and not reason)
    wrong = wrong or (not blocked and not stopped and doc.get("reason") is not None)
    texts: list[Text] = [] if wrong else [(_said(inner.get("additionalContext")), "own")]
    if stopped:
        given = doc.get("stopReason")
        said = "PostToolUse hook stopped execution" if given is None else given
        return [*texts, (reason or said, "default")], False
    return ([], True) if wrong else ([*texts, (reason if blocked else "", "default")], False)


def _asked_for_permission(doc: dict[str, Any], inner: dict[str, Any]) -> tuple[list[Text], bool]:
    decision = inner.get("decision") or {}
    reserved = any(decision.get(k) is not None for k in ("updatedInput", "updatedPermissions"))
    if _wrong_before_a_tool({k: doc[k] for k in _COMMON if k in doc}, {}) or reserved:
        return [], True
    if decision.get("interrupt") is True:
        return [], True
    if decision.get("behavior") != "deny":
        return [], False
    return [
        (_said(decision.get("message")) or "PermissionRequest hook denied approval", None)
    ], False


def _blocks(event: str, doc: dict[str, Any], inner: dict[str, Any]) -> tuple[list[Text], bool]:
    """The events with a decision to block: a prompt, or the end of a turn."""
    blocked, reason = doc.get("decision") == "block", _said(doc.get("reason"))
    if event == "UserPromptSubmit":
        wrong = blocked and not reason
        return ([], True) if wrong else ([(_said(inner.get("additionalContext")), "own")], False)
    if doc.get("continue") is False:
        return [], False
    return (
        ([], True) if blocked and not reason else ([(reason if blocked else "", "default")], False)
    )


def texts(event: str, printed: str, *, background: bool) -> tuple[list[Text], bool]:
    """What the model gets of a hook's output on exit code 0, and whether Codex refused it.

    In the background nothing can be decided any more, so only the context in it is left.
    """
    if event not in _SHAPES or not printed:
        return [], False
    try:
        doc = json.loads(printed)
    except (ValueError, RecursionError):
        doc = None
    if not _accepted(event, doc):
        if printed[0] in "{[":
            return [], True
        return ([(printed, "own")] if event in _PLAIN else []), False
    inner = doc.get(_INNER) or {}
    if background or event in ("SessionStart", "SubagentStart"):
        found, refused = [(_said(inner.get("additionalContext")), "own")], False
    elif event == "PreToolUse":
        found, refused = _before_a_tool(doc, inner)
    elif event == "PostToolUse":
        found, refused = _after_a_tool(doc, inner)
    elif event == "PermissionRequest":
        found, refused = _asked_for_permission(doc, inner)
    else:
        found, refused = _blocks(event, doc, inner)
    return [(text, limit) for text, limit in found if text], refused
