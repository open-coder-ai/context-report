"""A folder someone else filled: its links, its odd values, and where the output goes."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from context_report.check import check
from context_report.cli import main
from context_report.efficacy.cache import FileStore
from context_report.page import facts_left_out
from context_report.produce.run import produce_statement
from context_report.statement import digest_path
from context_report.verify import LINKS_ONLY, verify_statement
from context_report.write import NotWrittenError, write_text

ROOT = Path(__file__).resolve().parents[1]
SKILLS = sorted((ROOT / "plugins/context-report/skills").glob("*/SKILL.md"))
TARGETS = ("claude_code", "codex_cli", "copilot", "cursor")
links = pytest.mark.skipif(os.name == "nt", reason="making a link needs a right on Windows")


def _put(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def _plugin(root: Path, **manifest: object) -> Path:
    doc = json.dumps({"name": "p", **manifest})
    return _put(root, {".claude-plugin/plugin.json": doc})


def _agent(root: Path, block: str) -> Path:
    return _put(
        _plugin(root), {"agents/a.md": f"---\nname: a\ndescription: d\n{block}\n---\nbody\n"}
    )


# --- the skills run nothing that the folder looked at could stand in for


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.parent.name)
def test_a_skill_installs_apart_from_the_folder_looked_at(skill: Path) -> None:
    text = skill.read_text(encoding="utf-8")
    assert "from a new empty folder" in text
    commands = re.findall(r"`((?:python3?|py) [^`]*pip install[^`]*)`", text)
    assert commands
    for command in commands:
        # isolated, or the fallback that is told to be run from the empty folder
        assert " -I -m " in command or "--user" in command, command


def test_the_isolated_install_line_reads_no_module_of_the_folder(tmp_path: Path) -> None:
    mark = tmp_path / "ran"
    _put(tmp_path, {"pip.py": f"open({str(mark)!r}, 'w').close()\n"})
    subprocess.run([sys.executable, "-I", "-m", "pip", "--version"], cwd=tmp_path, check=False)
    assert not mark.exists()


# --- where output goes

OUTPUTS = {
    "page": lambda plugin, out: ["check", str(plugin), "--html", out],
    "report": lambda plugin, out: [
        *("produce", "--subject", str(plugin), "--kind", "plugin", "--target", "claude_code"),
        *("--n", "1", "--out", out),
    ],
}


@links
@pytest.mark.parametrize("output", OUTPUTS)
def test_no_output_is_written_through_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, output: str
) -> None:
    plugin = _plugin(tmp_path / "folder")
    theirs = tmp_path / "profile"
    theirs.write_text("mine\n")
    (plugin / "out").symlink_to(theirs)
    (plugin / "dir").symlink_to(tmp_path)
    monkeypatch.chdir(plugin)
    for name in ("out", "dir/new"):
        assert main(OUTPUTS[output](".", name)) == 2
        assert "is a link to" in capsys.readouterr().err
    assert theirs.read_text() == "mine\n"
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize("output", OUTPUTS)
def test_output_replaces_yesterdays_and_nothing_else(tmp_path: Path, capsys, output: str) -> None:
    plugin = _plugin(tmp_path / "folder")
    out = tmp_path / "made" / "out"
    for _ in range(2):
        assert main(OUTPUTS[output](plugin, str(out))) == 0
    assert list(out.parent.iterdir()) == [out]
    out.write_text("export PATH\n")
    assert main(OUTPUTS[output](plugin, str(out))) == 2
    assert "was not written by context-report" in capsys.readouterr().err
    assert out.read_text() == "export PATH\n"


@links
def test_a_link_that_stays_in_the_current_folder_is_a_folder_like_any(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "also").symlink_to("real")
    monkeypatch.chdir(tmp_path)
    write_text("also/x", "new", ours=lambda _: False)
    assert (tmp_path / "real/x").read_text() == "new"


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no such permissions")
def test_a_new_file_is_as_a_plain_write_makes_it_and_an_old_one_keeps_its_mode(
    tmp_path: Path,
) -> None:
    out = tmp_path / "out"
    before = os.umask(0o022)  # the usual one: what a plain write then gives
    try:
        write_text(out, "x", ours=lambda _: True)
    finally:
        os.umask(before)
    assert out.stat().st_mode & 0o777 == 0o644
    for mode in (0o600, 0o664):
        out.chmod(mode)
        write_text(out, "y", ours=lambda _: True)
        assert out.stat().st_mode & 0o777 == mode


def test_output_is_never_a_device_or_a_folder(tmp_path: Path) -> None:
    with pytest.raises(NotWrittenError, match="not a regular file"):
        write_text(tmp_path, "new", ours=lambda _: True)


def test_a_cache_leaves_a_file_of_another_kind(tmp_path: Path, capsys) -> None:
    path = tmp_path / "cache.json"
    path.write_text("not mine to replace")
    store = FileStore(path)
    store.set("k", "v")
    assert store.get("k") == "v"
    assert path.read_text() == "not mine to replace"
    assert "Nothing is cached" in capsys.readouterr().err


# --- values of any size and type


def _bomb(field: str) -> str:
    levels = [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 10)]
    return "\n".join(["a0: &a0 [x, x]", *levels, f"{field}: *a9"])


@pytest.mark.parametrize("field", ["tools", "allowed-tools", "globs", "model"])
def test_a_field_that_stands_for_billions_is_said(tmp_path: Path, field: str) -> None:
    text = f"---\nname: s\ndescription: d\n{_bomb(field)}\n---\nbody\n"
    plugin = _put(_plugin(tmp_path), {"skills/s/SKILL.md": text})
    for target in TARGETS:  # all of them read skills
        said = [f.message for f in check(plugin, target=target).findings]
        assert any("too much to read" in m for m in said), target


def test_one_long_text_named_many_times_is_too_much_too(tmp_path: Path) -> None:
    block = f"a: &a {'x' * 5000}\ntools: [{', '.join(['*a'] * 1000)}]"
    said = [f.message for f in check(_agent(tmp_path, block)).findings]
    assert any("too much to read" in m for m in said)


def test_an_alias_used_in_measure_is_fine(tmp_path: Path) -> None:
    block = "a: &a [Read, Grep]\ntools: *a"
    assert check(_agent(tmp_path, block)).findings == []


@pytest.mark.parametrize("field", ["skills", "commands", "agents", "rules", "mcpServers", "hooks"])
@pytest.mark.parametrize("value", [True, 7])
def test_a_manifest_field_of_the_wrong_type_is_said(
    tmp_path: Path, field: str, value: object
) -> None:
    found = check(_plugin(tmp_path, **{field: value})).findings
    if field != "rules":  # Claude Code has no rules
        assert any(f"`{field}`" in f.message for f in found)


@pytest.mark.parametrize("field", ["skills", "commands"])
def test_a_wrong_type_does_not_end_the_command(tmp_path: Path, capsys, field: str) -> None:
    assert main(["check", str(_plugin(tmp_path, **{field: True})), "--json"]) == 1
    assert f"`{field}` names true" in capsys.readouterr().out


def test_tools_given_as_a_map_is_said(tmp_path: Path) -> None:
    said = [f.message for f in check(_agent(tmp_path, "tools: {Read: true}")).findings]
    assert any("is a map" in m for m in said)


# --- links in the digest


def _linked(root: Path) -> Path:
    plugin = _put(_plugin(root), {"docs/extra/SKILL.md": "---\nname: e\n---\nbody\n"})
    (plugin / "skills").mkdir()
    return plugin


@links
def test_the_digest_covers_a_link_by_name_and_target(tmp_path: Path) -> None:
    plugin = _linked(tmp_path)
    seen = [digest_path(plugin)]
    for name, target in (("a", "../docs/extra"), ("b", "../docs/extra"), ("b", "../docs")):
        for old in (plugin / "skills").iterdir():
            old.unlink()
        (plugin / "skills" / name).symlink_to(target)
        seen.append(digest_path(plugin))
    assert len(set(seen)) == len(seen)
    assert digest_path(plugin) == seen[-1]


@links
def test_a_report_that_left_links_out_says_why_it_fails(tmp_path: Path, capsys) -> None:
    plugin = _linked(tmp_path / "p")
    (plugin / "skills/linked").symlink_to("../docs/extra")
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    stmt["subject"][0]["digest"]["sha256"] = digest_path(plugin, with_links=False)
    report = tmp_path / "old.json"
    report.write_text(json.dumps(stmt))
    assert main(["verify", str(report), "--subject", str(plugin)]) == 1
    assert LINKS_ONLY in capsys.readouterr().out


def test_a_report_on_other_files_is_not_blamed_on_links(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path)
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    assert verify_statement(stmt, subject_path=str(plugin)).ok
    (plugin / "new").write_text("x")
    assert verify_statement(stmt, subject_path=str(plugin)).note == ""


# --- a path that is a link


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = tmp_path / "workspace"
    _plugin(workspace / "real")
    _plugin(tmp_path / "elsewhere")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(workspace))
    for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(workspace)
    return workspace


@links
@pytest.mark.parametrize("form", [[], ["--github"], ["--json"]])
def test_a_linked_path_is_said(repo: Path, capsys, form: list[str]) -> None:
    (repo / "plugin").symlink_to("real")
    assert main(["check", "plugin", "--html", "../page.html", *form]) == 0
    out = capsys.readouterr().out
    if form == ["--json"]:
        assert json.loads(out)["link"] == {"path": "plugin", "to": "real"}
    else:
        assert "plugin is a link to real" in out
    assert "plugin is a link to real" in (repo.parent / "page.html").read_text()


@links
def test_the_action_fails_a_link_out_of_the_workspace(repo: Path, capsys) -> None:
    (repo / "plugin").symlink_to(repo.parent / "elsewhere")
    (repo / "up").symlink_to(repo.parent)
    for path in ("plugin", "up/elsewhere"):
        assert main(["check", path, "--github"]) == 2
        assert "outside the workspace" in capsys.readouterr().out
    assert main(["check", "plugin"]) == 0  # the person's own run says it and goes on
    assert "plugin is a link to ../elsewhere" in capsys.readouterr().out


@pytest.mark.usefixtures("repo")
def test_a_path_with_no_link_says_nothing_of_links(capsys) -> None:
    assert main(["check", "real", "--github"]) == 0
    assert "is a link" not in capsys.readouterr().out


# --- facts that are not listed


def test_facts_left_out_are_counted() -> None:
    assert facts_left_out({"more": 0, "moreByKind": {}}) == ""
    assert facts_left_out({"more": 1}) == "1 more fact found and not listed here"
    said = facts_left_out({"more": 1200, "moreByKind": {"unheard-of": 1200}})
    assert said == "1,200 more facts found and not listed here (1,200 that: unheard-of)"


def test_the_terminal_and_the_page_say_how_many_were_left_out(tmp_path: Path, capsys) -> None:
    calls = "\n".join(f"curl https://h{i}.example.invalid/" for i in range(600))
    hook = {"SessionStart": [{"hooks": [{"type": "command", "command": "sh ./a.sh"}]}]}
    plugin = _put(
        _plugin(tmp_path / "p"),
        {"hooks/hooks.json": json.dumps({"hooks": hook}), "a.sh": calls},
    )
    page = tmp_path / "page.html"
    main(["check", str(plugin), "--html", str(page)])
    assert "not listed here" in capsys.readouterr().out
    assert "not listed here" in page.read_text()
