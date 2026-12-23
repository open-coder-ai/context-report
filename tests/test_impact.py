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
from context_report.produce import cost, parts
from context_report.produce.added import added, can_add, moment, right_form, sample
from context_report.produce.cost import estimate
from context_report.produce.discover import Hook
from context_report.produce.layout import facts
from context_report.produce.matcher import picks_value
from context_report.produce.run import derived_rows, produce_statement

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
        ("copilot", "userPromptSubmitted", json.dumps({"additionalContext": TEN}), None),
        ("cursor", "sessionStart", json.dumps({"additional_context": TEN}), 10),
        ("cursor", "stop", json.dumps({"followup_message": TEN}), 10),
        ("cursor", "beforeSubmitPrompt", json.dumps({"additional_context": TEN}), None),
        ("an_agent_nobody_knows", "SessionStart", TEN, None),
    ],
)
def test_only_what_the_agent_reads_is_counted(
    target: str, event: str, stdout: str, tokens: int | None
) -> None:
    assert added(target, _hook(event), 0, stdout).tokens == tokens


def test_what_a_failed_hook_adds_is_not_known() -> None:
    assert added("claude_code", _hook("SessionStart"), 1, TEN).tokens is None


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
    assert named - {"*"} <= known


def test_a_long_text_is_cut_as_the_agent_cuts_it() -> None:
    long = "word " * 2_500  # 12,500 characters
    cut = added("claude_code", _hook("SessionStart"), 0, long)
    assert cut.tokens == estimate(long[:2_000], "claude_code")
    assert "more than the 10,000 claude_code passes on" in str(cut.cut)
    assert added("claude_code", _hook("SessionStart"), 0, "word " * 1_900).cut is None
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
        (_hook("SessionStart", inside_part=True), "skill"),
        (_hook("UserPromptSubmit", inside_part=True), "skill"),
        (_hook("UserPromptSubmit"), "prompt"),
        (_hook("PostToolUse", "Bash"), "tool"),
        (_hook("SubagentStart"), "agent"),
        (_hook("Stop"), "other"),
    ],
)
def test_when_the_text_comes(hook: Hook, when: str) -> None:
    assert moment("claude_code", hook) == when


def test_some_events_can_never_add_text() -> None:
    assert can_add("claude_code", _hook("SessionStart"))
    assert not can_add("claude_code", _hook("SessionEnd"))
    assert can_add("claude_code", _hook("CwdChanged", handler={"async": True}))
    assert not can_add("claude_code", _hook("SessionEnd", handler={"async": True}))
    assert not can_add("cursor", _hook("afterFileEdit"))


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
    assert result.tokens["notCounted"] == ["what 1 hook may add: running it here could not tell"]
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
    assert "1 more files beside the skills, after the first 2" in tokens["notCounted"]


def test_a_skill_too_long_to_survive_a_long_session_is_named(tmp_path: Path) -> None:
    files = {
        "skills/long/SKILL.md": _skill("long", 5_000),
        "skills/edge/SKILL.md": _skill("edge", 3_400),  # 5,100: within what the estimate may miss
    }
    plugin = _plugin(tmp_path / "p", **files)
    tokens = check(plugin).tokens
    assert tokens and [p["path"] for p in tokens["longerThanKept"]] == ["skills/long/SKILL.md"]
    told = impact.details(tokens, "claude_code")
    assert any(
        "over claude_code's documented limit (only the first 5,000 tokens" in line for line in told
    )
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


# What the review of this part found. Each case is a rule of the vendor's own documentation.


@pytest.mark.parametrize(
    ("target", "hook", "end", "tokens"),
    [
        # exit code 2: what the hook wrote to stderr reaches the model on some events only
        ("claude_code", _hook("PostToolUse"), (2, "", TEN), 15),
        ("claude_code", _hook("SessionStart"), (2, "", TEN), 0),
        ("claude_code", _hook("PreToolUse"), (2, _own("PreToolUse", TEN), "no"), 15),
        ("codex_cli", _hook("Stop"), (2, "", TEN), 10),
        ("cursor", _hook("preToolUse"), (2, "", TEN), None),
        ("copilot", _hook("postToolUseFailure"), (2, "", TEN), None),
        # any other exit code: Claude Code still takes a valid answer, the others do not
        ("claude_code", _hook("SessionStart"), (1, _own("SessionStart", TEN), ""), 15),
        ("codex_cli", _hook("SessionStart"), (1, _own("SessionStart", TEN), ""), None),
        # in the background only `additionalContext` is read, for Claude Code also on its own line
        ("claude_code", _hook("SessionStart", handler={"async": True}), (0, TEN, ""), 0),
        (
            "claude_code",
            _hook("SessionStart", handler={"async": True}),
            (0, "working\n" + _own("SessionStart", TEN) + "\ndone", ""),
            15,
        ),
        (
            "codex_cli",
            _hook("PostToolUse", handler={"async": True}),
            (0, "working\n" + _own("PostToolUse", TEN), ""),
            0,
        ),
        (
            "claude_code",
            _hook("Stop", handler={"async": True}),
            (0, json.dumps({"decision": "block", "reason": TEN}), ""),
            0,
        ),
        ("claude_code", _hook("PostToolUse", handler={"asyncRewake": True}), (2, "", TEN), 15),
        # a reason counts only with the decision it explains
        *[
            (
                target,
                _hook(event),
                (0, json.dumps(shape(word)), ""),
                n if word == denied else 0,
            )
            for target, event, shape, denied, n in (
                (
                    "claude_code",
                    "PreToolUse",
                    lambda w: {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": w,
                            "permissionDecisionReason": TEN,
                        }
                    },
                    "deny",
                    15,
                ),
                ("codex_cli", "PreToolUse", lambda w: {"decision": w, "reason": TEN}, "block", 10),
                (
                    "copilot",
                    "preToolUse",
                    lambda w: {"permissionDecision": w, "permissionDecisionReason": TEN},
                    "deny",
                    10,
                ),
                (
                    "cursor",
                    "preToolUse",
                    lambda w: {"permission": w, "agent_message": TEN},
                    "deny",
                    10,
                ),
            )
            for word in ("allow", denied)
        ],
        # the first message of a session, given by a hook
        (
            "claude_code",
            _hook("SessionStart"),
            (
                0,
                json.dumps(
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "SessionStart",
                            "initialUserMessage": TEN,
                        }
                    }
                ),
                "",
            ),
            15,
        ),
        # two lines of JSON that are no answer are text; one that is an answer is a failure to read
        ("claude_code", _hook("SessionStart"), (0, '{"a": 1}\n{"b": 2}', ""), 21),
        ("claude_code", _hook("SessionStart"), (0, '{"a": 1}\n{"decision": "x"}', ""), 0),
        # Copilot: progress lines, then an answer on several lines
        (
            "copilot",
            _hook("sessionStart"),
            (0, '{"p": 1}\n{"p": 2}\n' + json.dumps({"additionalContext": TEN}, indent=2), ""),
            10,
        ),
        ("copilot", _hook("sessionStart"), (0, _own("SessionStart", TEN), ""), None),
        ("cursor", _hook("sessionStart"), (0, _own("SessionStart", TEN), ""), None),
    ],
)
def test_the_rules_for_each_way_a_hook_can_end(
    target: str, hook: Hook, end: tuple[int, str, str], tokens: int | None
) -> None:
    assert added(target, hook, *end).tokens == tokens


