"""Where each agent looks for the parts of a plugin, as recorded from its vendor's documentation."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any

OPEN_FORMAT = "https://agent-plugins.org/schemas/"  #: how an Agent Plugins manifest names itself


@lru_cache(maxsize=1)
def _agents() -> dict[str, dict[str, Any]]:
    """Every agent's file, by target; `about.json` beside them explains their fields."""
    folder = files("context_report.data").joinpath("agents")
    found = {f.name.removesuffix(".json"): f for f in folder.iterdir() if f.name.endswith(".json")}
    return {name: json.loads(found[name].read_text("utf-8")) for name in sorted(found)}


@lru_cache(maxsize=4)
def facts(part: str) -> dict[str, Any]:
    """One part of what is recorded, for every target; `about.json` says which there are."""
    return {name: body[part] for name, body in _agents().items() if name != "about"}


def ruleset() -> str:
    """The name of the recorded rules, which ends in the day they were read."""
    return _agents()["about"]["ruleset"]


def table() -> dict[str, Any]:
    return facts("layout")


def targets() -> tuple[str, ...]:
    return tuple(sorted(table()))


def layout(target: str) -> dict[str, Any] | None:
    """The bundle-layout facts for `target` (hooks file, plugin-root var), or None if unknown."""
    return table().get(target)


def is_open_format(manifest: Any) -> bool:
    return isinstance(manifest, dict) and str(manifest.get("$schema")).startswith(OPEN_FORMAT)
