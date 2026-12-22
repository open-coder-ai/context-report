"""Small plugins judged by the vendors' own words, so that code and test cannot share a mistake.

`fixtures/vendor/cases.json` names, for each, the page or validator it comes from, and quotes it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from context_report.check import check
from context_report.cli import main
from context_report.locate import targets_of
from context_report.produce.discover import discover_hooks

DOC = json.loads(
    (Path(__file__).parent / "fixtures" / "vendor" / "cases.json").read_text(encoding="utf-8")
)
CASES = {c["id"]: c for c in DOC["cases"]}
MARKETS = {m["id"]: m for m in DOC["marketplaces"]}
#: `claude plugin validate` reads what our rules must agree with; its verdicts are in the cases.
VALIDATED = [i for i, c in CASES.items() if "claude_validate" in c]


def _write(root: Path, files: dict[str, Any]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return root


@pytest.mark.parametrize("ident", CASES)
def test_the_check_says_what_the_vendor_says(tmp_path: Path, ident: str) -> None:
    case = CASES[ident]
    plugin = _write(tmp_path / "p", case["files"])
    expect = case["expect"]
    found = check(plugin, target=case["agent"]).findings
    told = [(f.severity, f.message) for f in found]
    for severity in ("problem", "warning"):
        if severity in expect:
            assert any(s == severity and expect[severity] in m for s, m in told), told
    if expect.get("clean"):
        assert told == []
    if "hooks" in expect:
        assert [h.hook_id for h in discover_hooks(plugin, case["agent"])] == expect["hooks"]
    if "targets" in expect:
        assert targets_of(plugin) == expect["targets"]


@pytest.mark.parametrize("ident", VALIDATED)
def test_we_refuse_what_claude_codes_own_validator_refuses(tmp_path: Path, ident: str) -> None:
    case = CASES[ident]
    ours = check(_write(tmp_path / "p", case["files"]), target="claude_code")
    if case["claude_validate"] == "error":
        assert not ours.ok


@pytest.mark.skipif(shutil.which("claude") is None, reason="needs Claude Code installed")
@pytest.mark.parametrize("ident", VALIDATED)
def test_the_recorded_verdicts_are_still_claude_codes(tmp_path: Path, ident: str) -> None:
    """Reads files only: no login, no model. A failure means the recording is out of date."""
    plugin = _write(tmp_path / "p", CASES[ident]["files"])
    # A README, or the validator also fails for what its plugin directory asks of a submission.
    result = subprocess.run(  # noqa: S603 -- fixed argv, no shell, test-only
        ["claude", "plugin", "validate", str(plugin)],  # noqa: S607
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (result.returncode == 0) == (CASES[ident]["claude_validate"] == "ok"), result.stdout


@pytest.mark.parametrize("ident", MARKETS)
def test_each_vendors_marketplace_is_found(tmp_path: Path, capsys, ident: str) -> None:
    market = MARKETS[ident]
    folder = "p" if market["entry"] == "p" else "plugins/p"
    _write(
        tmp_path,
        {
            market["listing"]: {"name": "m", "plugins": [{"name": "p", "source": market["entry"]}]},
            f"{folder}/{market['manifest']}": {"description": "a manifest without a name"},
        },
    )
    assert main(["check", str(tmp_path)]) == 1, "the plugin it lists is broken, so it was read"
    assert "has no `name`" in capsys.readouterr().out
    if "refused" in market:
        listing = {"name": "m", "plugins": [{"name": "p", "source": market["refused"]}]}
        _write(tmp_path, {market["listing"]: listing})
        assert main(["check", str(tmp_path)]) == 1
        assert "does not start with ./" in capsys.readouterr().out


def test_every_marketplace_in_a_repository_is_read(tmp_path: Path, capsys) -> None:
    """A repository for two agents passed while the second one's broken plugin was never opened."""
    listed = {"name": "m", "plugins": [{"name": "good", "source": "./good"}]}
    _write(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": listed,
            ".cursor-plugin/marketplace.json": {
                "name": "m",
                "plugins": [
                    {"name": "bad", "source": "bad"},
                    {"name": "far", "source": {"source": "github", "repo": "o/r", "path": "x"}},
                ],
            },
            "good/.claude-plugin/plugin.json": {"name": "good"},
            "bad/.cursor-plugin/plugin.json": {"name": "bad"},
            "bad/hooks/hooks.json": "{ not json",
        },
    )
    assert main(["check", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "good: plugin for claude_code" in out
    assert "bad: plugin for cursor" in out


def test_a_marketplace_does_not_hide_the_folder_it_is_in(tmp_path: Path, capsys) -> None:
    _write(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": {
                "name": "m",
                "plugins": [{"name": "good", "source": "./good"}],
            },
            "good/.claude-plugin/plugin.json": {"name": "good"},
            "hooks/hooks.json": "{ not json",
        },
    )
    assert main(["check", str(tmp_path)]) == 1
    assert "hooks/hooks.json: is not valid JSON" in capsys.readouterr().out


def test_a_plugin_known_only_from_its_marketplace_entry_needs_no_manifest(
    tmp_path: Path, capsys
) -> None:
    _write(
        tmp_path,
        {
            ".cursor-plugin/marketplace.json": {
                "name": "m",
                "plugins": [{"name": "p", "source": "p"}],
            },
            "p/skills/s/SKILL.md": "---\nname: s\ndescription: Does it.\n---\nx\n",
        },
    )
    assert main(["check", str(tmp_path)]) == 0
    assert "p: plugin for cursor" in capsys.readouterr().out
