"""One hostile name in every place a plugin can put one, and every way out of the tool.

A CI runner obeys a line that starts with `::`, after spaces too, and `##[` anywhere in a line.
A new line of output that forgets `terminal.printable` fails here.
"""

from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path

import pytest

from context_report import impact, page
from context_report.check import check
from context_report.cli import main
from context_report.produce import cost
from context_report.terminal import as_json, lines, printable

EVIL = "::error::hi\n::error::hi\r\n   ::warning::hi\x1b[31m\u202e##[error]hi"
ORDERS = re.compile(r"^\s*::|##\[", re.MULTILINE)
UNSEEN = re.compile(r"[^\S\n ]|[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")

pytestmark = pytest.mark.skipif(os.name == "nt", reason="no file there can have such a name")


def _harmless(text: str) -> None:
    assert not ORDERS.search(text), ORDERS.findall(text)
    assert not UNSEEN.search(text), UNSEEN.findall(text)


def _command(event: str, command: str, **more: object) -> dict[str, object]:
    return {event: [{"hooks": [{"type": "command", "command": command, **more}]}]}


SAYS_IT = "cat said.txt >&2; exit 1"
#: Each puts the name in another place.
PLACES: dict[str, dict[str, str | bytes]] = {
    "a skill that is no text": {f"skills/{EVIL}/SKILL.md": b"\xff\xfe"},
    "a skill without a description": {f"skills/{EVIL}/SKILL.md": "---\nname: x\n---\n"},
    "a long skill": {f"skills/{EVIL}/SKILL.md": "---\ndescription: d\n---\n" + "word " * 6_000},
    "a skill that runs apart": {
        f"skills/{EVIL}/SKILL.md": "---\ndescription: d\ncontext: fork\n---\nword"
    },
    "what a skill says of itself": {
        "skills/s/SKILL.md": "---\n" + json.dumps({"name": EVIL, "description": EVIL}) + "\n---\nx"
    },
    "a command and an agent": {f"commands/{EVIL}.md": "x", f"agents/{EVIL}.md": "x"},
    "files beside a skill": {
        "skills/s/SKILL.md": "---\nname: s\ndescription: d\n---\nx",
        f"skills/s/{EVIL}.md": "word",
        f"skills/s/{EVIL}2.md": b"\xff\xfe",
    },
    "an event": {"hooks/hooks.json": json.dumps({"hooks": _command(EVIL, "true")})},
    "a command": {"hooks/hooks.json": json.dumps({"hooks": _command("SessionStart", EVIL)})},
    "a script": {
        "hooks/hooks.json": json.dumps({"hooks": _command("SessionStart", "python3", args=[EVIL])})
    },
    "a matcher": {
        "hooks/hooks.json": json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": EVIL, "hooks": [{"type": EVIL}]}]}}
        )
    },
    "what a hook says": {
        "hooks/hooks.json": json.dumps({"hooks": _command("SessionStart", SAYS_IT)}),
        "said.txt": EVIL,
    },
    "the manifest": {
        ".claude-plugin/plugin.json": json.dumps(
            {"name": EVIL, "skills": EVIL, "commands": [EVIL], "hooks": EVIL, EVIL: EVIL}
        )
    },
    "MCP servers": {".mcp.json": json.dumps({"mcpServers": {EVIL: {}}})},
}


def _plugin(root: Path, files: dict[str, str | bytes]) -> Path:
    for name, body in {".claude-plugin/plugin.json": '{"name": "p"}', **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body if isinstance(body, bytes) else body.encode())
    return root


