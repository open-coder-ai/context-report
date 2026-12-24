"""What the README shows is what the tool prints: its sample output went out of date twice."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from context_report import __version__
from context_report.cli import main
from context_report.produce.run import produce_statement

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "docs" / "figures"))
from example_plugin import write  # noqa: E402 -- the plugin the README, cover and picture show

RAW = "https://raw.githubusercontent.com/open-coder-ai/context-report/main/"


def test_the_sample_output_is_the_tools_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    write(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["check", "--run", "./my-plugin"]) == 1
    [shown] = re.findall(r"^```console\n\$ [^\n]*\n(.*?)^```", README, re.DOTALL | re.MULTILINE)
    assert shown.strip() == capsys.readouterr().out.strip()


def test_every_picture_and_file_it_names_is_in_the_repository() -> None:
    pictures = re.findall(rf'(?:src|srcset)="{re.escape(RAW)}([^"]+)"', README)
    assert len(pictures) >= 7
    linked = [t.split("#")[0] for t in re.findall(r"\]\((?!https?:|#)([^)]+)\)", README)]
    assert not [name for name in pictures + linked if not (ROOT / name).exists()]


def test_every_option_and_input_it_lists_exists(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", "--help"]) == 0
    offered = capsys.readouterr().out
    options = re.findall(r"^\| `(--[a-z]+)", README, re.MULTILINE)
    assert len(options) >= 5
    assert not [o for o in options if o not in offered]
    action = (ROOT / "action.yml").read_text(encoding="utf-8")
    for name in ("path", "target", "strict", "run"):
        assert re.search(rf"^\| `{name}` \|", README, re.MULTILINE)
        assert re.search(rf"^  {name}:$", action, re.MULTILINE)


@pytest.mark.parametrize("lie", [None, "result", "latency"])
def test_the_librarys_catalog_example_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lie: str | None
) -> None:
    """It once crashed on a plugin without hooks, and took the sender's own word for the times."""
    text = (ROOT / "docs" / "library.md").read_text(encoding="utf-8")
    code = "\n".join(re.findall(r"^```python\n(.*?)^```", text, re.DOTALL | re.MULTILINE)[:2])
    monkeypatch.chdir(tmp_path)
    plugin = write(tmp_path).rename(tmp_path / "clone")
    if lie != "latency":
        (plugin / "hooks" / "hooks.json").unlink()
    stmt = produce_statement(subject=plugin, subject_kind="plugin", target="claude_code", n=1)
    if lie == "result":
        stmt["predicate"]["attributes"][0]["result"] = "FAILED"
    Path("submission.json").write_text(json.dumps(stmt))
    if lie is None:
        exec(compile(code, "library.md", "exec"), {})  # noqa: S102 -- this repository's own docs
    else:
        with pytest.raises(SystemExit, match="rejected"):
            exec(compile(code, "library.md", "exec"), {})  # noqa: S102


def test_the_action_to_paste_is_a_released_version_named_by_its_commit() -> None:
    [(commit, version)] = re.findall(r"open-coder-ai/context-report@(\S+)  # v(\S+)", README)
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert f"## [{version}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


#: What the note on a stranger's code must still say, however it is worded.
_NOTE = (
    "Is it a stranger's code?",
    "where the code comes from",
    "throwaway place",
    "up to date",
)


def _note_lacks(readme: str) -> list[str]:
    """What is missing from the quoted block that follows the install command."""
    after = readme.partition("pip install context-report\n```\n")[2].lstrip("\n")
    lines = after.splitlines()
    quoted = lines[: next((i for i, ln in enumerate(lines) if not ln.startswith(">")), None)]
    said = " ".join(ln.lstrip("> ") for ln in quoted)
    return [point for point in _NOTE if point not in said]


def test_the_note_on_a_strangers_code_follows_the_install_command() -> None:
    assert _note_lacks(README) == []


@pytest.mark.parametrize("point", _NOTE)
def test_the_note_is_missed_when_a_point_goes(point: str) -> None:
    assert _note_lacks(README.replace(point, "")) == [point]


def test_the_security_policy_names_the_version_that_is_supported() -> None:
    minor = ".".join(__version__.split(".")[:2])
    policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert f"| {minor}.x (latest) | yes |" in policy
    assert re.findall(r"`(\d+\.\d+)\.x` release", policy) == [minor]
