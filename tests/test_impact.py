"""What an artifact costs the context: text of hooks, separate agents, files beside skills."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from context_report import impact, page
from context_report.check import check
from context_report.cli import main
from context_report.produce import parts
from context_report.produce.added import added, can_add, moment, right_form
from context_report.produce.cost import estimate
from context_report.produce.discover import Hook
from context_report.produce.layout import facts
from context_report.produce.run import produce_statement

TARGETS = tuple(facts("context"))
TEN = " ".join(["word"] * 10)
starts_hooks = pytest.mark.skipif(os.name == "nt", reason="hooks are not started on Windows")


def _hook(event: str, matcher: Any = None, **kw: Any) -> Hook:
    return Hook(event, 0, "true", "hooks/hooks.json", matcher=matcher, **kw)


def _own(event: str, text: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}})


def _plugin(root: Path, hooks: dict[str, str] | None = None, **files: str) -> Path:
    """A Claude Code plugin whose hooks are `event -> what its script prints`."""
    declared = {}
    for event, text in (hooks or {}).items():
        files[f"{event}.txt"] = text
        command = f'cat "${{CLAUDE_PLUGIN_ROOT}}/{event}.txt"'
        declared[event] = [{"hooks": [{"type": "command", "command": command}]}]
    files[".claude-plugin/plugin.json"] = json.dumps({"name": "p", "version": "1.0.0"})
    if declared:
        files["hooks/hooks.json"] = json.dumps({"hooks": declared})
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return root


def _skill(name: str, words: int = 3) -> str:
    return f"---\nname: {name}\ndescription: Does {name}\n---\n" + "word " * words


@pytest.mark.parametrize(
    ("target", "event", "stdout", "tokens"),
    [
        ("claude_code", "SessionStart", _own("SessionStart", TEN), 15),
        ("claude_code", "SessionStart", TEN, 15),
        ("claude_code", "UserPromptSubmit", TEN, 15),
        ("claude_code", "PostToolUse", _own("PostToolUse", TEN), 15),
        ("claude_code", "PostToolUse", TEN, 0),  # plain text goes to the debug log
        ("claude_code", "SessionStart", '{"broken": ', 8),  # plain text: it does not end with }
        ("claude_code", "SessionStart", '{"broken": }', 0),  # a parse failure, never shown
        ("claude_code", "Stop", json.dumps({"decision": "block", "reason": TEN}), 15),
        ("claude_code", "Stop", json.dumps({"reason": TEN}), 0),
        ("claude_code", "SessionStart", json.dumps({"systemMessage": TEN}), 0),  # for the user
        ("claude_code", "SessionEnd", TEN, 0),
        ("claude_code", "SessionStart", "", 0),
        ("codex_cli", "SessionStart", TEN, 10),
        ("codex_cli", "PreToolUse", TEN, 0),
        ("codex_cli", "PreToolUse", _own("PreToolUse", TEN), 10),
        ("copilot", "sessionStart", json.dumps({"additionalContext": TEN}), 10),
        ("copilot", "sessionStart", TEN, 0),
        ("copilot", "userPromptSubmitted", json.dumps({"additionalContext": TEN}), 0),
        ("cursor", "sessionStart", json.dumps({"additional_context": TEN}), 10),
        ("cursor", "stop", json.dumps({"followup_message": TEN}), 10),
        ("cursor", "beforeSubmitPrompt", json.dumps({"additional_context": TEN}), 0),
        ("an_agent_nobody_knows", "SessionStart", TEN, 0),
    ],
)
def test_only_what_the_agent_reads_is_counted(
    target: str, event: str, stdout: str, tokens: int
) -> None:
    assert added(target, _hook(event), 0, stdout).tokens == tokens


def test_a_hook_that_failed_adds_nothing() -> None:
    assert added("claude_code", _hook("SessionStart"), 1, TEN).tokens == 0


def test_text_in_another_agents_form_is_lost_and_the_fix_shows_the_right_one() -> None:
    cursors = json.dumps({"additional_context": TEN})
    assert added("claude_code", _hook("SessionStart"), 0, cursors).lost
    fix = right_form("claude_code", "SessionStart")
    shown = fix.split("`")[1].replace("...", TEN)
    assert added("claude_code", _hook("SessionStart"), 0, shown).tokens == 15, "the fix must work"
    wrong_event = _own("PreToolUse", TEN)
    assert added("claude_code", _hook("SessionStart"), 0, wrong_event).lost
    both = json.dumps({**json.loads(cursors), **json.loads(_own("SessionStart", TEN))})
    assert not added("claude_code", _hook("SessionStart"), 0, both).lost, "it speaks to both"


@pytest.mark.parametrize("target", TARGETS)
def test_every_fix_it_offers_is_read_by_that_agent(target: str) -> None:
    rules = facts("context")[target]
    for event in facts("rules")[target]["events"]["names"]:
        fix = right_form(target, event)
        if "print it as" in fix:
            shown = fix.split("`")[1].replace("...", TEN)
            assert added(target, _hook(event), 0, shown).tokens == estimate(TEN, target)
        else:
            assert fix.rsplit(" ", 1)[1] in rules["fields"][0]["events"]


@pytest.mark.parametrize("target", TARGETS)
def test_every_event_it_names_is_one_the_agent_has(target: str) -> None:
    rules = facts("context")[target]
    known = set(facts("rules")[target]["events"]["names"])
    named = {e for events in rules["moments"].values() for e in events} | set(rules["samples"])
    named |= set(rules["plain"]) | {e for f in rules["fields"] for e in f["events"]}
    assert named <= known


def test_a_long_text_is_cut_as_the_agent_cuts_it() -> None:
    long = "word " * 2_500  # 12,500 characters
    cut = added("claude_code", _hook("SessionStart"), 0, long)
    assert cut.tokens == estimate(long[:2_000], "claude_code")
    assert "more than the 10,000 claude_code passes on" in str(cut.cut)
    assert added("claude_code", _hook("SessionStart"), 0, "word " * 1_900).cut is None
    many = _own("SessionStart", "word " * 3_000)
    assert added("codex_cli", _hook("SessionStart"), 0, many).tokens == 2_500
    raised = _hook("SessionStart", handler={"additionalContextLimit": 0})
    assert added("codex_cli", raised, 0, many).tokens == 3_000
    assert added("copilot", _hook("sessionStart"), 0, '{"additionalContext": "a"}').cut is None


@pytest.mark.parametrize(
    ("hook", "when"),
    [
        (_hook("SessionStart"), "session"),
        (_hook("SessionStart", "*"), "session"),
        (_hook("SessionStart", "startup|resume"), "session"),
        (_hook("SessionStart", "compact"), "other"),
        (_hook("SessionStart", "start.*"), "session"),
        (_hook("SessionStart", "("), "other"),
        (_hook("SessionStart", inside_part=True), "other"),
        (_hook("UserPromptSubmit"), "prompt"),
        (_hook("PostToolUse", "Bash"), "tool"),
        (_hook("SubagentStart"), "agent"),
        (_hook("Stop"), "other"),
    ],
)
def test_when_the_text_comes(hook: Hook, when: str) -> None:
    assert moment("claude_code", hook) == when


def test_some_events_can_never_add_text() -> None:
    assert can_add("claude_code", "SessionStart")
    assert not can_add("claude_code", "SessionEnd")
    assert not can_add("cursor", "afterFileEdit")


@starts_hooks
def test_a_plugin_that_is_only_a_hook_has_a_context_cost(tmp_path: Path, capsys) -> None:
    """Anthropic's explanatory-output-style: no skill, one hook, and text in every session."""
    plugin = _plugin(tmp_path / "p", {"SessionStart": _own("SessionStart", TEN)})
    main(["check", str(plugin)])
    out = capsys.readouterr().out
    assert "Context  at least about 0 tokens in every session" in out
    assert "not counted: what 1 hook may add while the agent works: only `check --run`" in out
    main(["check", "--run", str(plugin)])
    out = capsys.readouterr().out
    assert "Context  about 15 tokens in every session\n" in out
    assert "SessionStart hook 1 adds 15 at the start of every session, counted above" in out
    assert "not counted" not in out


