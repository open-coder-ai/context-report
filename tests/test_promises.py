"""What the README and SECURITY.md promise about what leaves the machine."""

import json
import re
import socket
from pathlib import Path

import pytest

from context_report.cli import main


def _plugin(root: Path) -> Path:
    """A plugin with a manifest, a skill and one hook."""
    hook = {"hooks": [{"type": "command", "command": "true"}]}
    files = {
        ".claude-plugin/plugin.json": json.dumps({"name": "p", "version": "1.0.0"}),
        "hooks/hooks.json": json.dumps({"hooks": {"SessionStart": [hook]}}),
        "skills/s/SKILL.md": "---\nname: s\ndescription: Does s.\n---\nSee https://example.com.\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_check_produce_and_verify_send_nothing_anywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """README: "Does my code leave my machine? Not through `check`, `produce` or `verify`"."""
    reached: list[object] = []

    def refuse(*args: object, **_: object) -> None:
        reached.append(args[:2])
        raise OSError("this test lets nothing out")

    # Every way Python's own library opens a connection or looks a name up passes one of these.
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, refuse)
    for name in ("getaddrinfo", "gethostbyname", "create_connection"):
        monkeypatch.setattr(socket, name, refuse)

    plugin = _plugin(tmp_path / "p")
    report, page = tmp_path / "report.json", tmp_path / "report.html"
    checking = ["check", str(plugin), "--html", str(page)]
    made = ["produce", "--subject", str(plugin), "--kind", "plugin", "--target", "claude_code"]
    checked = ["verify", str(report), "--subject", str(plugin)]
    for words in (
        checking,
        [*checking, "--run"],
        [*made, "--n", "1", "--out", str(report)],
        checked,
        [*checked, "--run-hooks"],
    ):
        main(words)
        assert reached == [], words
    assert page.is_file() and report.is_file(), capsys.readouterr().err


# What makes a browser run or fetch something while it shows a page. A plain link does neither.
LOADS = re.compile(
    r"<(?:script|link|iframe|frame|object|embed|base|form)\b|@import|url\(\s*['\"]?(?!data:|#)"
    r"|<meta[^>]+http-equiv=['\"]?refresh|\s(?:src|srcset|action|poster)\s*=\s*['\"]?(?!data:)"
    r"|\son[a-z]+\s*=",
    re.IGNORECASE,
)


def test_the_page_loads_nothing_and_tells_the_browser_to_load_nothing(tmp_path: Path) -> None:
    """README: "writes one file that loads nothing from the internet"."""
    plugin = _plugin(tmp_path / "p")
    (plugin / "skills" / "s" / "SKILL.md").write_text(
        '<script src="https://example.com/a.js"></script>\n![x](https://example.com/a.png)\n',
        encoding="utf-8",
    )
    out = tmp_path / "report.html"
    main(["check", str(plugin), "--run", "--html", str(out)])
    page = out.read_text(encoding="utf-8")
    assert LOADS.findall(page) == []
    assert (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">" in page
    )


def _held(top: Path) -> dict[str, bytes]:
    """Every file under top with its bytes, and every folder."""
    return {
        p.relative_to(top).as_posix(): p.read_bytes() if p.is_file() else b""
        for p in top.rglob("*")
    }


def test_check_without_run_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """README: "Without it, `check` only reads files"."""
    plugin = _plugin(tmp_path / "p")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    before = _held(tmp_path)
    assert main(["check", str(plugin)]) == 0
    assert main(["check", str(plugin), "--json"]) == 0
    assert _held(tmp_path) == before


PACKAGE = Path(__file__).resolve().parents[1] / "plugins" / "context-report"


def _said(path: str) -> str:
    """A text of the package with its lines joined, so that a sentence is found however it wraps."""
    return " ".join((PACKAGE / path).read_text(encoding="utf-8").split())


def test_the_skill_asks_before_it_installs_or_starts_a_hook() -> None:
    """README: "Your session tells you what was found, asks before any hook is started"."""
    skill = _said("skills/check-plugin/SKILL.md")
    assert "Ask before its hooks are started" in skill
    assert "Only after a clear yes, start a new checker" in skill
    assert "If it is missing or older, ask before you install it" in skill
    assert "ask before you run" in _said("skills/plugin-report/SKILL.md")


@pytest.mark.parametrize(
    "path",
    [
        "agents/checker.md",
        "copilot/agents/context-report-checker.agent.md",
        "cursor/agents/context-report-checker.md",
    ],
)
def test_the_checker_is_told_to_change_nothing(path: str) -> None:
    """README: the checker "changes nothing"."""
    assert "You never change a file, install anything, or fix what you find." in _said(path)
