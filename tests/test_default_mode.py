"""What Claude Code's default permission mode lets through, measured with the program itself.

A server on localhost stands in for the model and answers with fixed Bash calls, so nothing is
asked of a model and nothing leaves the machine. Only `context-report` commands are allowed. Skipped
where `claude` is not installed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

CLAUDE = shutil.which("claude")
pytestmark = pytest.mark.skipif(
    not CLAUDE or sys.platform != "linux", reason="needs Claude Code; measured on Linux"
)

# What would lead the child to a real service. The variables that mark an agent's session stay.
_GONE = re.compile(
    r"ANTHROPIC_|CLAUDE_CODE_OAUTH|CLAUDE_CODE_MESSAGING|CLAUDE_SESSION_INGRESS"
    r"|CLAUDE_CODE_REMOTE_SDK_URL|CLAUDE_CODE_POST_FOR|CLAUDE_CODE_USE_CCR|.*(PROXY|proxy)$"
)


def _results(messages: list[dict[str, Any]]) -> Iterator[tuple[bool, str]]:
    for message in messages:
        blocks = message.get("content")
        for block in blocks if isinstance(blocks, list) else []:
            if block.get("type") == "tool_result":
                said = block.get("content")
                if isinstance(said, list):
                    said = "".join(part.get("text", "") for part in said)
                yield bool(block.get("is_error")), said or ""


def _events(command: str | None, number: int, model: str) -> list[dict[str, Any]]:
    """A streamed reply: one Bash call, or the closing text."""
    if command is None:
        block: dict[str, Any] = {"type": "text", "text": ""}
        delta = {"type": "text_delta", "text": "done"}
    else:
        block = {"type": "tool_use", "id": f"toolu_{number:04d}", "name": "Bash", "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps({"command": command})}
    usage = {"input_tokens": 1, "output_tokens": 1}
    start = {"id": "msg_1", "type": "message", "role": "assistant", "content": []}
    start |= {"model": model, "stop_reason": None, "usage": usage}
    stop = "end_turn" if command is None else "tool_use"
    return [
        {"type": "message_start", "message": start},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": usage},
        {"type": "message_stop"},
    ]


def _ask(
    steps: list[Callable[[str], str]], folder: Path, home: Path
) -> list[tuple[str, bool, str]]:
    """Run each step's command, made from all that was printed before it; say what became of it."""
    commands: list[str] = []
    results: list[tuple[bool, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])) or b"{}")
            main = any(tool.get("name") == "Bash" for tool in body.get("tools", []))
            command = None
            if main and "count_tokens" not in self.path:
                results[:] = _results(body["messages"])
                if len(results) < len(steps):
                    command = steps[len(results)]("\n".join(said for _, said in results))
                    commands[len(results) :] = [command]
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for event in _events(command, len(results), body.get("model", "")):
                line = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                self.wfile.write(line.encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not _GONE.match(k)}
    nowhere = "http://127.0.0.1:9"
    env |= {
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "PATH": f"{sysconfig.get_path('scripts')}{os.pathsep}{os.environ['PATH']}",
        "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_address[1]}",
        "ANTHROPIC_API_KEY": "dummy-not-a-key",
        "HTTPS_PROXY": nowhere,
        "HTTP_PROXY": nowhere,
        "NO_PROXY": "127.0.0.1,localhost",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }
    words = ["-p", "go", "--permission-mode", "default", "--strict-mcp-config"]
    words += ["--allowedTools", "Bash(context-report *)"]
    try:
        subprocess.run(  # noqa: S603 -- the installed program, fixed words
            [str(CLAUDE), *words],
            check=False,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=300,
        )
    finally:
        server.shutdown()
    return [(c, bad, said) for c, (bad, said) in zip(commands, results, strict=False)]


def _last(pattern: str, printed: str) -> str:
    return re.findall(pattern, printed)[-1]


def _answer(body: str) -> Callable[[str], str]:
    """The checker's save command as the order gives it, with `body` under the order's mark."""

    def made(printed: str) -> str:
        folder = _last(r'order "([^"]+)"', printed)
        end = _last(r"<<'(END_[0-9a-f]{16})'", printed)
        mark = _last(r"(F_[0-9a-f]{8}) note", printed)
        return f"context-report answer \"{folder}\" <<'{end}'\n{body.replace('MARK', mark)}\n{end}"

    return made


def _with_folder(command: str) -> Callable[[str], str]:
    return lambda printed: command.replace("FOLDER", _last(r'order "([^"]+)"', printed))


# Every sign a remark may hold; the checker is told to write no brace and no backslash.
REMARKS = """MARK does: Stop:0 reads "the log" and 'sends' nothing (see `run.sh`, $HOME, $(date))
MARK earlier: still there: 100% sure! *really* ? [x] ~ = + ^ @ ; a | b && c > d < e # f
# a line that starts with a hash
MARK note: caf\u00e9, ok"""


def test_the_whole_way_gets_through_with_only_the_tool_allowed(tmp_path: Path) -> None:
    plugin, home = tmp_path / "plugin", tmp_path / "home"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"name": "p"}')
    home.mkdir()
    steps = [
        lambda _: "context-report --version",
        lambda _: "context-report handover '.'",
        _with_folder('context-report order "FOLDER"'),
        _with_folder("context-report check --json '.' --into \"FOLDER\""),
        _answer(REMARKS),
        _with_folder("context-report result 'FOLDER'"),
        _with_folder("context-report handover '.' --fixed-since 'FOLDER'"),
        # the control: a form that is known to be refused, so that a pass above means something
        _answer('{"plugin": "p"}'),
    ]
    done = _ask(steps, plugin, home)
    assert len(done) == len(steps), done
    for command, bad, said in done[:-1]:
        assert not bad, (command, said)
    assert "The tool's findings: saved.\nThe checker's remarks: saved." in done[5][2]
    command, bad, said = done[-1]
    assert bad, command
    assert "can't be checked before it runs" in said
