"""What a marketplace entry says of a plugin: its own parts and hooks."""

from __future__ import annotations

import json
from pathlib import Path

from context_report.cli import main


def _market(root: Path, *entries: dict) -> Path:
    path = root / ".claude-plugin" / "marketplace.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"name": "m", "owner": {"name": "a"}, "plugins": list(entries)}))
    return root


def _skill(root: Path, name: str) -> None:
    path = root / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"---\nname: {name}\ndescription: Does the {name} thing\n---\nBody\n")


def _checked(root: Path, capsys) -> dict:
    main(["check", str(root), "--json"])
    return {c["name"]: c for c in json.loads(capsys.readouterr().out)["checked"]}


def test_two_plugins_of_one_folder_are_each_counted_with_their_own_skills(
    tmp_path: Path, capsys
) -> None:
    for name in ("alpha", "beta", "gamma"):
        _skill(tmp_path, name)
    one = {"name": "one", "source": "./", "strict": False, "skills": ["./skills/alpha"]}
    skills = ["./skills/beta", "./skills/gamma"]
    two = {"name": "two", "source": "./", "strict": False, "skills": skills}
    got = _checked(_market(tmp_path, one, two), capsys)
    assert set(got) == {"one", "two"}
    paths = {k: [p["path"] for p in v["tokens"]["largestAlwaysOn"]] for k, v in got.items()}
    assert paths["one"] == ["skills/alpha/SKILL.md"]
    assert sorted(paths["two"]) == ["skills/beta/SKILL.md", "skills/gamma/SKILL.md"]


def test_hooks_written_in_the_entry_are_checked(tmp_path: Path, capsys) -> None:
    (tmp_path / "p" / ".claude-plugin").mkdir(parents=True)
    (tmp_path / "p" / ".claude-plugin" / "plugin.json").write_text('{"name": "p"}')
    hook = [{"hooks": [{"type": "command", "command": "true"}]}]
    entry = {"name": "p", "source": "./p", "hooks": {"PreToolUze": hook, "Stop": hook}}
    got = _checked(_market(tmp_path, entry), capsys)["p"]
    [found] = got["findings"]
    assert (found["severity"], found["path"]) == ("problem", "../.claude-plugin/marketplace.json")
    assert "PreToolUze" in found["message"]
    assert len(got["hooks"]) == 2
