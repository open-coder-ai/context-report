"""What Claude Code itself says of made-up plugins, held against what this tool says."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from context_report.produce.conformance import conformance_row, findings
from context_report.produce.parts import read_fields
from context_report.rows import FAILED, WARNED

FIXTURES = Path(__file__).parent / "fixtures"
FRONTMATTER = json.loads((FIXTURES / "claude-frontmatter.json").read_text("utf-8"))["skills"]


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


@pytest.mark.parametrize("row", FRONTMATTER, ids=[r["shape"] for r in FRONTMATTER])
def test_a_skill_is_a_problem_exactly_when_the_client_refuses_its_block(
    tmp_path: Path, row: dict[str, str]
) -> None:
    data = row["text"].encode() if "text" in row else base64.b64decode(row["base64"])
    _plugin(tmp_path, {f"skills/{row['shape']}/SKILL.md": data})
    found = findings(tmp_path, "plugin", "claude_code")
    assert any(f.severity == "problem" for f in found) == (row["client"] == "error"), found
    if "failed to parse" in row.get("clientSaid", ""):
        assert read_fields(data.decode(), "claude_code")[0] == {}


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
