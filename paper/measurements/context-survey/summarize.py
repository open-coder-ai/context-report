"""Make `results.json` from what `check --json` printed, and print the table of the README from it.

    python summarize.py [OWNER/NAME AGENT COMMIT FILE]...

Without arguments it only prints the table.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

RESULTS = Path(__file__).with_name("results.json")
COLUMNS = {
    "alwaysOn": "In every session",
    "largestPart": "Its largest skill or command",
    "onInvoke": "All of them, when used",
}
CLAUDE = 150  # what Claude Code's tokens are of words and marks, in percent


def _plugin(repository: str, percent: int, checked: dict[str, Any]) -> dict[str, Any]:
    tokens = checked["tokens"] or {}
    largest = tokens.get("largest") or [{"tokens": 0}]
    return {
        "repository": repository,
        "plugin": checked["folder"].partition(f"/{repository}/")[2],
        "target": checked["target"],
        "percent": percent,
        "alwaysOn": tokens.get("alwaysOn", 0),
        "largestPart": largest[0]["tokens"],
        "onInvoke": tokens.get("onInvoke", 0),
        "separate": tokens.get("separate", 0),
        "ifOpened": tokens.get("ifOpened", 0),
        "hooks": len(checked["hooks"]),
        "mcp": any("MCP" in n for n in tokens.get("notCounted", ())),
    }


def build(args: list[str]) -> dict[str, Any]:
    """The results of these repositories, each plugin once: for the agent its publisher makes."""
    out: dict[str, Any] = {"repositories": {}, "plugins": []}
    for repository, target, commit, file in zip(*[iter(args)] * 4, strict=True):
        doc = json.loads(Path(file).read_text("utf-8"))
        percent = CLAUDE if target == "claude_code" else 100
        out["repositories"][repository] = commit
        out["plugins"] += [
            _plugin(repository, percent, c) for c in doc["checked"] if c["target"] == target
        ]
    return out


def has_text(plugin: dict[str, Any]) -> bool:
    """Whether it holds a skill, a command or an agent: text that this tool can count."""
    return any(plugin[key] for key in ("alwaysOn", "onInvoke", "separate"))


def of(values: list[int]) -> tuple[int, int, int]:
    """Half are at most this, 9 in 10 are at most this, and the largest."""
    ranked = sorted(values)
    half, most = (ranked[math.ceil(len(ranked) * share) - 1] for share in (0.5, 0.9))
    return half, most, ranked[-1]


def table(results: dict[str, Any]) -> str:
    """One line for each repository in its own agent's tokens, and all in Claude Code's."""
    head = ["Collection", "Plugins", "With text", *COLUMNS.values()]
    lines = [" | ".join(head), " | ".join([":---", *["---:"] * (len(head) - 1)])]
    for name in (*results["repositories"], None):
        plugins = [p for p in results["plugins"] if name in (None, p["repository"])]
        text = [p for p in plugins if has_text(p)]
        cells = [name or "**All**, counted as for Claude Code", len(plugins), len(text)]
        for key in COLUMNS:
            scaled = [p[key] if name else round(p[key] * CLAUDE / p["percent"]) for p in text]
            cells.append(" / ".join(f"{n:,}" for n in of(scaled)))
        lines.append(" | ".join(map(str, cells)))
    return "\n".join(f"| {line} |" for line in lines)


if __name__ == "__main__":
    if sys.argv[1:]:
        made = json.dumps(build(sys.argv[1:]), indent=1, ensure_ascii=False)
        RESULTS.write_text(made + "\n", "utf-8")
    print(table(json.loads(RESULTS.read_text("utf-8"))))  # noqa: T201
