"""What Claude Code itself says of made-up plugins, held against what this tool says."""

from __future__ import annotations

from pathlib import Path

from context_report.produce.conformance import conformance_row
from context_report.rows import FAILED, WARNED


def _write(root: Path, name: str, data: bytes) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _plugin(root: Path, files: dict[str, bytes]) -> Path:
    _write(root, ".claude-plugin/plugin.json", b'{"name": "p"}')
    for name, data in files.items():
        _write(root, name, data)
    return root


def _agents(tmp_path: Path) -> Path:
    return _plugin(
        tmp_path,
        {
            "agents/noname.md": b"---\ndescription: Reviews code when asked\n---\nBody\n",
            "agents/nodesc.md": b"---\nname: nodesc\n---\nReviews the code.\n",
        },
    )


def test_a_plugins_agent_without_a_name_or_description_is_taken(tmp_path: Path) -> None:
    """The client lists both under the file's name; it only warns of the missing description."""
    row = conformance_row(_agents(tmp_path), "plugin", "claude_code")
    assert row.result == WARNED
    [found] = row.values["findings"]
    assert (found["severity"], found["path"]) == ("warning", "agents/nodesc.md")


def test_an_agent_checked_by_itself_still_needs_both(tmp_path: Path) -> None:
    """A project's or a user's agent without them is not loaded."""
    path = _write(tmp_path, "a.md", b"---\ndescription: Reviews code\n---\nBody\n")
    row = conformance_row(path, "subagent", "claude_code")
    assert row.result == FAILED
    assert "has no `name`" in row.reasoning
