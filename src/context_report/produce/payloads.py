"""Realistic per-target hook payloads, and how to read a deny out of a hook's stdout."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any

GENERIC = "generic"
REFUSES = 2  #: the exit code by which a hook refuses an action, in all four agents


@lru_cache(maxsize=1)
def _table() -> dict[str, Any]:
    blob = files("context_report.data").joinpath("payloads-v0.1.json").read_text("utf-8")
    return json.loads(blob)["targets"]


def known_targets() -> tuple[str, ...]:
    return tuple(sorted(_table()))


def _shapes(target: str) -> list[dict[str, Any]]:
    """The client's pre-tool events, each with the payload it sends a hook on that event."""
    main = _table().get(target)
    if main is None:
        return []
    shared = {k: v for k, v in main.items() if k != "also"}
    return [shared, *({**shared, **other} for other in main.get("also", ()))]


def shape(target: str, event: str | None = None) -> dict[str, Any] | None:
    """The recorded payload shape for `target`, or None when we have no verified facts for it.

    With `event`, the shape of that pre-tool event, or None when it is not one of them.
    """
    shapes = _shapes(target)
    if event is None:
        return shapes[0] if shapes else None
    return next((s for s in shapes if s["event_name"] == event), None)


def pre_tool_events(target: str) -> tuple[str, ...]:
    return tuple(s["event_name"] for s in _shapes(target))


def _set_path(obj: dict[str, Any], path: list[str], value: Any) -> None:
    cur = obj
    for key in path[:-1]:
        cur = cur.setdefault(key, {})
    cur[path[-1]] = value


def pre_tool_payload(
    target: str, command: str, *, cwd: str = "/", event: str | None = None
) -> tuple[dict[str, Any], dict]:
    """A payload the target's adapter will treat as a real shell pre-tool event.

    Returns (payload, provenance). Provenance names the shape and its evidence basis so a row
    can record what it was probed with; an unknown target gets the generic two-key payload and
    provenance saying so -- a consumer must know the measurement may have hit an early exit.
    """
    s = shape(target, event)
    if s is None:
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        return payload, {"shape": GENERIC, "basis": "none", "target": target}
    payload: dict[str, Any] = {s["event_key"]: s["event_name"]} if s["event_key"] else {}
    if s["tool_key"]:
        payload[s["tool_key"]] = s["tool_value"]
    _set_path(payload, list(s["command_path"]), command)
    payload[s["cwd_key"]] = cwd
    payload[s["session_key"]] = "context-report"
    payload.update(s.get("fixed", {}))
    return payload, {"shape": f"{target}/{s['event_name']}/v0.1", "basis": s["basis"]}


def portable(payload: Any) -> Any:
    """The payload without the folder it named, for hashing: that folder is this machine's path to
    the subject, and a hash holding it could not be recomputed anywhere else."""
    if not isinstance(payload, dict):
        return payload
    return {k: "<subject>" if k == "cwd" else v for k, v in payload.items()}


def event_payload(target: str, event: str, *, cwd: str) -> dict[str, Any]:
    """A minimal payload for any event other than the pre-tool one: enough to start the hook."""
    written = event[:1].islower()  # Copilot names the fields the way the event is written
    same = (s for s in _shapes(target) if s["event_name"][:1].islower() == written)
    s = next(same, shape(target) or {})
    key = s.get("event_key", "hook_event_name")
    return {
        **({key: event} if key else {}),
        s.get("cwd_key", "cwd"): cwd,
        s.get("session_key", "session_id"): "context-report",
        **s.get("fixed", {}),
    }


def _get_path(obj: Any, path: list[str]) -> Any:
    for key in path:
        if not isinstance(obj, dict) or key not in obj:
            return None
        obj = obj[key]
    return obj


def _printed(target: str, text: str) -> Any:
    """The answer a hook printed: JSON with nothing around it, or it is plain text to the client.

    Copilot also takes progress messages before it, each a JSON object on its own line.
    """
    lines = text.splitlines() if target == "copilot" else []
    if len(lines) > 1 and all(_is_json(ln) for ln in lines if ln.strip()):
        text = lines[-1]
    return json.loads(text) if _is_json(text) else None


def stdout_decision(target: str, stdout: str) -> str | None:
    """The decision word a hook wrote to stdout, if any -- e.g. 'deny', 'block', 'ask', 'allow'."""
    text = stdout.strip()
    if not text:
        return None
    doc = _printed(target, text)
    s = shape(target)
    paths = (
        s["deny_paths"]
        if s
        else [["hookSpecificOutput", "permissionDecision"], ["decision"], ["permission"]]
    )
    for path in paths:
        val = _get_path(doc, path)
        if isinstance(val, str):
            return val.lower()
    return None


def is_deny(target: str, decision: str | None) -> bool:
    """Whether a stdout decision word means the action would NOT proceed as requested."""
    if decision is None:
        return False
    s = shape(target)
    words = s["deny_words"] if s else ["deny", "block", "ask"]
    return decision in words


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        return False
    return True


def lets_through(target: str, code: int, stdout: str, *, blocks_on_failure: bool = False) -> bool:
    """Whether the client goes on with the call after a hook ended like this.

    A hook that crashed gave no answer, and most clients take that as a yes.
    """
    if code == REFUSES or is_deny(target, stdout_decision(target, stdout)):
        return False
    on_failure = (shape(target) or {}).get("on_failure", {})
    if code != 0:
        return on_failure.get("error_exit") != "deny" and not blocks_on_failure
    if not stdout.strip() or _printed(target, stdout.strip()) is not None:
        return True
    if on_failure.get("unreadable_output") == "deny":
        return False
    return not (blocks_on_failure and stdout.lstrip().startswith("{"))  # meant as an answer


def blocks_on_failure(target: str, handler: dict[str, Any]) -> bool:
    """Whether this hook is set to refuse the call when it fails."""
    setting = (shape(target) or {}).get("on_failure", {}).get("block_setting")
    return bool(setting) and handler.get(setting[0]) == setting[1]