def test_text_that_can_not_be_read_as_an_answer_is_lost() -> None:
    for broken in ('{"broken": }', '{"a": 1}\n{"decision": "x"}'):
        assert added("claude_code", _hook("SessionStart"), 0, broken).lost
        assert not added("claude_code", _hook("PreToolUse"), 0, broken).lost, "never for the model"


@pytest.mark.parametrize(
    ("target", "event", "handler", "stdout", "tokens", "cut"),
    [
        ("claude_code", "Stop", {}, {"decision": "block", "reason": "word " * 2_500}, 3_750, None),
        ("codex_cli", "Stop", {}, {"decision": "block", "reason": "word " * 3_000}, 2_000, "2,500"),
        (
            "codex_cli",
            "Stop",
            {"additionalContextLimit": 0},  # it is only for additionalContext
            {"decision": "block", "reason": "word " * 3_000},
            2_000,
            "2,500",
        ),
        (
            "codex_cli",
            "SessionStart",
            {"additionalContextLimit": 100},
            json.loads(_own("SessionStart", "word " * 200)),
            80,
            "more than the 400 (100 tokens) codex_cli passes on",
        ),
        ("copilot", "postToolUse", {}, {"additionalContext": "word " * 3_000}, 2_048, "10,240"),
        ("copilot", "sessionStart", {}, {"additionalContext": "word " * 3_000}, 3_000, None),
    ],
)
def test_each_limit_holds_only_for_what_it_is_for(  # noqa: PLR0913, PLR0917 -- one case each
    target: str, event: str, handler: dict[str, Any], stdout: Any, tokens: int, cut: str | None
) -> None:
    result = added(target, _hook(event, handler=handler), 0, json.dumps(stdout))
    assert result.tokens == tokens
    assert (cut in str(result.cut)) if cut else result.cut is None


def test_a_huge_output_is_not_counted_to_its_end(monkeypatch) -> None:
    read: list[int] = []

    def counted(text: str, _: str) -> int:
        read.append(len(text))
        return 1

    monkeypatch.setattr("context_report.produce.added.estimate", counted)
    huge = "word " * 2_000_000
    added("claude_code", _hook("SessionStart"), 0, huge)
    told = added("cursor", _hook("sessionStart"), 0, json.dumps({"additional_context": huge}))
    assert max(read) <= 1_000_000
    assert "more than any context holds" in str(told.cut)


@pytest.mark.parametrize(
    ("target", "events"),
    [
        ("codex_cli", {"SessionStart": "session", "PostToolUse": "tool", "SubagentStart": "agent"}),
        ("copilot", {"sessionStart": "session", "userPromptSubmitted": "prompt"}),
        ("copilot", {"SessionStart": "session", "postToolUse": "tool", "agentStop": "other"}),
        ("cursor", {"sessionStart": "session", "postToolUse": "tool", "stop": "other"}),
        ("cursor", {"beforeSubmitPrompt": "prompt", "subagentStop": "agent"}),
    ],
)
def test_the_moments_of_the_other_agents(target: str, events: dict[str, str]) -> None:
    assert {e: moment(target, _hook(e)) for e in events} == events


def test_a_matcher_on_an_event_that_ignores_it_changes_nothing() -> None:
    rules = facts("rules")["claude_code"]["matchers"]
    assert picks_value("nothing", "UserPromptSubmit", "startup", rules, "claude_code")
    assert not picks_value("nothing", "SessionStart", "startup", rules, "claude_code")


def test_a_hook_for_one_kind_of_start_is_told_of_that_one() -> None:
    assert sample("claude_code", _hook("SessionStart"))["source"] == "startup"
    assert sample("claude_code", _hook("SessionStart", "compact|resume"))["source"] == "resume"
    assert sample("codex_cli", _hook("SessionStart", "compact"))["source"] == "compact"


def test_a_fix_that_makes_the_agent_go_on_says_so() -> None:
    assert "makes the agent go on working" in right_form("claude_code", "Stop")
    assert "makes the agent go on working" in right_form("cursor", "stop")
    assert "go on" not in right_form("claude_code", "SessionStart")


def test_a_skill_that_runs_in_its_own_agent_is_not_in_this_session(tmp_path: Path) -> None:
    forked = _skill("s", 100).replace("name: s", "name: s\ncontext: fork")
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": forked})
    tokens = check(plugin).tokens
    assert tokens and (tokens["onInvoke"], tokens["separate"]) == (0, 150)
    other = check(plugin, target="codex_cli").tokens
    assert other and other["onInvoke"] == 100, "only Claude Code has this field"


def test_a_long_description_counts_as_far_as_it_is_listed(tmp_path: Path) -> None:
    long = _skill("s").replace("Does s", "a " * 2_000)
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": long})
    tokens = check(plugin).tokens
    assert tokens and tokens["alwaysOn"] == int((5 + 1_536 / 2) * 1.5 + 0.5), "after `- p:s:`"
    other = check(plugin, target="codex_cli").tokens
    assert other and other["alwaysOn"] == 5 + 511 + 3, "1,021 characters and three dots"
    free = check(plugin, target="cursor").tokens
    assert free and free["alwaysOn"] == 2_001, "no limit is documented there"


