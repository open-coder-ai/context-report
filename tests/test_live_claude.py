"""`check` against what the real Claude Code did, as tools/live_claude.py saw and recorded it."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from context_report.check import check

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("live_claude", ROOT / "tools" / "live_claude.py")
assert _SPEC
assert _SPEC.loader
live = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(live)
SEEN = json.loads(live.RECORD.read_text(encoding="utf-8"))


def test_every_case_was_seen() -> None:
    assert {*SEEN["called"], *SEEN["never_called"]} == set(live.CASES)
    assert SEEN["called"]
    assert SEEN["never_called"]


@pytest.mark.parametrize("name", live.CASES)
def test_check_says_never_exactly_where_claude_code_never_called(tmp_path: Path, name: str) -> None:
    result = check(live.write_plugin(tmp_path, [name]), target="claude_code")
    said = [f.message for f in result.findings]
    assert any("never run" in m for m in said) == (name in SEEN["never_called"]), said
