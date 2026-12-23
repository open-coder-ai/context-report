"""parts.py: which files reach the model's context for each target, and which only on use."""

from __future__ import annotations

from pathlib import Path

import pytest

from context_report.produce.parts import (
    AGENT,
    COMMAND,
    REFERENCE,
    RULE,
    SKILL,
    TEXT,
    Listing,
    Part,
    beside,
    parts_of,
    plugin_name,
    split_text,
    uncounted,
)


def _write(path: Path, text: str = "text") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    root = tmp_path / "plugin"
    for name in (
        "skills/a/SKILL.md",
        "skills/a/notes.md",
        "commands/go.md",
        "agents/helper.md",
        "rules/style.mdc",
        "com.github.copilot/rules/style.md",
        "hooks/hooks.json",
    ):
        _write(root / name)
    return root


def _names(root: Path, target: str, manifest: object = None) -> list[tuple[str, str]]:
    found = parts_of(root, "plugin", target, manifest)
    return [(p.kind, p.path.relative_to(root).as_posix()) for p in found]


def test_each_target_counts_only_the_folders_it_loads(plugin: Path) -> None:
    assert _names(plugin, "claude_code") == [
        (SKILL, "skills/a/SKILL.md"),
        (COMMAND, "commands/go.md"),
        (AGENT, "agents/helper.md"),
    ], "Claude Code does not load a plugin's rules/, and no agent reads its hooks file as context"
    assert _names(plugin, "codex_cli") == [(SKILL, "skills/a/SKILL.md")]
    assert (RULE, "rules/style.mdc") in _names(plugin, "cursor")
    assert (RULE, "com.github.copilot/rules/style.md") in _names(plugin, "copilot")


def test_folders_a_target_does_not_load_are_named_not_dropped_in_silence(plugin: Path) -> None:
    assert uncounted(plugin, "plugin", "claude_code") == [
        "rules/, which claude_code is not documented to load"
    ]
    assert len(uncounted(plugin, "plugin", "codex_cli")) == 3
    _write(plugin / ".mcp.json", "{}")
    assert any("MCP" in n for n in uncounted(plugin, "plugin", "claude_code"))


def test_a_declared_path_adds_to_or_replaces_the_default_folder(plugin: Path) -> None:
    _write(plugin / "more" / "b" / "SKILL.md")
    _write(plugin / "cmds" / "other.md")
    names = _names(plugin, "claude_code", {"skills": "./more", "commands": ["./cmds"]})
    assert (SKILL, "skills/a/SKILL.md") in names, "Claude Code reads declared skills as well"
    assert (SKILL, "more/b/SKILL.md") in names
    assert [n for k, n in names if k == COMMAND] == ["cmds/other.md"], "but commands instead"


def test_a_declared_path_outside_the_plugin_is_not_read(plugin: Path) -> None:
    _write(plugin.parent / "outside" / "x" / "SKILL.md")
    names = _names(plugin, "claude_code", {"skills": "../outside"})
    assert names == _names(plugin, "claude_code")


def test_the_other_kinds(tmp_path: Path) -> None:
    skill = _write(tmp_path / "s" / "SKILL.md").parent
    other = _write(skill / "more.md")
    main = parts_of(skill, "skill", "claude_code")
    assert main == [Part(SKILL, skill / "SKILL.md")]
    assert beside(skill, main).parts == [Part(REFERENCE, other)]
    assert parts_of(other, "instruction-file", "codex_cli") == [Part(TEXT, other)]
    assert parts_of(other, "subagent", "claude_code") == [Part(AGENT, other)]
    assert parts_of(skill, "hook", "claude_code") == []
    with pytest.raises(ValueError, match="gizmo"):
        parts_of(tmp_path, "gizmo", "claude_code")


@pytest.mark.parametrize(
    ("kind", "text", "target", "expected"),
    [
        (TEXT, "all of it", "codex_cli", ("all of it", "")),
        (REFERENCE, "later", "codex_cli", ("", "later")),
        (SKILL, "---\nname: n\ndescription: d\n---\nbody", "codex_cli", ("- n: d", "body")),
        (SKILL, "---\nname: n\ndescription: d\n---\nbody", "cursor", ("n\nd", "body")),
        (SKILL, "no fields\nmore", "claude_code", ("- : no fields", "no fields\nmore")),
        (RULE, "---\nalwaysApply: true\n---\nrule", "cursor", ("rule", "")),
        (RULE, "---\ndescription: d\nalwaysApply: false\n---\nrule", "cursor", ("d", "rule")),
        (RULE, "plain rule", "copilot", ("plain rule", "")),
    ],
)
def test_split_text(kind: str, text: str, target: str, expected: tuple[str, str]) -> None:
    assert split_text(kind, text, target) == expected


@pytest.mark.parametrize("value", ["true", "yes", "on", "1"])
def test_a_skill_hidden_from_the_model_costs_nothing_until_used(value: str) -> None:
    text = f"---\ndescription: d\ndisable-model-invocation: {value}\n---\nbody"
    assert split_text(SKILL, text, "claude_code") == ("", "body")
    assert split_text(SKILL, text, "codex_cli") == ("- : d", "body"), "Claude Code's own field"


def test_a_folder_named_many_times_is_read_once(plugin: Path) -> None:
    names = ["./commands", "commands/", "commands/../commands"] * 500
    found = _names(plugin, "claude_code", {"commands": names})
    assert len([n for k, n in found if k == COMMAND]) == 1


#: Word for word what Claude Code 2.1.357 gave the model for two parts of a plugin of ours.
SPEC = (
    "Stage 1 of the engineering loop. Turn an idea or issue into a short, testable spec.md, checked"
    " by an independent spec critic agent. Use on its own to write or repair a spec."
)
CRITIC = (
    "Checks a draft spec.md for testability, hidden design, gaps and ambiguity, reading it cold."
    " Used by the engineering-loop spec stage."
)


@pytest.mark.parametrize(
    ("kind", "path", "meta", "line"),
    [
        (SKILL, "skills/spec/SKILL.md", f"description: {SPEC}", f"spec: {SPEC}"),
        (
            AGENT,
            "agents/a.md",
            f"name: spec-critic-agent\ndescription: {CRITIC}\ntools: Read, Grep, Glob",
            f"spec-critic-agent: {CRITIC} (Tools: Read, Grep, Glob)",
        ),
        (AGENT, "agents/a.md", "description: d\ntools: [Read, Bash]", "a: d (Tools: Read, Bash)"),
        (AGENT, "agents/a.md", "description: d", "a: d (Tools: All tools)"),
        (COMMAND, "commands/c.md", "description: d\nwhen_to_use: w {x}", "c: d - w {x}"),
    ],
)
def test_a_part_is_listed_as_claude_code_writes_it(
    kind: str, path: str, meta: str, line: str
) -> None:
    text = f"---\n{meta}\n---\nbody"
    listed, _ = split_text(kind, text, "claude_code", path, Listing("engineering-loop"))
    assert listed == f"- engineering-loop:{line}"
    alone, _ = split_text(kind, text, "claude_code", path)
    assert alone == f"- {line}", "outside of a plugin there is no name before it"


def test_only_a_name_the_manifest_gives_stands_before_a_part() -> None:
    assert plugin_name({"name": "p"}) == "p"
    assert plugin_name({"name": "x" * 100_000}) == "x" * 200, "it stands before every part"
    for none in (None, {}, {"name": ""}, {"name": ["p"]}, ["name"]):
        assert plugin_name(none) is None