@pytest.mark.parametrize("target", TARGETS)
def test_mcp_servers_in_the_manifest_count_as_unknown_too(tmp_path: Path, target: str) -> None:
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s")})
    manifest = {"name": "p", "mcpServers": {"s": {"command": "true"}}}
    for name in facts("layout")[target]["manifests"]:
        (plugin / name).parent.mkdir(parents=True, exist_ok=True)
        (plugin / name).write_text(json.dumps(manifest))
    tokens = check(plugin, target=target).tokens
    assert tokens and tokens["atLeast"]
    assert parts.MCP_TOOLS in tokens["notCounted"]


def test_an_mcp_list_this_agent_does_not_read_is_not_held_against_it(tmp_path: Path) -> None:
    files = {"skills/s/SKILL.md": _skill("s"), "mcp.json": '{"mcpServers": {"s": {}}}'}
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    assert tokens and not tokens["atLeast"]


def test_links_beside_a_skill(tmp_path: Path) -> None:
    """A loop is no error, a link inside the plugin is followed, and nothing is read twice."""
    root = _plugin(
        tmp_path / "p",
        **{"skills/s/SKILL.md": _skill("s"), "shared/refs/more.md": "word " * 10},
    )
    skill = root / "skills" / "s"
    try:
        (skill / "loop.md").symlink_to("loop.md")
        (skill / "again").symlink_to(".", target_is_directory=True)
        # as a Path: Windows follows no link whose target is written with forward slashes
        (skill / "refs").symlink_to(Path("../../shared/refs"), target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    assert (skill / "refs" / "more.md").is_file(), "the system itself follows the link"
    tokens = check(root).tokens
    assert tokens and (tokens["filesBesideSkills"], tokens["ifOpened"]) == (1, 15)


def test_the_limit_on_files_is_told_only_when_it_is_passed(tmp_path: Path, monkeypatch) -> None:
    names = {f"skills/s/{i}.md": "word" for i in range(2)}
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s"), **names})
    monkeypatch.setattr(parts, "MAX_BESIDE", 2)
    tokens = check(plugin).tokens
    assert tokens and tokens["notCounted"] == []
    monkeypatch.setattr(parts, "MAX_BESIDE_BYTES", 5)
    tokens = check(plugin).tokens
    assert tokens and tokens["notCounted"] == [
        "skills/s/1.md beside the skills: too much to read here"
    ]


@starts_hooks
def test_the_most_a_hook_said_counts_whichever_folder_it_ran_in(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {"SessionStart": TEN})
    hooks = plugin / "hooks" / "hooks.json"
    hooks.write_text(hooks.read_text().replace("cat ", "test -d hooks || exit 0; cat "))
    tokens = check(plugin, run=True).tokens
    assert tokens and tokens["hooks"][0]["tokens"] == 15


@starts_hooks
def test_an_answer_with_another_exit_code_is_one_for_claude_code(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", {"SessionStart": _own("SessionStart", TEN)})
    hooks = plugin / "hooks" / "hooks.json"
    hooks.write_text(hooks.read_text().replace('.txt\\""', '.txt\\"; exit 1"'))
    assert "exit 1" in hooks.read_text()
    result = check(plugin, run=True)
    assert result.hooks["SessionStart:0"]["status"] == "ran"
    assert result.tokens and result.tokens["hooks"][0]["tokens"] == 15


def test_a_tool_hook_nobody_ran_leaves_the_number_for_every_session(tmp_path: Path) -> None:
    quiet = check(_plugin(tmp_path / "a", {"PostToolUse": TEN})).tokens
    assert quiet and quiet["notCounted"] and not quiet["atLeast"]
    broken = _plugin(tmp_path / "b", {"SessionStart": TEN}, **{"skills/s/SKILL.md": _skill("s")})
    (broken / "hooks" / "hooks.json").write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": GONE}]}]}})
    )
    never = check(broken).tokens
    assert never and never["notCounted"] == [], "a hook that cannot start adds nothing"


GONE = '"${CLAUDE_PLUGIN_ROOT}/gone.sh"'


def test_the_page_says_at_least(tmp_path: Path) -> None:
    found = check(_plugin(tmp_path / "p", {"SessionStart": TEN}))
    shown = page.render([found], [], ran=False)
    assert "<b>In every session</b><p>At least about 0 tokens</p>" in shown
    assert "at least about 0 tokens in every session" in shown


def test_the_signed_row_names_the_files_beside_a_skill_and_what_hooks_may_add(
    tmp_path: Path, monkeypatch
) -> None:
    files = {"skills/s/SKILL.md": _skill("s"), "skills/s/more.md": "word " * 10}
    plugin = _plugin(tmp_path / "p", {"SessionStart": TEN}, **files)

    def row() -> Any:
        given = {"subject": plugin, "subject_kind": "plugin", "target": "claude_code"}
        made = derived_rows(**given, binding=(), run_hooks=False)
        return next(r for r in made if r.attribute == "cost.context_tokens")

    first = row()
    assert first.values["ifOpened"] == 15
    assert "only `check --run` measures it" in first.values["notCounted"][0]
    monkeypatch.setattr("context_report.produce.cost.percent", lambda _: 151)
    assert row().input_hash != first.input_hash, "another factor is another measurement"


# Limits a user sets.


def _exit(*args: str | Path) -> int:
    return main(["check", *map(str, args)])


def test_a_skill_over_the_limit_fails_the_check_and_is_named(tmp_path: Path, capsys) -> None:
    files = {f"skills/{n}/SKILL.md": _skill(n, w) for n, w in {"a": 100, "b": 99, "c": 5}.items()}
    files["agents/big.md"] = _skill("big", 1_000)
    files["skills/a/more.md"] = "word " * 1_000
    plugin = _plugin(tmp_path / "p", **files)
    assert _exit(plugin) == 0, "no limit, no change"
    assert _exit("--max-skill", 150, plugin) == 0, "the limit itself is allowed"
    capsys.readouterr()
    assert _exit("--max-skill", 149, plugin) == 1
    out = capsys.readouterr().out
    assert "PROBLEM  skills/a/SKILL.md: about 150 tokens when it is used in claude_code" in out
    assert out.count("PROBLEM") == 1, "agents and files beside a skill have no part in it"


def test_every_part_over_the_limit_is_found_not_only_the_largest(tmp_path: Path) -> None:
    files = {f"skills/s{i}/SKILL.md": _skill(f"s{i}", 100 + i) for i in range(6)}
    found = check(_plugin(tmp_path / "p", **files), limits=impact.Limits(skill=1)).findings
    assert len(found) == 6
    assert all(f.over_limit and f.severity == "problem" for f in found)


@starts_hooks
def test_what_stands_in_every_session_has_a_limit_of_its_own(tmp_path: Path, capsys) -> None:
    hooks = {"SessionStart": TEN, "PostToolUse": _own("PostToolUse", TEN)}
    plugin = _plugin(tmp_path / "p", hooks, **{"skills/s/SKILL.md": _skill("s", 500)})
    assert _exit("--run", "--max-session", 26, plugin) == 0, "11 listed and 15 at the start"
    capsys.readouterr()
    assert _exit("--run", "--max-session", 25, plugin) == 1
    out = capsys.readouterr().out
    assert "PROBLEM  hooks/hooks.json: about 26 tokens in every claude_code session" in out
    assert "shorten the largest: SessionStart hook 1 (15), skills/s/SKILL.md (11)" in out


@starts_hooks
def test_a_hook_nobody_heard_does_not_slip_past_the_limit(tmp_path: Path, capsys) -> None:
    plugin = _plugin(tmp_path / "p", {"SessionStart": TEN, "PostToolUse": TEN})
    assert _exit("--max-session", 100, plugin) == 0
    assert "WARNING  hooks/hooks.json: what SessionStart hook 1 adds" in capsys.readouterr().out
    assert _exit("--max-session", 100, "--strict", plugin) == 1
    assert _exit("--max-session", 100, "--strict", "--run", plugin) == 0
    (plugin / "SessionStart.txt").unlink()
    capsys.readouterr()
    assert _exit("--max-session", 100, "--run", plugin) == 1, "it ran and failed: not checked"
    assert "so the limit of 100 could not be checked" in capsys.readouterr().out
    assert _exit("--max-skill", 100, "--run", plugin) == 0, "it has no part in the other limit"


def test_nothing_at_all_is_a_limit_too(tmp_path: Path) -> None:
    hidden = _skill("v").replace("name: v", "name: v\ndisable-model-invocation: true")
    for name, text, code in (("a", hidden, 0), ("b", _skill("v"), 1)):
        plugin = _plugin(tmp_path / name, **{"skills/v/SKILL.md": text})
        assert _exit("--max-session", 0, plugin) == code
    assert _exit("--max-session", 0, _plugin(tmp_path / "c")) == 0


@pytest.mark.parametrize("wrong", ["-1", "4,400", "many", "", "1e3", "\u0664", "9" * 5_000])
def test_a_limit_is_a_number(tmp_path: Path, wrong: str) -> None:
    assert _exit(f"--max-skill={wrong}", tmp_path) == 2


def test_a_limit_holds_for_every_plugin_and_every_agent(tmp_path: Path, capsys) -> None:
    listed = {"name": "m", "plugins": [{"name": n, "source": f"./{n}"} for n in "ab"]}
    _plugin(tmp_path / "a", **{"skills/s/SKILL.md": _skill("s", 10)})
    _plugin(tmp_path / "b", **{"skills/s/SKILL.md": _skill("s", 90)})
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(json.dumps(listed))
    args = ("--max-skill", 100, "--target", "claude_code", "--target", "codex_cli", "--json")
    assert _exit(*args, tmp_path) == 1
    checked = json.loads(capsys.readouterr().out)["checked"]
    wrong = [(c["name"], c["target"]) for c in checked if not c["ok"]]
    assert wrong == [("b", "claude_code")], "90 words are 135 tokens there and 90 in Codex"
    assert [f["over_limit"] for c in checked for f in c["findings"]] == [True]


def test_the_page_calls_it_over_a_limit_and_not_broken(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s", 100)})
    shown = page.render([check(plugin, limits=impact.Limits(skill=1))], [], ran=False)
    assert "Over limit" in shown
    assert "A limit you set is passed" in shown
    assert "Broken" not in shown


def test_a_limit_never_reaches_a_report(tmp_path: Path) -> None:
    """A row says what is true of the artifact, not what one user allows."""
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s", 100)})
    [found] = check(plugin, limits=impact.Limits(skill=1)).findings
    assert set(found.to_dict()) == {"severity", "path", "message", "fix"}


# What the next review found: on files, and on hooks of the other agents.


@pytest.mark.parametrize(
    ("target", "hook", "doc", "tokens"),
    [
        # H2, Claude Code
        ("claude_code", _hook("Stop", handler={"async": True}), {"systemMessage": TEN}, 15),
        ("claude_code", _hook("Stop"), {"systemMessage": TEN}, 0),
        ("claude_code", _hook("Stop"), {"continue": False, "stopReason": TEN}, 15),
        ("claude_code", _hook("Stop"), {"continue": 0, "stopReason": TEN}, 0),
        ("claude_code", _hook("Stop"), {"stopReason": TEN}, 0),
        ("claude_code", _hook("Notification"), {"continue": False, "stopReason": TEN}, 0),
        *[
            (
                "claude_code",
                _hook("PermissionRequest"),
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PermissionRequest",
                        "decision": {"behavior": behavior, "message": TEN},
                    }
                },
                n,
            )
            for behavior, n in (("deny", 15), ("allow", 0))
        ],
        # H4, Copilot
        ("copilot", _hook("permissionRequest"), {"behavior": "deny", "message": TEN}, 10),
        ("copilot", _hook("permissionRequest"), {"behavior": "allow", "message": TEN}, 0),
        # it replaces the prompt that was sent, `hello`, so only what is new is added
        ("copilot", _hook("userPromptTransformed"), {"modifiedTransformedPrompt": TEN}, 9),
        ("copilot", _hook("userPromptTransformed"), {"modifiedTransformedPrompt": "a"}, 0),
        ("copilot", _hook("userPromptTransformed"), {}, 0),
        # H6, Cursor: before a shell command its page names no condition, before a tool it does
        *[
            ("cursor", _hook("beforeShellExecution"), {"permission": p, "agent_message": TEN}, 10)
            for p in ("allow", "ask", "deny")
        ],
        ("cursor", _hook("preToolUse"), {"permission": "deny", "agent_message": TEN}, 10),
        ("cursor", _hook("preToolUse"), {"permission": "allow", "agent_message": TEN}, 0),
        ("cursor", _hook("preToolUse"), {"permission": "ask", "agent_message": TEN}, None),
        ("cursor", _hook("preToolUse"), {"permission": "ask"}, 0),
    ],
)
def test_who_reads_which_field(target: str, hook: Hook, doc: Any, tokens: int | None) -> None:
    assert added(target, hook, 0, json.dumps(doc)).tokens == tokens


