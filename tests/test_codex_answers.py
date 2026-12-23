"""What Codex takes of a hook's output, held against its own source (see `produce/codex.py`)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from context_report.produce.added import added
from context_report.produce.discover import Hook

TEN = " ".join(["word"] * 10)


def _run(event: str, doc: Any, exit_code: int = 0, stderr: str = "", **handler: Any) -> Any:
    hook = Hook(event, 0, "true", "hooks/hooks.json", handler=handler)
    return added(
        "codex_cli", hook, exit_code, doc if isinstance(doc, str) else json.dumps(doc), stderr
    )


def _inner(event: str, **fields: Any) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": event, **fields}}


def _context(event: str, **more: Any) -> dict[str, Any]:
    return {**_inner(event, additionalContext=TEN), **more}


@pytest.mark.parametrize(
    "printed",
    [
        # from Codex's own test, `structured_output_rejects_invalid_shapes_and_types`
        "[]",
        '{"systemMessage":123}',
        '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":123}}',
        '{"hookSpecificOutput":{"additionalContext":"missing event name"}}',
        '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","updatedInput":{}}}',
        '{"unexpectedField":true}',
        "{",
        # and more of the kind
        "[info] the team's rules follow",
        '{"additional_context": "for Cursor", "hookSpecificOutput": {"hookEventName": "Stop"}}',
        '{"continue": null}',
        '{"hookSpecificOutput": {"hookEventName": "NoSuchEvent"}}',
        '{"hookSpecificOutput": "text"}',
        '{"decision": "approve"}',
    ],
)
def test_an_answer_it_refuses_adds_nothing_and_is_told_as_lost(printed: str) -> None:
    result = _run("UserPromptSubmit", printed)
    assert (result.tokens, result.lost) == (0, True)


@pytest.mark.parametrize("event", ["SessionStart", "SubagentStart", "UserPromptSubmit"])
def test_context_as_text_and_as_json(event: str) -> None:
    assert _run(event, TEN).tokens == 10
    assert _run(event, _context(event)).tokens == 10
    assert _run(event, _context(event, systemMessage="hi", suppressOutput=True)).tokens == 10
    null = {"hookSpecificOutput": None, "stopReason": None}
    assert _run(event, null) == _run(event, ""), "null is as good as nothing"


@pytest.mark.parametrize(
    ("doc", "tokens"),
    [
        (_context("PreToolUse"), 10),
        (TEN, 0),
        (_context("PreToolUse", suppressOutput=True), 0),
        (_context("PreToolUse", **{"continue": False}), 0),
        (_context("PreToolUse", stopReason="x"), 0),
        (_inner("PreToolUse", permissionDecision="deny", permissionDecisionReason=TEN), 10),
        (_inner("PreToolUse", permissionDecision="ask", permissionDecisionReason=TEN), 0),
        (_inner("PreToolUse", permissionDecision="allow", permissionDecisionReason=TEN), 0),
        (
            _inner(
                "PreToolUse", permissionDecision="allow", updatedInput={}, additionalContext=TEN
            ),
            10,
        ),
        (_inner("PreToolUse", permissionDecisionReason=TEN), 0),
        (_inner("PreToolUse", permissionDecision="deny", additionalContext=TEN), 0),
        (_inner("PreToolUse", updatedInput={}, additionalContext=TEN), 0),
        ({"decision": "block", "reason": TEN}, 10),
        ({"decision": "block", "reason": " "}, 0),
        ({"decision": "approve", "reason": TEN}, 0),
        ({"reason": TEN}, 0),
    ],
)
def test_before_a_tool(doc: Any, tokens: int) -> None:
    assert _run("PreToolUse", doc).tokens == tokens


@pytest.mark.parametrize(
    ("doc", "tokens"),
    [
        (_context("PostToolUse"), 10),
        (_context("PostToolUse", suppressOutput=True), 0),
        (_inner("PostToolUse", additionalContext=TEN, updatedMCPToolOutput={}), 0),
        (_context("PostToolUse", decision="block", reason=TEN), 20),
        (_context("PostToolUse", decision="block"), 0),
        (_context("PostToolUse", reason=TEN), 0),
        ({"continue": False, "stopReason": TEN}, 10),
        ({"continue": False, "stopReason": "x", "reason": TEN}, 10),
        ({"continue": False}, 4),  # `PostToolUse hook stopped execution`, its own words
    ],
)
def test_after_a_tool(doc: Any, tokens: int) -> None:
    assert _run("PostToolUse", doc).tokens == tokens


@pytest.mark.parametrize(
    ("event", "doc", "tokens"),
    [
        ("Stop", {"decision": "block", "reason": TEN}, 10),
        ("SubagentStop", {"decision": "block", "reason": TEN}, 10),
        ("Stop", {"decision": "block", "reason": TEN, "continue": False}, 0),
        ("Stop", {"reason": TEN}, 0),
        ("Stop", _context("Stop"), 0),  # it takes no context here
        ("Stop", TEN, 0),
        ("UserPromptSubmit", {"decision": "block", "reason": TEN}, 0),  # for the user
        ("UserPromptSubmit", _context("UserPromptSubmit", decision="block", reason="no"), 10),
        ("UserPromptSubmit", _context("UserPromptSubmit", decision="block"), 0),
        ("SessionEnd", TEN, 0),
        ("PreCompact", {"systemMessage": TEN}, 0),
    ],
)
def test_the_other_events(event: str, doc: Any, tokens: int) -> None:
    assert _run(event, doc).tokens == tokens


def _permission(**decision: Any) -> dict[str, Any]:
    return _inner("PermissionRequest", decision=decision)


def test_a_denied_permission_tells_the_model_why() -> None:
    assert _run("PermissionRequest", _permission(behavior="deny", message=TEN)).tokens == 10
    assert _run("PermissionRequest", _permission(behavior="deny")).tokens == 5, "its own words"
    assert _run("PermissionRequest", _permission(behavior="allow", message=TEN)).tokens == 0
    for reserved in ({"updatedInput": {}}, {"updatedPermissions": []}, {"interrupt": True}):
        refused = _permission(behavior="deny", message=TEN, **reserved)
        assert _run("PermissionRequest", refused).tokens == 0
    assert _run("PermissionRequest", _permission(message=TEN)).tokens == 0


def test_exit_codes() -> None:
    for event in ("PreToolUse", "PermissionRequest", "PostToolUse", "Stop", "SubagentStop"):
        assert _run(event, _context(event), 2, TEN).tokens == 10, "it reads stderr, and only that"
    assert _run("UserPromptSubmit", "", 2, TEN).tokens == 0, "that is for the user"
    assert _run("SessionStart", TEN, 1).tokens is None


def test_in_the_background_only_context_is_left() -> None:
    background = {"async": True}
    assert _run("SessionStart", TEN, **background).tokens == 10
    assert (
        _run("PostToolUse", _context("PostToolUse", suppressOutput=True), **background).tokens == 10
    )
    assert _run("Stop", {"decision": "block", "reason": TEN}, **background).tokens == 0
    assert _run("PostToolUse", _context("PostToolUse"), 1, **background).tokens is None
    assert _run("PostToolUse", "", 2, TEN, **background).tokens is None
    assert _run("PostToolUse", {"systemMessage": TEN}, **background).tokens == 0, "for the user"


def test_its_limit_is_in_bytes_and_a_hook_may_change_it_for_context_only() -> None:
    """It counts four bytes as a token: 10,000 bytes pass whole."""
    assert _run("SessionStart", "a" * 10_000).cut is None
    cut = _run("SessionStart", "a " * 5_001)
    assert "10,001 bytes, more than the 10,000 (2,500 tokens)" in cut.cut
    assert cut.tokens == 5_000, "one token a letter here; what is kept is told by bytes"
    assert _run("SessionStart", "é" * 5_001).cut, "a letter may be two bytes"
    chinese = _run("SessionStart", "\u4e2d" * 9_000)  # H7: three bytes and one token each
    assert chinese.tokens == 3_333, "that is what fits into its 10,000 bytes"
    long = "word " * 5_000
    assert _run("SessionStart", long, additionalContextLimit=0).tokens == 5_000
    assert _run("SessionStart", long, additionalContextLimit=100).tokens == 80
    end = {"decision": "block", "reason": long}
    assert _run("Stop", end, additionalContextLimit=0).tokens == 2_000
    assert _run("PreToolUse", end).cut is None, "the reason for a refusal is passed on whole"