@starts_hooks
def test_a_hook_that_stays_silent_costs_nothing(tmp_path: Path, capsys) -> None:
    """session-verdict: its hook is written to print nothing, whatever happens."""
    hidden = _skill("v").replace("name: v", "name: v\ndisable-model-invocation: true")
    plugin = _plugin(tmp_path / "p", {"SessionStart": ""}, **{"skills/v/SKILL.md": hidden})
    main(["check", "--run", str(plugin)])
    out = capsys.readouterr().out
    assert "Context  about 0 tokens in every session, 5 more as its parts are used" in out
    assert "1 hook added nothing when sent a test event" in out


@starts_hooks
def test_a_hook_that_repeats_is_told_apart(tmp_path: Path) -> None:
    hooks = {"UserPromptSubmit": TEN, "PostToolUse": _own("PostToolUse", TEN)}
    tokens = check(_plugin(tmp_path / "p", hooks), run=True).tokens
    assert tokens and impact.in_every_session(tokens) == 0, "neither comes at the start"
    told = impact.details(tokens, "claude_code")
    assert told[:2] == [
        "UserPromptSubmit hook 1 adds 15 with every prompt",
        "PostToolUse hook 1 adds 15 with a tool call",
    ]


@starts_hooks
def test_what_a_broken_or_failed_hook_would_say_is_not_guessed(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {"SessionStart": TEN})
    (plugin / "SessionStart.txt").unlink()  # `cat` then ends with an error
    result = check(plugin, run=True)
    assert result.hooks["SessionStart:0"]["status"] == "failed"
    assert result.tokens
    assert result.tokens["notCounted"] == ["what 1 hook would add, because it did not work here"]
    assert result.tokens["atLeast"]