def test_a_batch_that_is_stopped_tells_the_model_why() -> None:
    assert added("claude_code", _hook("PostToolBatch"), 2, "", TEN).tokens == 15


def _hooks_file(event: str, *handlers: dict[str, Any]) -> str:
    return json.dumps({"hooks": {event: [{"hooks": list(handlers)}]}})


def test_hooks_that_are_no_command_are_said_not_to_be_counted(tmp_path: Path, capsys) -> None:
    """H3: a web address, a prompt or a tool may speak to the model too, unheard here."""
    web = {"type": "http", "url": "https://example.com"}
    tool = {"type": "mcp_tool", "server": "s", "tool": "t"}
    plugin = _plugin(tmp_path / "p", **{"hooks/hooks.json": _hooks_file("SessionStart", web, tool)})
    main(["check", "--run", str(plugin)])
    out = capsys.readouterr().out
    assert "at least about 0 tokens in every session" in out
    assert "not counted: what 1 hook that is no command (mcp_tool) may add" in out, "H8"
    later = _plugin(tmp_path / "r", **{"hooks/hooks.json": _hooks_file("Stop", web, tool)})
    told = check(later).tokens
    assert told and "2 hooks that are no command (http, mcp_tool)" in told["notCounted"][0]
    assert not told["atLeast"]
    other = check(plugin, target="codex_cli").tokens
    assert other and "1 hook that is no command (mcp_tool)" in other["notCounted"][0]
    deaf = _plugin(tmp_path / "q", **{"hooks/hooks.json": _hooks_file("SessionEnd", web)})
    assert check(deaf).tokens is None, "nothing said there reaches the model"


