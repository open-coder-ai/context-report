"""Where each agent looks for the parts of a plugin, as recorded from its vendor's documentation."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any

OPEN_FORMAT = "https://agent-plugins.org/schemas/"  #: how an Agent Plugins manifest names itself


@lru_cache(maxsize=1)
def table() -> dict[str, Any]:
    blob = files("context_report.data").joinpath("bundle-layout-v0.1.json").read_text("utf-8")
    return json.loads(blob)["targets"]


def targets() -> tuple[str, ...]:
    return tuple(sorted(table()))


def layout(target: str) -> dict[str, Any] | None:
    """The bundle-layout facts for `target` (hooks file, plugin-root var), or None if unknown."""
    return table().get(target)


def is_open_format(manifest: Any) -> bool:
    return isinstance(manifest, dict) and str(manifest.get("$schema")).startswith(OPEN_FORMAT)
