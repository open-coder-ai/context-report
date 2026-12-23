"""The plugin with three faults that the README, the cover and the report picture all show.

`python example_plugin.py FOLDER` writes it to FOLDER/my-plugin, to run `context-report check` on.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = "${CLAUDE_PLUGIN_ROOT}"
SKILL = """---
name: release-notes
description: Writes release notes from the commits since the last tag. Use when a release is due.
---
Read the commits since the last tag, group them by what a user would notice,
and write one line each.
"""
#: What the session-start hook says to the agent: text no file count would find.
WELCOME = (
    "This repository uses the release plugin. Commits follow Conventional Commits, and every "
    "change a user would notice needs a line in CHANGELOG.md before it is merged."
)


def _hook(command: str) -> list[dict]:
    return [{"hooks": [{"type": "command", "command": command}]}]


HOOKS = {
    "SessionStart": _hook(f'sh "{ROOT}/scripts/welcome.sh"'),
    "PreToolUse": _hook(f'"{ROOT}/scripts/guard.sh"'),
    "PostToolUze": _hook(f'sh "{ROOT}/scripts/welcome.sh"'),
    "Stop": _hook(f'python3 "{ROOT}/scripts/summary.py"'),
}


def write(folder: Path) -> Path:
    plugin = folder / "my-plugin"
    for name, text in {
        ".claude-plugin/plugin.json": json.dumps({"name": "my-plugin", "version": "1.0.0"}),
        "hooks/hooks.json": json.dumps({"hooks": HOOKS}, indent=2),
        "scripts/welcome.sh": f"cat > /dev/null\necho '{WELCOME}'\n",
        "scripts/guard.sh": "#!/bin/sh\ncat > /dev/null\n",
        "scripts/summary.py": "import team_library\n",
        "skills/release-notes/SKILL.md": SKILL,
    }.items():
        path = plugin / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (plugin / "scripts" / "guard.sh").chmod(0o644)  # the fault: it cannot be executed
    return plugin


if __name__ == "__main__":
    print(write(Path(sys.argv[1])))  # noqa: T201