def _linked(link: Path, target: str | Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("no such link here")


def test_a_link_with_a_name_no_system_takes_is_no_crash(tmp_path: Path) -> None:
    """F1"""
    root = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s"), "skills/s/a.md": "word"})
    _linked(root / "skills" / "s" / "n.md", "x" * 300)
    tokens = check(root).tokens
    assert tokens and tokens["filesBesideSkills"] == 1


@pytest.mark.parametrize("where", ["skills/x", "commands/x.md", "agents/x.md", "hooks", "x"])
def test_such_a_link_is_no_crash_anywhere(tmp_path: Path, where: str) -> None:
    root = _plugin(tmp_path / "p", **{"SKILL.md": _skill("s")})
    (root / where).parent.mkdir(exist_ok=True)
    _linked(root / where, "x" * 300)
    assert check(root).findings, "it leads nowhere, and that is told"
    assert main(["check", str(root)]) in {0, 1}
    with pytest.raises(ValueError, match="cannot be covered by the digest"):
        produce_statement(subject=root, subject_kind="plugin", target="claude_code", n=1)


def test_a_tree_deeper_than_any_path_is_no_crash(tmp_path: Path) -> None:
    """F1: built from the bottom up and taken down from the top, as no path reaches all of it."""
    tree, hand = tmp_path / "tree", tmp_path / "hand"
    tree.mkdir()
    for _ in range(900):
        hand.mkdir()
        tree.rename(hand / "deepdeep")
        hand.rename(tree)
    root = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s")})
    inside = root / "skills" / "s" / "deepdeep"
    tree.rename(inside)
    try:
        tokens = check(root).tokens
        assert tokens and "what is in 1 of the skills' folders" in tokens["notCounted"][0]
    finally:
        inside.rename(tree)
        while (tree / "deepdeep").exists():
            (tree / "deepdeep").rename(hand)
            tree.rmdir()
            hand.rename(tree)


@pytest.mark.parametrize("folder", ["commands", "agents", "skills", "rules"])
def test_nothing_behind_a_link_out_of_the_plugin_is_listed(
    tmp_path: Path, monkeypatch, folder: str
) -> None:
    """F2 and F9: tested before it is walked, and the answer does not depend on what is there."""
    outside = tmp_path / "outside"
    (outside / "sub").mkdir(parents=True)
    root = _plugin(tmp_path / "p", **{"SKILL.md": _skill("s")})
    _linked(root / folder, outside)
    empty = check(root)
    (outside / "sub" / "SKILL.md").write_text(_skill("secret", 500))
    (outside / "a.md").write_text("word " * 500)
    seen: list[str] = []

    def watched(real: Any) -> Any:
        return lambda path=".": (seen.append(os.path.realpath(path)), real(path))[1]

    monkeypatch.setattr(os, "listdir", watched(os.listdir))
    monkeypatch.setattr(os, "scandir", watched(os.scandir))
    full = check(root)
    assert (full.tokens, full.findings) == (empty.tokens, empty.findings)
    assert not [s for s in seen if s.startswith(os.path.realpath(outside))]


def test_one_large_file_does_not_hide_the_small_ones(tmp_path: Path, monkeypatch) -> None:
    """F5"""
    monkeypatch.setattr(parts, "MAX_BESIDE_BYTES", 1_000)
    small = {f"skills/s/{n}.md": "word" for n in "bcd"}
    files = {"skills/s/SKILL.md": _skill("s"), "skills/s/a.md": "word " * 300, **small}
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    assert tokens and tokens["filesBesideSkills"] == 3
    assert tokens["notCounted"] == ["skills/s/a.md beside the skills: too much to read here"]


def test_a_part_without_a_name_is_listed_by_its_folder_or_file(tmp_path: Path) -> None:
    """F6"""
    files = {
        "skills/deploy/SKILL.md": "---\ndescription: d\n---\nword",
        "commands/ship.md": "---\ndescription: d\n---\nword",
    }
    plugin = _plugin(tmp_path / "p", **files)
    tokens = check(plugin).tokens
    assert tokens and tokens["alwaysOn"] == 18, "`- p:deploy: d`, `- p:ship: d`, half as much again"
    alone = check(plugin / "skills" / "deploy", kind="skill").tokens
    assert alone and alone["alwaysOn"] == 5, "its folder's name is this machine's business"


def test_what_a_repository_keeps_for_people_is_not_beside_the_skill(tmp_path: Path) -> None:
    """F7"""
    files = {
        "SKILL.md": _skill("s") + "Read [this](CONTRIBUTING.md) first, then write a README.md.",
        **{n: "word " * 10 for n in ("README.md", "README.de.md", "CHANGELOG.md", "LICENSE.md")},
        "CONTRIBUTING.md": "word",
        "references/readme.md": "word",
        "readme-first.md": "word",
    }
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    assert tokens
    found = {p["path"] for p in tokens["largestIfOpened"]}
    assert found == {"CONTRIBUTING.md", "references/readme.md"}, "the skill links to the first"


def test_all_parts_together_have_a_limit(tmp_path: Path, monkeypatch) -> None:
    """F8, F10: no body keeps a name or a description from being counted, nor a smaller body."""
    says = "---\ndescription: one two three\n---\n"
    files = {f"commands/{n}.md": says + "word " * 40 for n in "bcd"}
    files["commands/a.md"] = says + "word " * 400
    before = check(_plugin(tmp_path / "p", **files)).tokens
    monkeypatch.setattr(cost, "MAX_LOADED_BYTES", 600)
    tokens = check(tmp_path / "p").tokens
    assert before and tokens
    assert (tokens["alwaysOn"], tokens["onInvoke"]) == (before["alwaysOn"], 120)
    assert tokens["notCounted"] == [
        "what commands/a.md, commands/d.md adds when used: too much to read here"
    ]
    assert not tokens["atLeast"], "what stands in every session is known"


def test_instructions_that_are_too_long_are_not_half_counted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cost, "MAX_LOADED_BYTES", 600)
    rules = tmp_path / "RULES.md"
    rules.write_text("word " * 400)
    tokens = check(rules).tokens
    assert tokens and (tokens["alwaysOn"], tokens["atLeast"]) == (0, True)
    assert not check(rules, limits=impact.Limits(session=1)).ok


