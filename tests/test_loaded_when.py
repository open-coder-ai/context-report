"""A file checked by itself is not called always loaded when its front matter says otherwise."""

from __future__ import annotations

from pathlib import Path

from context_report.check import check

WORDS = "word " * 300


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_a_cursor_rule_that_is_not_always_applied_costs_its_description(tmp_path: Path) -> None:
    head = "---\ndescription: API rules\nalwaysApply: false\n---\n"
    rule = _write(tmp_path / ".cursor" / "rules" / "api.mdc", head + WORDS)
    got = check(rule, target="cursor")
    assert got.tokens["alwaysOn"] < 20 < got.tokens["onInvoke"]
    _write(rule, head.replace("false", "true") + WORDS)
    assert check(rule, target="cursor").tokens["alwaysOn"] >= 300


def test_an_agent_file_is_taken_as_an_agent(tmp_path: Path) -> None:
    text = "---\nname: rev\ndescription: Reviews code\n---\n" + WORDS
    got = check(_write(tmp_path / "agents" / "rev.md", text))
    assert got.kind == "subagent"
    assert got.tokens["alwaysOn"] < 30
    assert got.tokens["separate"] > 300
    assert got.ok


def test_other_markdown_stays_an_instruction_file(tmp_path: Path) -> None:
    assert check(_write(tmp_path / "agents" / "notes.md", WORDS)).kind == "instruction-file"
    text = "---\ndescription: d\n---\n" + WORDS
    assert check(_write(tmp_path / "docs" / "a.md", text)).kind == "instruction-file"