@starts_hooks
def test_lost_and_cut_text_are_warnings_at_the_hooks_file(tmp_path: Path) -> None:
    lost = check(
        _plugin(tmp_path / "a", {"SessionStart": '{"additional_context": "hello"}'}), run=True
    )
    [found] = lost.findings
    assert (found.severity, found.path) == ("warning", "hooks/hooks.json")
    assert "in a form claude_code does not read, so it is lost" in found.message
    cut = check(_plugin(tmp_path / "b", {"SessionStart": "word " * 2_500}), run=True)
    assert "it keeps the first 2,000" in cut.findings[0].message


@starts_hooks
def test_a_hook_is_sent_what_its_event_brings(tmp_path: Path) -> None:
    """A hook that looks at `source` must see the start of a session, or it would stay silent."""
    plugin = _plugin(tmp_path / "p", {"SessionStart": ""})
    hooks = plugin / "hooks" / "hooks.json"
    hooks.write_text(hooks.read_text().replace("cat ", "grep -o startup; : "))
    tokens = check(plugin, run=True).tokens
    assert tokens and tokens["hooks"][0]["tokens"] == 2  # `startup`: one word


def test_a_separate_agent_is_not_added_to_this_session(tmp_path: Path, capsys) -> None:
    """code-manifest: most of its text is for agents that never share this session's context."""
    plugin = _plugin(
        tmp_path / "p",
        **{"skills/s/SKILL.md": _skill("s", 10), "agents/reader.md": _skill("reader", 100)},
    )
    tokens = check(plugin).tokens
    assert tokens and (tokens["onInvoke"], tokens["separate"]) == (15, 150)
    main(["check", str(plugin)])
    out = capsys.readouterr().out
    assert "15 more as its parts are used" in out
    assert "1 separate agent: 150 in contexts of their own, not in this session" in out
    rows = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    [row] = [r for r in rows["predicate"]["attributes"] if r["attribute"] == "cost.context_tokens"]
    assert (row["values"]["onInvoke"], row["values"]["separate"]) == (15, 150)
    assert row["conditions"]["percent"] == 150


