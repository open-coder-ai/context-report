"""See in the real Claude Code which hooks it calls, and record it for the tests.

    python tools/live_claude.py

Needs `claude` with a login, and uses it: three short sessions with a small model, about a cent. The
hooks are this file's own and only write their name into a log. The result goes to
tests/fixtures/live/claude_code.json, which tests/test_live_claude.py holds against `check`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from shlex import quote
from typing import Any

RECORD = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "live" / "claude_code.json"
MODEL = "haiku"
HOOKS, SKILL, AGENT = "hooks/hooks.json", "skills/greet/SKILL.md", "agents/greeter.md"
#: name -> (the file it is written in, its event, its matcher or None for none, what follows).
CASES: dict[str, tuple[str, str, str | None, str]] = {
    "no matcher": (HOOKS, "PreToolUse", None, ""),
    "the tool's name": (HOOKS, "PreToolUse", "Bash", ""),
    "other capitals": (HOOKS, "PreToolUse", "bash", ""),
    "a list with a comma": (HOOKS, "PreToolUse", "Edit, Bash", ""),
    "a whole pattern": (HOOKS, "PreToolUse", "^Bash$", ""),
    "a pattern found inside": (HOOKS, "PreToolUse", "a.h", ""),
    "a part of the name": (HOOKS, "PreToolUse", "as", ""),
    "a flag JavaScript lacks": (HOOKS, "PreToolUse", "(?i)bash", ""),
    "a broken pattern": (HOOKS, "PreToolUse", "(Bash", ""),
    "a crash": (HOOKS, "PreToolUse", "Bash", "; exit 1"),
    "a misspelled event": (HOOKS, "PreToolUs", None, ""),
    "how it started": (HOOKS, "SessionStart", "startup", ""),
    "no way to start": (HOOKS, "SessionStart", "start", ""),
    "a matcher on Stop": (HOOKS, "Stop", "Nope", ""),
    "a matcher on a prompt": (HOOKS, "UserPromptSubmit", "Nope", ""),
    "inside a skill": (SKILL, "PreToolUse", "Bash", ""),
    "inside an agent": (AGENT, "PreToolUse", "Bash", ""),
}


def _group(name: str, log: str) -> dict[str, Any]:
    _, _, matcher, then = CASES[name]
    handler = {"type": "command", "command": f"echo {quote(name)} >> {quote(log)}{then}"}
    return {**({} if matcher is None else {"matcher": matcher}), "hooks": [handler]}


def _part(names: list[str], file: str, log: str) -> str:
    """A skill or agent that runs one command. Its hooks are JSON, which is YAML too."""
    word = Path(file).stem if file == AGENT else Path(file).parent.name
    events = {CASES[n][1]: [_group(n, log)] for n in names}
    return (
        f"---\nname: {word}\ndescription: Runs one shell command. Use it when asked for {word}.\n"
        f"hooks: {json.dumps(events)}\n---\n"
        f"Run the shell command `echo hello-from-{word}` once, then answer with its output only.\n"
    )


def write_plugin(root: Path, names: list[str], log: str = "/dev/null") -> Path:
    """A plugin with these cases as its hooks."""
    files: dict[str, str] = {".claude-plugin/plugin.json": '{"name": "live"}'}
    for file in (SKILL, AGENT):
        here = [n for n in names if CASES[n][0] == file]
        if here:
            files[file] = _part(here, file, log)
    events: dict[str, list[Any]] = {}
    for name in (n for n in names if CASES[n][0] == HOOKS):
        events.setdefault(CASES[name][1], []).append(_group(name, log))
    files[HOOKS] = json.dumps({"hooks": events})
    for file, text in files.items():
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text(text, encoding="utf-8")
    return root


def _session(plugin: Path, folder: Path, prompt: str) -> str:
    """What Claude Code answers in one session with only this plugin."""
    line = ["claude", "-p", prompt, "--plugin-dir", str(plugin), "--model", MODEL]
    line += ["--allowedTools", "Bash,Skill,Agent", "--setting-sources", "project"]
    line += ["--strict-mcp-config", "--no-session-persistence", "--max-budget-usd", "0.20"]
    done = subprocess.run(  # noqa: S603 -- fixed words and this file's own plugin
        line,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    return done.stdout


def main() -> int:
    asks = {
        "one-two-three": "Run the shell command: echo one-two-three. "
        "Then answer with its output only.",
        "hello-from-greet": "Use the skill live:greet now and follow it.",
        "hello-from-greeter": "Use the Agent tool with subagent_type live:greeter and the prompt: "
        "greeter. Then answer with what it said.",
    }
    with tempfile.TemporaryDirectory(prefix="live-claude-") as tmp:
        log = Path(tmp) / "fired.log"
        plugin = write_plugin(Path(tmp) / "plugin", list(CASES), str(log))
        folder = Path(tmp) / "work"
        folder.mkdir()
        for expected, prompt in asks.items():
            if expected not in _session(plugin, folder, prompt):
                print(f"the session did not do what it was asked: {expected}")  # noqa: T201
                return 1
        fired = set(log.read_text(encoding="utf-8").splitlines())
    version = subprocess.run(
        ["claude", "--version"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()[0]
    record = {
        "_comment": "Which hooks the real Claude Code called. Written by tools/live_claude.py.",
        "claude_code": version,
        "date": datetime.now(timezone.utc).date().isoformat(),
        "called": [n for n in CASES if n in fired],
        "never_called": [n for n in CASES if n not in fired],
    }
    RECORD.parent.mkdir(parents=True, exist_ok=True)
    RECORD.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, indent=2))  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