@pytest.fixture(params=PLACES)
def plugin(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    return _plugin(tmp_path / f"{EVIL}plugin", PLACES[request.param])


LIMITS = ("--max-skill", "1", "--max-session", "0")


def test_as_text(plugin: Path, capsys, monkeypatch) -> None:
    for args in ((), ("--run",), LIMITS, ("--run", *LIMITS), ("--target", "cursor", *LIMITS)):
        assert main(["check", *args, str(plugin)]) in {0, 1}
        out, err = capsys.readouterr()
        _harmless(out + "\n" + err)
        assert "hi" in out, "it is shown, not swallowed"
    monkeypatch.setattr(cost, "MAX_LOADED_BYTES", 3)
    main(["check", *LIMITS, str(plugin)])
    _harmless(capsys.readouterr().out)


def test_as_json(plugin: Path, capsys) -> None:
    main(["check", "--json", "--run", *LIMITS, str(plugin)])
    out = capsys.readouterr().out
    _harmless(out)
    [one] = json.loads(out)["checked"]
    assert one["name"] == plugin.name, "a script gets the name as it is"


def test_as_a_page(plugin: Path) -> None:
    found = check(plugin, run=True, limits=impact.Limits(skill=1, session=0))
    shown = page.render([found], [], ran=True)
    _harmless(shown)
    _harmless(html.unescape(re.sub(r"<[^>]*>", "", shown)))


def test_in_an_action(plugin: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
        monkeypatch.setenv(name, str(tmp_path / name))
    main(["check", "--github", "--run", *LIMITS, str(plugin)])
    out = capsys.readouterr().out
    first, *said = out.split("\n")
    token = first.removeprefix("::stop-commands::")
    end = said.index(f"::{token}::")
    _harmless("\n".join(said[:end]))
    for order in filter(None, said[end + 1 :]):
        kind, _, rest = order.partition("title=context-report::")
        assert re.fullmatch(r"::(error|warning) (file=[^:,]+,)?", kind), order
        _harmless(rest)
    _harmless(html.unescape((tmp_path / "GITHUB_STEP_SUMMARY").read_text()))
    assert re.fullmatch(r"problems=\d+\nwarnings=\d+\n", (tmp_path / "GITHUB_OUTPUT").read_text())


def test_as_an_error_and_as_a_report(tmp_path: Path, capsys) -> None:
    for args in (
        ["check", str(tmp_path / EVIL)],
        ["check", "--env", EVIL, str(tmp_path)],
        ["verify", str(tmp_path / EVIL)],
        ["produce", "--subject", str(tmp_path / EVIL), "--kind", "plugin", "--target", "cursor"],
    ):
        assert main(args) == 2
        out, err = capsys.readouterr()
        _harmless(out + "\n" + err)
    files = PLACES["files beside a skill"]
    plugin = _plugin(tmp_path / f"{EVIL}plugin", files)
    asked = ["--subject", str(plugin), "--kind", "plugin", "--target", "claude_code", "--n", "1"]
    assert main(["produce", *asked]) == 0
    report = capsys.readouterr().out
    _harmless(report)
    stmt = json.loads(report)
    stmt["predicate"]["attributes"][0]["attribute"] = EVIL
    stmt["subject"][0]["name"] = EVIL
    for text in (report, json.dumps(stmt)):
        (tmp_path / "report.json").write_text(text)
        for form in ([], ["--json"]):
            main(["verify", str(tmp_path / "report.json"), "--subject", str(plugin), *form])
            _harmless(capsys.readouterr().out)


def test_a_marketplace(tmp_path: Path, capsys) -> None:
    listed = {"name": EVIL, "plugins": [{"name": EVIL, "source": f"./{EVIL}"}, {"name": EVIL}]}
    _plugin(tmp_path, {".claude-plugin/marketplace.json": json.dumps(listed)})
    (tmp_path / ".claude-plugin" / "plugin.json").unlink()
    for form in ([], ["--json"]):
        assert main(["check", *form, str(tmp_path)]) == 1
        _harmless(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("a::b", "a::b"),
        ("::x", "\\x3a:x"),
        ("  ::x", "  \\x3a:x"),
        ("a\n::x", "a\\n::x"),
        ("a##[b", "a#\\x23[b"),
        ("## [b", "## [b"),
        ("caf\u00e9 \u4e2d", "caf\u00e9 \u4e2d"),
    ],
)
def test_the_one_function(raw: str, shown: str) -> None:
    assert printable(raw) == shown
    assert printable(shown) == shown, "a line may go through it twice"


def test_lines_stay_lines_and_json_stays_the_same() -> None:
    assert lines(["a\nb", "::c"]) == "a\\nb\n\\x3a:c"
    assert json.loads(as_json({EVIL: [EVIL]})) == {EVIL: [EVIL]}