def test_files_beside_a_skill_are_named(tmp_path: Path) -> None:
    """engineering-loop: one file next to a skill holds four times what the skill does."""
    files = {
        "skills/s/SKILL.md": _skill("s"),
        "skills/s/layers.md": "word " * 100,
        "skills/s/references/deep/more.md": "word " * 10,
        "skills/s/node_modules/x/README.md": "word " * 10,
        "skills/s/.cache/old.md": "word " * 10,
        "skills/s/data.json": "{}",
        "README.md": "word " * 10,
    }
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    assert tokens and (tokens["filesBesideSkills"], tokens["ifOpened"]) == (2, 165)
    assert tokens["largestIfOpened"][0] == {"path": "skills/s/layers.md", "tokens": 150}
    assert tokens["onInvoke"] == 5, "what may be opened is not what is loaded"


def test_an_agent_kept_in_a_skills_folder_is_counted_once(tmp_path: Path) -> None:
    root = _plugin(
        tmp_path / "p",
        **{"skills/s/SKILL.md": _skill("s"), "skills/s/agents/a.md": _skill("a", 10)},
    )
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "p", "agents": ["./skills/s/agents/a.md"]})
    )
    tokens = check(root).tokens
    assert tokens and (tokens["separate"], tokens["ifOpened"]) == (15, 0)


def test_a_link_out_of_the_plugin_is_not_read(tmp_path: Path) -> None:
    root = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s")})
    (tmp_path / "secret.md").write_text("word " * 50)
    try:
        (root / "skills" / "s" / "notes.md").symlink_to(tmp_path / "secret.md")
    except OSError:
        pytest.skip("no links here")
    tokens = check(root).tokens
    assert tokens and tokens["filesBesideSkills"] == 0


def test_more_files_than_are_counted_is_said(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(parts, "MAX_BESIDE", 2)
    names = {f"skills/s/{i}.md": "word" for i in range(3)}
    tokens = check(_plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s"), **names})).tokens
    assert tokens and tokens["filesBesideSkills"] == 2
    assert "files beside the skills after the first 2" in tokens["notCounted"]


def test_a_skill_too_long_to_survive_a_long_session_is_named(tmp_path: Path) -> None:
    files = {
        "skills/long/SKILL.md": _skill("long", 5_000),
        "skills/edge/SKILL.md": _skill("edge", 3_400),  # 5,100: within what the estimate may miss
    }
    plugin = _plugin(tmp_path / "p", **files)
    tokens = check(plugin).tokens
    assert tokens and [p["path"] for p in tokens["longerThanKept"]] == ["skills/long/SKILL.md"]
    told = impact.details(tokens, "claude_code")
    assert any("keeps about the first 5,000 tokens of a skill" in line for line in told)
    assert check(plugin).findings == [], "it is told, not held against the plugin"
    other = check(plugin, target="codex_cli").tokens
    assert other and other["longerThanKept"] == [], "only Claude Code says how much it keeps"


def test_an_mcp_server_makes_the_number_a_lower_bound(tmp_path: Path, capsys) -> None:
    server = json.dumps({"mcpServers": {"s": {"command": "true"}}})
    main(["check", str(_plugin(tmp_path / "p", **{".mcp.json": server}))])
    out = capsys.readouterr().out
    assert "Context  at least about 0 tokens in every session" in out
    assert "not counted: MCP tool descriptions" in out


@starts_hooks
def test_the_page_tells_the_same(tmp_path: Path) -> None:
    files = {"skills/s/SKILL.md": _skill("s", 10), "agents/a.md": _skill("a", 100)}
    found = check(_plugin(tmp_path / "p", {"SessionStart": TEN}, **files), run=True)
    shown = page.render([found], [], ran=True)
    start = impact.in_every_session(found.tokens or {})
    assert f"<b>In every session</b><p>About {start} tokens</p>" in shown
    assert "<b>In separate agents</b><p>About 150 tokens</p>" in shown
    assert "SessionStart hook 1 adds 15 at the start of every session, counted above" in shown
