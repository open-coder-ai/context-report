"""The weekly comparison with the vendors' own lists: what it says, and when."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("vendor_watch", ROOT / "tools" / "vendor_watch.py")
assert _SPEC
assert _SPEC.loader
watch = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(watch)

AGENTS = {
    p.stem: json.loads(p.read_text(encoding="utf-8"))
    for p in watch.AGENTS.glob("*.json")
    if p.stem != "about"
}


def _page(agent: dict, source: dict, *, without: str = "", new: str = "") -> str:
    """A page whose list is exactly the recorded one, in the vendor's own layout."""
    rules = agent["rules"]
    listed = (
        rules["events"]["names"] if source["is"] == "events" else rules["matchers"][source["is"]]
    )
    names = [n for n in listed if n not in source.get("ours_only", ()) and n != without]
    names += [new] if new else []
    if "line" in source:
        lines = "\n".join(f"{source['line']}{n}` - Does it" for n in names)
        return f"{source['under']}\n\n{lines}\n\n## Next\n\n{source['line']}other` - Not one\n"
    second = "`{}`" if source.get("columns", 1) > 1 else "`x` in words"
    rows = "\n".join(f"| `{n}` | {second.format(n)} |" for n in names)
    return f"{source['table']} |\n| --- | --- |\n{rows}\n\n| Other |\n| `no` |\n"


def _save(folder: Path, change: dict[str, dict[str, str]] | None = None) -> Path:
    for name, agent in AGENTS.items():
        for i, source in enumerate(agent["watch"]):
            how = (change or {}).get(f"{name}-{i}", {})
            (folder / f"{name}-{i}.md").write_text(_page(agent, source, **how), encoding="utf-8")
    return folder


def test_every_agent_is_watched() -> None:
    assert all(any(s["is"] == "events" for s in a["watch"]) for a in AGENTS.values())
    assert all(s["url"].startswith("https://") for a in AGENTS.values() for s in a["watch"])
    assert all("why" in s for a in AGENTS.values() for s in a["watch"] if "ours_only" in s)


def test_the_same_lists_say_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert watch.main([str(_save(tmp_path))]) == 0
    assert "lists are as recorded" in capsys.readouterr().out


def test_a_new_name_and_a_lost_one_are_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    change = {"claude_code-0": {"new": "PreLunch"}, "cursor-0": {"without": "stop"}}
    assert watch.main([str(_save(tmp_path, change))]) == 1
    said = capsys.readouterr().out.splitlines()
    assert len(said) == 2
    assert "claude_code: `PreLunch` is new among the events" in said[0]
    assert "cursor: `stop` is no longer among the events" in said[1]


def test_a_page_that_moved_or_changed_its_layout_is_not_silence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save(tmp_path)
    (tmp_path / "claude_code-1.md").write_text("# Moved")
    (tmp_path / "codex_cli-0.md").unlink()
    assert watch.main([str(tmp_path)]) == 1
    said = capsys.readouterr().out
    assert "claude_code: the list of tools was not found" in said
    assert "codex_cli: https://learn.chatgpt.com/docs/hooks.md could not be read" in said


@pytest.mark.parametrize("name", ["Browser2", "web-browse", "Browser"])
def test_a_new_name_is_seen_however_it_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    page = _save(tmp_path) / "claude_code-1.md"
    text = page.read_text(encoding="utf-8")
    for row in (f"| `{name}` | Browses |", f"| {name} | Browses |"):
        page.write_text(
            text.replace("| --- | --- |\n", f"| --- | --- |\n{row}\n", 1), encoding="utf-8"
        )
        assert watch.main([str(tmp_path)]) == 1
        assert f"claude_code: `{name}` is new among the tools" in capsys.readouterr().out