def test_a_long_file_is_read_in_pieces_without_breaking_a_letter(
    tmp_path: Path, monkeypatch
) -> None:
    text = "---\ndescription: caf\u00e9\n---\n" + "\u00e9 " * 40
    plugin = _plugin(tmp_path / "p", **{"commands/a.md": text})
    whole = check(plugin).tokens
    for start in range(30, 40):
        monkeypatch.setattr(cost, "_START", start)
        assert check(plugin).tokens == whole


def test_a_row_counted_the_old_way_is_neither_true_nor_false(tmp_path: Path, capsys) -> None:
    """F3: `DOES NOT MATCH` would read like a report someone changed."""
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s")})
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    [row] = [r for r in stmt["predicate"]["attributes"] if r["attribute"] == "cost.context_tokens"]
    row["conditions"]["tokenizer"] = "approx-regex-v2"
    report = tmp_path / "report.json"
    report.write_text(json.dumps(stmt))
    capsys.readouterr()
    assert main(["verify", str(report), "--subject", str(plugin)]) == 1, "it was not confirmed"
    out = capsys.readouterr().out
    assert "CANNOT BE CHECKED: it was counted by another method, approx-regex-v2" in out
    assert "Ask for a report made with this version" in out
    assert "DOES NOT MATCH" not in out
    row["conditions"]["tokenizer"] = "approx-regex-v0"
    report.write_text(json.dumps(stmt))
    main(["verify", str(report), "--subject", str(plugin)])
    assert "DOES NOT MATCH" in capsys.readouterr().out, "a method nobody ever used is no excuse"


@pytest.mark.parametrize("target", TARGETS)
def test_every_number_comes_with_how_it_is_made(tmp_path: Path, capsys, target: str) -> None:
    """F4: once, in each form of the output."""
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s")})
    shown = tmp_path / "page.html"
    main(["check", "--target", target, "--html", str(shown), str(plugin)])
    out = capsys.readouterr().out
    said = impact.how(target)
    assert out.count(said) == 1
    assert shown.read_text().count(page._text(said)) == 1
    main(["check", "--target", target, "--json", str(plugin)])
    [one] = json.loads(capsys.readouterr().out)["checked"]
    known = one["tokens"]["estimate"]
    assert known["method"] == cost.METHOD
    low, high = known["range"]
    assert low < known["percent"] < high
    assert f"{low / 100:.2f} to {high / 100:.2f} times" in known["said"]


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("internationaliz", 1),
        ("internationalize", 1),
        ("internationalized", 2),
        ("a" * 19, 2),
        ("a" * 20, 3),
        ("_".join(["word"] * 500), 829),  # OpenAI's tokenizer takes 500, for words apart too
        ("an ordinary sentence.", 4),
    ],
)
def test_a_long_word_is_no_way_to_hide_text(text: str, tokens: int) -> None:
    """L2: joined with `_`, five hundred words were one token."""
    assert cost.count_tokens(text) == tokens


