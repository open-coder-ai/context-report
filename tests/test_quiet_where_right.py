"""Layouts that are right as written and are not reported, each beside a twin that still is."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from context_report import safety_scan
from context_report.produce.conformance import findings

_GEMINI = 'node "${extensionPath}${/}hook.mjs"'
_NAMED = "---\nname: a\ndescription: d\n---\n"


def _plugin(root: Path, files: dict[str, Any], manifest: dict[str, Any] | None = None) -> Path:
    files = {".claude-plugin/plugin.json": {"name": "p", **(manifest or {})}, **files}
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))
    return root


def _said(root: Path) -> list[str]:
    return [f"{f.path}: {f.message}" for f in findings(root, "plugin", "claude_code")]


def _hooks(event: str, command: str = "true", matcher: str | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"hooks": [{"type": "command", "command": command}]}
    if matcher is not None:
        entry["matcher"] = matcher
    return {"hooks": {event: [entry]}}


@pytest.mark.parametrize("matcher", [".*", "^.*", ".*$", "^.*$"])
def test_a_matcher_for_everything_changes_nothing_where_matchers_are_ignored(
    tmp_path: Path, matcher: str
) -> None:
    root = _plugin(tmp_path, {"hooks/hooks.json": _hooks("Stop", matcher=matcher)})
    assert _said(root) == []


@pytest.mark.parametrize("matcher", ["Bash", ".+x", "a.*"])
def test_an_ignored_matcher_that_means_to_narrow_is_still_said(
    tmp_path: Path, matcher: str
) -> None:
    root = _plugin(tmp_path, {"hooks/hooks.json": _hooks("Stop", matcher=matcher)})
    assert any("ignores the matcher" in line for line in _said(root))


@pytest.mark.parametrize(
    "named", ["./.claude-plugin/commands/", ["./.claude-plugin/commands/c.md"]]
)
def test_a_folder_the_manifest_names_is_read(tmp_path: Path, named: Any) -> None:
    files = {".claude-plugin/commands/c.md": _NAMED}
    assert _said(_plugin(tmp_path, files, {"commands": named})) == []


@pytest.mark.parametrize("manifest", [{}, {"commands": "./commands/"}, {"agents": "./x/"}])
def test_a_folder_beside_the_manifest_that_it_does_not_name_is_still_said(
    tmp_path: Path, manifest: dict[str, Any]
) -> None:
    files = {".claude-plugin/commands/c.md": _NAMED, "commands/d.md": _NAMED, "x/a.md": _NAMED}
    said = _said(_plugin(tmp_path, files, manifest))
    assert any("only the manifest is read" in line for line in said)


def test_another_agents_hooks_file_is_left_to_that_agent(tmp_path: Path) -> None:
    files = {
        "gemini-extension.json": {"name": "p"},
        "hooks/hooks.json": _hooks("BeforeTool", _GEMINI),
    }
    assert _said(_plugin(tmp_path, files)) == []


@pytest.mark.parametrize(
    "files",
    [
        {"hooks/hooks.json": _hooks("BeforeTool", _GEMINI)},
        {"gemini-extension.json": {"name": "p"}, "hooks/hooks.json": _hooks("BeforeTool")},
    ],
    ids=["no Gemini manifest", "a command that is not Gemini's"],
)
def test_an_unknown_event_is_still_said(tmp_path: Path, files: dict[str, Any]) -> None:
    assert any("BeforeTool" in line for line in _said(_plugin(tmp_path, files)))


def test_the_quick_look_for_hidden_characters_passes_over_none_that_counts() -> None:
    hidden = safety_scan.rules()["hidden"]
    ranges = [hidden["tags"], *hidden["always"]]
    for code in range(128, 0x110000):
        if safety_scan._unseen(chr(code), 0) or any(a <= code <= b for a, b in ranges):
            assert safety_scan._candidates().search(chr(code)), hex(code)
    assert safety_scan.hidden_at("caf\u00e9 \u4e2d\u6587", first=False) == -1
    assert safety_scan.hidden_at("caf\u00e9 \u200b\u200b", first=False) == 5
