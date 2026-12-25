"""Plugins and reports nobody here wrote: say what is wrong, never crash and never stay silent."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from context_report.check import check, targets_of
from context_report.cli import main
from context_report.frontmatter import FrontmatterError, split, split_loosely
from context_report.produce.parts import RULE, SKILL, parts_of, split_text
from context_report.produce.reachability import reachability_row
from context_report.produce.run import produce_statement
from context_report.produce.start import start_hook
from context_report.recompute import recompute
from context_report.rows import FAILED, NOT_AVAILABLE, PASSED
from context_report.statement import digest_path
from context_report.terminal import printable

ROOT = "${CLAUDE_PLUGIN_ROOT}"
SKILL_TEXT = "---\nname: s\ndescription: d\n---\nbody\n"


def _plugin(root: Path, hooks: Any = None, manifest: Any = None) -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    text = manifest if isinstance(manifest, str) else json.dumps(manifest or {"name": "p"})
    (root / ".claude-plugin" / "plugin.json").write_text(text)
    if hooks is not None:
        (root / "hooks").mkdir()
        text = hooks if isinstance(hooks, str) else json.dumps({"hooks": hooks})
        (root / "hooks" / "hooks.json").write_text(text)
    return root


def _hook(command: Any, event: str = "PreToolUse", **fields: Any) -> dict[str, Any]:
    return {event: [{"hooks": [{"type": "command", "command": command, **fields}]}]}


def _script(path: Path, body: str = "exit 0\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def _messages(plugin: Path, **kw: Any) -> str:
    return "\n".join(f"{f.path}: {f.message}" for f in check(plugin, **kw).findings)


# --- starting a hook the way its client does


def test_exec_form_keeps_each_argument_whole(tmp_path: Path) -> None:
    """A hook with `args` has no shell: a path with a space is one word, and `$(...)` is text."""
    plugin = _plugin(tmp_path / "with space", _hook(f"{ROOT}/my hook.sh", args=["$(touch ran)"]))
    _script(plugin / "my hook.sh", 'case "$1" in *touch*) exit 0;; esac\nexit 127\n')
    for run in (False, True):
        result = check(plugin, run=run)
        assert result.ok, result.findings
        assert result.hooks["PreToolUse:0"]["status"] == ("ran" if run else "starts")
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    rows = {r["attribute"]: r for r in stmt["predicate"]["attributes"]}
    assert rows["reachability"]["result"] == PASSED
    assert rows["cost.latency_ms"]["result"] == PASSED
    assert not list(tmp_path.rglob("ran"))


def test_an_honest_exec_form_report_verifies_in_a_folder_with_a_space(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "plain", _hook("python3", args=[f"{ROOT}/g.py"]))
    (plugin / "g.py").write_text("")
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    moved = tmp_path / "with space"
    shutil.copytree(plugin, moved)
    assert recompute(stmt, moved, run_hooks=True).ok


def test_a_program_that_cannot_be_started_directly_gets_the_shells_exit_code(
    tmp_path: Path,
) -> None:
    def code(argv: tuple[str, ...]) -> int:
        return start_hook("shown", argv, stdin="", timeout=5, cwd=tmp_path).returncode

    (tmp_path / "plain").write_text("not a program")
    assert code(("definitely-not-a-program-xyz",)) == 127
    assert code((str(tmp_path / "plain"),)) == 126
    with pytest.raises(OSError, match="working directory"):
        start_hook("true", stdin="", timeout=5, cwd=tmp_path / "gone")


def test_output_that_is_not_text_does_not_stop_the_check(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook("printf '\\377\\376' >&2; exit 0"))
    assert check(plugin, run=True).hooks["PreToolUse:0"]["status"] == "ran"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_missing_node_script_is_unreachable_but_a_missing_dependency_is_not(
    tmp_path: Path,
) -> None:
    (tmp_path / "needs.js").write_text("require('definitely-not-installed-xyz')\n")
    assert reachability_row(f"node {tmp_path}/gone.js", tmp_path).result == FAILED
    assert reachability_row(f"node {tmp_path}/needs.js", tmp_path).result == PASSED


# --- plugins that are wrong in ways a parser does not expect


@pytest.mark.parametrize(
    ("hooks", "says"),
    [
        ({"PreToolUse": ["python3 nope.py"]}, "holds an entry that is not an object"),
        (_hook(5), "without `command` as text"),
        (_hook(["python3", "x.py"]), "without `command` as text"),
        (_hook("true", type=[]), "a `type` that is not text"),
        ("[" * 100_000, "too deep to read"),
        ('{"hooks": ' + "9" * 5000 + "}", "number too long"),
        (_hook(f"{ROOT}/a\0b"), "can't start"),
        (_hook(f"{ROOT}/" + "x" * 5000), "can't start"),
    ],
)
def test_a_hooks_file_nothing_can_load_is_a_problem(tmp_path: Path, hooks: Any, says: str) -> None:
    plugin = _plugin(tmp_path / "p", hooks)
    assert says in _messages(plugin)
    assert not check(plugin).ok


@pytest.mark.parametrize(
    ("field", "value", "says"),
    [
        ("hooks", 5, "is not a path or an object"),
        ("hooks", [5], "is not a path or an object"),
        ("skills", "./gone", "which does not exist"),
        ("commands", ["../../"], "which is outside the plugin"),
        ("agents", 5, "which is not a path"),
    ],
)
def test_a_manifest_path_that_leads_nowhere_is_a_problem(
    tmp_path: Path, field: str, value: Any, says: str
) -> None:
    plugin = _plugin(tmp_path / "p", manifest={"name": "p", field: value})
    assert says in _messages(plugin)
    assert not check(plugin).ok


@pytest.mark.parametrize(
    "block",
    [
        "date: 2024-13-45",
        "n: !!int foo",
        "n: 0b_",
        "name: !!bool foo",
        "name: !!timestamp foo",
        "name: " + "[" * 5000,
    ],
)
def test_frontmatter_no_parser_accepts_is_one_warning_on_that_file(
    tmp_path: Path, block: str
) -> None:
    with pytest.raises(FrontmatterError):
        split(f"---\n{block}\n---\n")
    plugin = _plugin(tmp_path / "p", _hook(f"{ROOT}/gone.sh"))
    (plugin / "skills" / "s").mkdir(parents=True)
    (plugin / "skills" / "s" / "SKILL.md").write_text(f"---\n{block}\n---\nbody\n")
    found = _messages(plugin, target="codex_cli")
    assert "skills/s/SKILL.md: has no `---` block of valid YAML" in found
    assert "gone.sh does not exist" in _messages(plugin), "the rest is still checked"


def test_frontmatter_may_be_empty_or_start_with_a_byte_order_mark() -> None:
    assert split("---\n---\nbody") == ({}, "body")
    assert split("\ufeff---\nname: x\n---\nbody") == ({"name": "x"}, "body")
    assert split("---\nname: x\n---") == ({"name": "x"}, "")


def test_aliases_cannot_multiply_the_text_that_is_counted() -> None:
    levels = "\n".join(
        f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 9)}]" if i else "a0: &a0 [x, x]"
        for i in range(9)
    )
    listed, _ = split_text(SKILL, f"---\n{levels}\ndescription: *a8\n---\nbody\n", "claude_code")
    assert listed == "- : body", "a list is no description, so the first line of the body is used"


def test_a_cursor_rule_with_an_unquoted_glob_is_not_always_on() -> None:
    text = "---\ndescription: d\nglobs: *.ts\nalwaysApply: false\n---\nrule text\n"
    assert split_text(RULE, text, "cursor") == ("d", "rule text\n")
    assert split_loosely("---\n: : :\n---\nx")[1] == "x"


def test_links_out_of_the_plugin_are_reported_and_not_read(tmp_path: Path) -> None:
    secret = tmp_path / "secret.md"
    secret.write_text("---\nname: s\ndescription: secret words here\n---\n" + "word " * 100)
    plugin = _plugin(tmp_path / "p")
    (plugin / "skills" / "s").mkdir(parents=True)
    (plugin / "skills" / "s" / "SKILL.md").symlink_to(secret)
    (plugin / "hooks").mkdir()
    (plugin / "hooks" / "hooks.json").symlink_to(secret)
    result = check(plugin)
    assert result.tokens is None
    found = _messages(plugin)
    assert "skills/s/SKILL.md: was not read: it is outside the plugin" in found
    assert found.count("hooks/hooks.json: can't be read: it is outside the plugin") == 1
    assert not result.ok


def test_a_link_loop_is_reported_not_raised(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook(f"{ROOT}/loop"), {"name": "p", "hooks": "./loop"})
    (plugin / "loop").symlink_to("loop")
    assert not check(plugin).ok
    with pytest.raises(ValueError, match="leads back to itself"):
        digest_path(plugin)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_pipe_in_the_plugin_does_not_block_a_run(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook("true && true"))
    os.mkfifo(plugin / "pipe")
    assert check(plugin, run=True).hooks["PreToolUse:0"]["status"] == "ran"


def test_what_a_plugin_names_cannot_fake_a_line(tmp_path: Path, capsys) -> None:
    event = "Stop\n  Result   0 problems\x1b[2K\ud800"
    plugin = _plugin(tmp_path / "p", {event: []})
    assert main(["check", str(plugin)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert [line for line in out.splitlines() if line.startswith("  Result")] == [
        "  Result   0 problems, 1 warning"
    ]
    assert printable("a\tb") == "a\\tb"


# --- what counts as part of the plugin


def test_only_a_skills_own_file_is_a_skill(tmp_path: Path) -> None:
    for name in ("skills/a", "skills/a/templates", "skills/a/node_modules/x"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
        (tmp_path / name / "SKILL.md").write_text(SKILL_TEXT)
    found = [p.path.parent.name for p in parts_of(tmp_path, "plugin", "claude_code")]
    assert found == ["a"]


def test_a_plugin_may_be_a_single_skill(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p")
    (plugin / "SKILL.md").write_text(SKILL_TEXT)
    assert [p.kind for p in parts_of(plugin, "plugin", "claude_code")] == [SKILL]


@pytest.mark.parametrize("folder", [".plugin", ".github/plugin"])
def test_every_copilot_manifest_location_means_copilot(tmp_path: Path, folder: str) -> None:
    (tmp_path / folder).mkdir(parents=True)
    (tmp_path / folder / "plugin.json").write_text('{"name": "p"}')
    assert targets_of(tmp_path) == ["copilot"]


def test_a_copilot_hook_needs_one_of_its_command_fields(tmp_path: Path) -> None:
    (tmp_path / "plugin.json").write_text('{"name": "p"}')
    hooks = {"preToolUse": [{"type": "command", "bash": "true"}, {"type": "command"}]}
    (tmp_path / "hooks.json").write_text(json.dumps({"version": 1, "hooks": hooks}))
    [finding] = check(tmp_path, target="copilot").findings
    assert "entry 2" in finding.message
    assert "`bash` or `powershell`" in finding.message


def test_a_broken_mcp_server_list_is_a_problem(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p")
    (plugin / ".mcp.json").write_text("{")
    assert ".mcp.json: is not valid JSON" in _messages(plugin)


@pytest.mark.parametrize(
    ("command", "files", "ok"),
    [
        (f"node {ROOT}/dist", ["dist/index.js"], True),
        (f"node {ROOT}/hooks/guard", ["hooks/guard.js"], True),
        (f"python3 {ROOT}/pkg", ["pkg/__main__.py"], True),
        (f"python3 {ROOT}/pkg", ["pkg/other.py"], False),
        (f"bash {ROOT}/hooks/guard", ["hooks/guard.js"], False),
        (f"sh {ROOT}/.git/g.sh", [".git/g.sh"], False),
    ],
)
def test_what_an_interpreter_accepts_besides_a_script(
    tmp_path: Path, command: str, files: list[str], ok: object
) -> None:
    plugin = _plugin(tmp_path / "p")
    for name in files:
        (plugin / name).parent.mkdir(parents=True, exist_ok=True)
        (plugin / name).write_text("")
    (plugin / "hooks").mkdir(exist_ok=True)
    (plugin / "hooks" / "hooks.json").write_text(json.dumps({"hooks": _hook(command)}))
    assert check(plugin).ok is ok


def test_marketplace_entries_that_name_nothing_are_problems(tmp_path: Path, capsys) -> None:
    _plugin(tmp_path / "plugins" / "good")
    (tmp_path / ".claude-plugin").mkdir()
    listing = tmp_path / ".claude-plugin" / "marketplace.json"
    entries = [
        {"name": "good", "source": "good"},
        {"name": "again", "source": "./plugins/good"},
        {"name": "none"},
        {"name": "number", "source": 5},
        "text",
    ]
    listing.write_text(json.dumps({"metadata": {"pluginRoot": "./plugins"}, "plugins": entries}))
    assert main(["check", str(tmp_path), "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert [c["name"] for c in doc["checked"]] == ["good"], "found through pluginRoot, and once"
    assert len(doc["marketplace"]) == 3

    listing.write_text(json.dumps({"plugins": [{"name": "bare", "source": "good"}]}))
    assert main(["check", str(tmp_path)]) == 1
    assert "does not start with ./" in capsys.readouterr().out


def test_a_single_file_is_checked_for_what_it_is(tmp_path: Path) -> None:
    (tmp_path / "SKILL.md").write_text("no frontmatter\n")
    result = check(tmp_path / "SKILL.md")
    assert (result.kind, len(result.findings)) == ("skill", 1)
    notes = tmp_path / "NOTES.md"
    notes.write_bytes(b"\xff\xfe\x00")
    assert not check(notes).ok
    agent = tmp_path / "a.md"
    agent.write_text("---\ndescription: d\n---\n")
    assert "no `name`" in _messages(agent, kind="subagent")


# --- reports


@pytest.fixture
def made(tmp_path: Path) -> tuple[Path, dict]:
    plugin = _plugin(tmp_path / "p", _hook(f"{ROOT}/gone.sh"))
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    return plugin, stmt


def _verify(stmt: Any, plugin: Path, *flags: str) -> int:
    path = plugin.parent / "report.json"
    path.write_text(json.dumps(stmt))
    return main(["verify", str(path), "--subject", str(plugin), *flags])


@pytest.mark.parametrize("keep_the_true_row", [False, True])
def test_calling_a_row_claimed_does_not_excuse_it(
    made: tuple[Path, dict], capsys, keep_the_true_row: object
) -> None:
    plugin, stmt = made
    rows = stmt["predicate"]["attributes"]
    if not keep_the_true_row:
        rows[:] = [r for r in rows if r["attribute"] != "reachability"]
    rows.append({"attribute": "reachability", "basis": "claimed", "result": "PASSED"})
    assert _verify(stmt, plugin, "--run-hooks") == 1
    said = "more than one `reachability` row" if keep_the_true_row else "but it can be recomputed"
    assert said in capsys.readouterr().out


@pytest.mark.parametrize("flags", [(), ("--run-hooks",)])
def test_leaving_out_the_rows_that_run_hooks_is_noticed(
    made: tuple[Path, dict], capsys, flags: tuple[str, ...]
) -> None:
    plugin, stmt = made
    rows = stmt["predicate"]["attributes"]
    rows[:] = [r for r in rows if r["attribute"] != "reachability"]
    assert _verify(stmt, plugin, *flags) == 1
    assert "reachability: the report leaves this row out" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("attribute", "change", "says"),
    [
        ("decision", {"reasoning": "all 500 cases passed"}, "another explanation"),
        ("conformance", {"conditions": {"eventsListComplete": False}}, "other conditions"),
    ],
)
def test_what_a_row_says_about_itself_is_compared_too(
    made: tuple[Path, dict], capsys, attribute: str, change: dict, says: str
) -> None:
    plugin, stmt = made
    next(r for r in stmt["predicate"]["attributes"] if r["attribute"] == attribute).update(change)
    assert _verify(stmt, plugin) == 1
    assert says in capsys.readouterr().out


def test_verify_says_what_the_report_claims_to_be_about(made: tuple[Path, dict], capsys) -> None:
    plugin, stmt = made
    assert _verify(stmt, plugin) == 0
    assert "p: plugin for claude_code, as the report says" in capsys.readouterr().out


def test_an_unknown_agent_is_not_a_plugin_without_hooks(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook("true"))
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude", n=1)
    [row] = [r for r in stmt["predicate"]["attributes"] if r["attribute"] == "reachability"]
    assert row["result"] == NOT_AVAILABLE
    assert "claude_code" in row["reasoning"], "it names the agents it does know"


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        "null",
        '{"predicate": []}',
        '{"predicate": null}',
        '{"predicate": {"producer": "x", "attributes": [5, {"attribute": "\\ud800"}]}}',
        "[" * 100_000,
    ],
)
def test_a_malformed_report_is_an_error_not_a_crash(tmp_path: Path, text: str) -> None:
    path = tmp_path / "r.json"
    path.write_text(text)
    assert main(["verify", str(path)]) in (1, 2)
    path.write_bytes(b"\xff\xfe")
    assert main(["verify", str(path)]) == 2


def test_a_git_folder_inside_the_plugin_is_part_of_its_digest(tmp_path: Path) -> None:
    """A hook can run a script kept there, so changing it must change what the report is about."""
    (tmp_path / "x" / ".git").mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    inner, own = tmp_path / "x" / ".git" / "g.py", tmp_path / ".git" / "HEAD"
    inner.write_text("a")
    own.write_text("a")
    first = digest_path(tmp_path)
    own.write_text("b")
    assert digest_path(tmp_path) == first
    inner.write_text("b")
    assert digest_path(tmp_path) != first


# --- input made to be slow, or to use up the memory


def test_a_few_lines_that_stand_for_billions_are_not_written_out(tmp_path: Path) -> None:
    """Ten levels of ten references each: a 500-byte file took 3 GB."""
    levels = [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 10)]
    fields = ["name", "description", "disable-model-invocation", "alwaysApply", "when_to_use"]
    block = "\n".join(["a0: &a0 x", *levels, *(f"{f}: *a9" for f in fields)])
    plugin = _plugin(tmp_path / "p", {})
    for name in ("skills/s/SKILL.md", "agents/a.md", "commands/c.md", "rules/r.mdc"):
        (plugin / name).parent.mkdir(parents=True, exist_ok=True)
        (plugin / name).write_text(f"---\n{block}\n---\nbody\n")
    started = time.perf_counter()
    for target in ("claude_code", "codex_cli", "copilot", "cursor"):
        check(plugin, target=target)
        produce_statement(subject=plugin, subject_kind="plugin", target=target, n=1)
    assert time.perf_counter() - started < 10


def test_a_file_full_of_hooks_or_of_yaml_is_read_in_seconds(tmp_path: Path) -> None:
    hooks = {"Stop": [{"hooks": [{"type": "command", "command": "true"}] * 10_000}]}
    plugin = _plugin(tmp_path / "p", hooks)
    (plugin / "skills" / "s").mkdir(parents=True)
    items = "- x\n" * 1_000_000
    (plugin / "skills" / "s" / "SKILL.md").write_text(f"---\nname: s\nl:\n{items}---\nbody\n")
    for i in range(20):  # each just short of the limit
        (plugin / "skills" / f"s{i}").mkdir()
        block = f"name: s{i}\ndescription: d\nl:\n" + "- x\n" * 4_900
        (plugin / "skills" / f"s{i}" / "SKILL.md").write_text(f"---\n{block}---\nbody\n")
    started = time.perf_counter()
    check(plugin)
    assert time.perf_counter() - started < 15


@pytest.mark.parametrize("word", ["NaN", "Infinity", "-Infinity"])
def test_a_number_only_python_reads_is_not_json(tmp_path: Path, word: str) -> None:
    plugin = _plugin(tmp_path / "p", _hook("true"))
    hooks = plugin / "hooks" / "hooks.json"
    hooks.write_text(
        hooks.read_text().replace('"command": "true"', f'"command": "", "timeout": {word}')
    )
    assert "is not valid JSON" in _messages(plugin)


def test_folders_too_deep_and_places_that_cannot_be_written_end_with_2(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path / "p", _hook("true"))
    produce = ["produce", "--subject", str(plugin), "--kind", "plugin", "--target", "cursor"]
    assert main([*produce, "--n", "1", "--out", str(tmp_path)]) == 2
    assert main(["efficacy", "--dry-run", str(tmp_path / "missing.md")]) == 2
    monkeypatch.chdir(plugin)
    for _ in range(1200):
        os.mkdir("d")
        os.chdir("d")
    os.chdir(plugin)
    assert main(["check", str(plugin)]) in (0, 2), "3.12 and later read it, earlier ones say so"
    assert "Traceback" not in capsys.readouterr().err
    subprocess.run(["rm", "-r", "d"], cwd=plugin, check=True)  # noqa: S607 -- pytest cannot


def test_a_file_with_the_name_of_our_own_scratch_folder_stops_nothing(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path / "p", _hook("cat > /dev/null"))
    (plugin / "_context_report_tmp").write_text("")
    assert check(plugin, run=True).hooks["PreToolUse:0"]["status"] == "ran"