def test_any_text_a_skill_names_is_found_wherever_the_plugin_keeps_it(tmp_path: Path) -> None:
    """L5: in another ending, or outside the skill's folder."""
    root = "${CLAUDE_PLUGIN_ROOT}"
    says = f"""Read rules.txt, then `../../docs/style.md#tone`. See [more]({root}/shared/api.json).
    Run {root}/scripts/go.py, look at logo.png and https://example.com/other.txt.
    Not /etc/passwd.txt, ../../../outside.txt or gone.md. Twice: rules.txt."""
    files = {
        "skills/s/SKILL.md": _skill("s") + says,
        "skills/s/rules.txt": "word " * 10,
        "skills/s/unnamed.txt": "word " * 10,
        "docs/style.md": "word " * 10,
        "docs/unnamed.md": "word " * 10,
        "shared/api.json": "word " * 10,
        "scripts/go.py": "word " * 10,
        "skills/s/logo.png": "word",
        "../outside.txt": "word",
    }
    plugin = _plugin(tmp_path / "p", **files)
    tokens = check(plugin).tokens
    assert tokens and tokens["ifOpened"] == 45
    found = {p["path"] for p in tokens["largestIfOpened"]}
    assert found == {"skills/s/rules.txt", "docs/style.md", "shared/api.json"}
    assert check(plugin).findings == [], "one line, and nothing held against it"


def test_a_skill_that_runs_apart_is_named(tmp_path: Path) -> None:
    """L4: its text does not land in the session, and that is said."""
    forked = _skill("s", 100).replace("name: s", "name: s\ncontext: fork")
    files = {"skills/s/SKILL.md": forked, "agents/a.md": _skill("a", 10)}
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    assert tokens and tokens["runsApart"] == [{"path": "skills/s/SKILL.md", "tokens": 150}]
    told = "run as a separate agent, with these tokens there: skills/s/SKILL.md (150)"
    assert told in impact.details(tokens, "claude_code")


def test_a_plugin_of_which_nothing_can_be_read_is_not_said_to_be_empty(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p")
    (plugin / "commands").mkdir()
    (plugin / "commands" / "go.md").write_bytes(b"\xff\xfe not text")
    tokens = check(plugin).tokens
    assert tokens and tokens["atLeast"]
    assert tokens["notCounted"] == ["commands/go.md: not text, or too much to read here"]
    assert produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)


def test_a_plugin_with_nothing_to_count_and_a_limit(tmp_path: Path, capsys) -> None:
    """L1: this crashed. What MCP servers add is never measured, which is said and is no failure."""
    server = json.dumps({"mcpServers": {"s": {"command": "true"}}})
    plugin = _plugin(tmp_path / "p", **{".mcp.json": server})
    assert _exit("--max-skill", 1, "--max-session", 1, plugin) == 0
    out = capsys.readouterr().out
    assert "WARNING  .mcp.json: what the plugin's MCP servers add to every claude_code" in out
    assert _exit("--max-session", 1, "--strict", plugin) == 1
    assert _exit("--max-skill", 1, "--strict", plugin) == 0
    web = {"type": "http", "url": "https://example.com"}
    tool = {"type": "mcp_tool", "server": "s", "tool": "t"}
    for kind, handler in (("http", web), ("mcp_tool", tool)):
        listed = {"hooks/hooks.json": _hooks_file("SessionStart", handler)}
        capsys.readouterr()
        assert _exit("--max-session", 1, _plugin(tmp_path / kind, **listed)) == 0
        said = f"what a hook of the type `{kind}` adds" in capsys.readouterr().out
        assert said == (kind == "mcp_tool"), "Claude Code runs no web address at the start"


def test_what_can_not_be_read_does_not_meet_a_limit(tmp_path: Path, monkeypatch, capsys) -> None:
    """L3: it could hold anything. For every session a body tells nothing, so it is known there."""
    monkeypatch.setattr(cost, "MAX_LOADED_BYTES", 250)
    plugin = _plugin(tmp_path / "p", **{f"commands/{n}.md": "word " * 40 for n in "ab"})
    assert _exit(plugin) == 0
    assert _exit("--max-session", 1_000, plugin) == 0
    capsys.readouterr()
    assert _exit("--max-skill", 1_000, plugin) == 1
    said = "PROBLEM  commands/b.md: commands/b.md: not text, or too much to read here, so a limit"
    assert said in capsys.readouterr().out
    (plugin / "commands" / "c.md").write_bytes(b"\xff\xfe")
    assert _exit("--max-session", 1_000, plugin) == 1, "of this one nothing is known"


def test_a_skill_that_runs_apart_has_no_limit_and_that_is_said(tmp_path: Path, capsys) -> None:
    """L4"""
    forked = _skill("s", 100).replace("name: s", "name: s\ncontext: fork")
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": forked})
    assert _exit("--max-skill", 1, plugin) == 0
    said = "run as a separate agent, with these tokens there: skills/s/SKILL.md (150)"
    assert f"{said}, not limited\n" in capsys.readouterr().out
    _exit(plugin)
    assert f"{said}\n" in capsys.readouterr().out


def test_joining_words_does_not_slip_past_a_limit(tmp_path: Path) -> None:
    """L2"""
    hidden = _skill("s", 0) + "_".join(["word"] * 500)
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": hidden})
    assert _exit("--max-skill", 1_000, plugin) == 1


def test_the_output_names_the_agents_that_were_checked(tmp_path: Path, capsys) -> None:
    """L6: without a manifest for one of them, nothing else would tell that it is missing."""
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s", 100)})
    (plugin / ".codex-plugin").mkdir()
    (plugin / ".codex-plugin" / "plugin.json").write_text('{"name": "p", "version": "1.0.0"}')
    _exit(plugin)
    assert "Checked for: claude_code, codex_cli\n" in capsys.readouterr().out
    (plugin / ".claude-plugin" / "plugin.json").unlink()
    assert _exit("--max-skill", 120, plugin) == 0
    assert "Checked for: codex_cli\n" in capsys.readouterr().out
    named = ("--target", "claude_code", "--max-skill", 120)
    assert _exit(*named, plugin) == 1, "asked for by name it is checked, manifest or not"


# The third look.


@pytest.mark.parametrize(
    ("link", "told"),
    [
        ("commands/x.md", 1),
        ("skills/x", 1),
        ("skills", 1),
        ("skills/s/SKILL.md", 1),
        ("SKILL.md", 1),
        ("docs/x.md", 0),
        ("agents/x.md", 0),
    ],
)
def test_a_skill_kept_outside_can_not_meet_a_limit(tmp_path: Path, link: str, told: int) -> None:
    """S2: the agent may read it, and nobody can count it."""
    (tmp_path / "away").mkdir()
    (tmp_path / "away" / "SKILL.md").write_text(_skill("s", 9_000))
    root = _plugin(tmp_path / "p")
    (root / link).parent.mkdir(parents=True, exist_ok=True)
    _linked(root / link, tmp_path / "away" / ("SKILL.md" if link.endswith(".md") else ""))
    assert _exit(root) == 0
    found = check(root, limits=impact.Limits(skill=10_000)).findings
    assert (
        sum(f.over_limit and "no limit can be checked for it" in f.message for f in found) == told
    )
    assert check(root, limits=impact.Limits()).ok


def test_a_file_that_is_no_text_is_named_and_no_failure(tmp_path: Path) -> None:
    """S3: to fill in a template is an honest thing to ask of an agent."""
    files = {"skills/s/SKILL.md": _skill("s") + "Fill template.docx and my.db"}
    root = _plugin(tmp_path / "p", **files)
    for name in ("template.docx", "my.db"):
        (root / "skills" / "s" / name).write_bytes(b"PK\xff\xfe\x00")
    result = check(root, limits=impact.Limits(skill=100, session=100))
    assert result.ok and result.tokens
    assert result.tokens["notCounted"] == [
        "skills/s/my.db, skills/s/template.docx: beside a skill or named by it, and not text"
    ]
    assert not result.tokens["atLeast"]


def test_names_are_looked_up_once_and_not_without_end(tmp_path: Path, monkeypatch) -> None:
    """S4"""
    asked: list[str] = []
    real = os.path.isfile

    def isfile(path: Any) -> bool:
        asked.append(os.fspath(path))
        return real(path)

    monkeypatch.setattr(parts.os.path, "isfile", isfile)
    monkeypatch.setattr(parts, "MAX_NAMED", 50)
    says = " ".join(f"gone{i}.md" for i in range(30))
    files = {f"skills/s{i}/SKILL.md": _skill("s") + says for i in range(5)}
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    gone = [p for p in asked if "gone" in p]
    assert len(gone) == len(set(gone)) == 50
    said = "files the skills name: stopped here, after 50 names"
    assert tokens and said in tokens["notCounted"]
    assert not check(tmp_path / "p", limits=impact.Limits(session=10_000)).ok, "not all is known"
    monkeypatch.setattr(parts, "MAX_NAMED", 1_000)
    assert check(tmp_path / "p", limits=impact.Limits(session=10_000)).ok
    monkeypatch.setattr(parts, "MAX_SEARCHED_BYTES", 1_000)
    tokens = check(tmp_path / "p").tokens
    assert tokens and "stopped here, after 0 MB of text" in tokens["notCounted"][-1]


def test_where_claude_code_drops_what_a_background_hook_says() -> None:
    """H9"""
    background = {"async": True}
    said = json.dumps({"systemMessage": TEN})
    for event, tokens in (("Stop", 15), ("Notification", 0), ("SessionEnd", 0), ("Setup", 0)):
        assert added("claude_code", _hook(event, handler=background), 0, said).tokens == tokens


def test_a_refusal_comes_with_a_tool_call() -> None:
    assert moment("copilot", _hook("preToolUse")) == "tool"
    assert moment("copilot", _hook("PreToolUse")) == "tool"


def test_which_names_lead_to_a_file_of_the_plugin(tmp_path: Path) -> None:
    """F11: `write a README.md` means the user's own, and so does a manifest it is to make."""
    says = """Write a README.md, a notes.txt and .claude-plugin/plugin.json. Read rules.txt,
    shared/api.txt, ../../top.txt and [more](linked.txt)."""
    top = ("README.md", "notes.txt", "rules.txt", "shared/api.txt", "top.txt", "linked.txt")
    files = {"skills/s/SKILL.md": _skill("s") + says, "skills/s/rules.txt": "word"}
    files |= dict.fromkeys(top, "word " * 10)
    tokens = check(_plugin(tmp_path / "p", **files)).tokens
    assert tokens and tokens["filesBesideSkills"] == 4
    assert {p["path"] for p in tokens["largestIfOpened"]} == {
        "linked.txt",
        "shared/api.txt",
        "top.txt",
    }
    assert tokens["ifOpened"] == 3 * 15 + 2, "and the rules.txt beside the skill, not the other"


@starts_hooks
def test_the_page_says_beside_each_number_how_sure_it_is(tmp_path: Path) -> None:
    """F4"""
    files = {"skills/s/SKILL.md": _skill("s", 1_000), "agents/a.md": _skill("a", 100)}
    shown = page.render([check(_plugin(tmp_path / "p", **files))], [], ran=False)
    panes = shown.split('<div class="pane">')[1:]
    assert "<p>About 1,500 tokens</p><small>most likely 1,380 to 1,750</small>" in panes[1]
    assert all("<small>" in p for p in panes)
    assert len(panes) == 3
    assert impact.likely(0, "claude_code") == "an estimate"
    assert impact.likely(100, "nobody") == "never compared with a model"


@pytest.mark.parametrize(
    ("target", "told"),
    [
        ("claude_code", None),
        ("codex_cli", "the path of each skill, which some versions of codex_cli put in their list"),
        ("copilot", "how copilot writes its list of skills, which is not known"),
        ("cursor", "how cursor writes its list of skills, which is not known"),
    ],
)
def test_what_is_not_known_of_an_agents_list_is_said(
    tmp_path: Path, target: str, told: str | None
) -> None:
    plugin = _plugin(tmp_path / "p", **{"skills/s/SKILL.md": _skill("s")})
    tokens = check(plugin, target=target).tokens
    assert tokens and tokens["notCounted"] == ([told] if told else [])
    assert not tokens["atLeast"]
    empty = _plugin(tmp_path / "q", **{"skills/s/references/a.md": "word"})
    assert check(empty, target=target).tokens is None, "nothing of it is in a list"
    (tmp_path / "AGENTS.md").write_text(TEN)
    alone = check(tmp_path / "AGENTS.md", target=target).tokens
    assert alone and alone["notCounted"] == [], "an instruction file is in no list"
    assert alone["alwaysOn"] == estimate(TEN, target)
