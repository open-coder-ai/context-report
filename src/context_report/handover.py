"""`context-report handover|order|answer|result`: what an agent and its checker hand each other.

A message between two agents may be read by a filter at a person's workplace, and the plugin's
folder or a finding may hold a word it refuses. So the request and what was found stand in files of
a folder this command made, and a message holds only a fixed sentence and that folder. The files
hide nothing: the agents read them. They lie in the temporary folder, where an agent's file tool
asks before it reads, so the agents reach them through this command, which opens nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import stat
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from context_report.produce import discover
from context_report.produce.findings import PROBLEM
from context_report.produce.paths import MAX_BYTES, inside
from context_report.terminal import as_json, printable
from context_report.write import json_that, starts_with, write_text

ORDER = "order.md"
ANSWER = "answer.json"
FINDINGS = "findings.json"
_FIRST = "# Context-report order\n"
_PREFIX = "context-report-"

#: An earlier answer in the same folder, which a new one may replace.
_is_answer = json_that(lambda doc: isinstance(doc, dict) and "remarks" in doc)
_is_findings = json_that(lambda doc: isinstance(doc, dict) and "checked" in doc)

#: What a remark may be about.
FIELDS = ("does", "fix", "planted", "earlier", "error", "note")
_MARK_LINE = re.compile(r"^(F_[0-9a-f]{8}) note: YOUR REMARKS$", re.MULTILINE)
_PLUGIN_LINE = re.compile(r"^Plugin: (.+)$", re.MULTILINE)
#: What of an entry of `check --json` is printed back; the list of what a plugin can do is long.
_KEPT = ("name", "folder", "kind", "target", "ok", "findings", "hooks", "tokens")
_SHOWN_LINE = 300


def add_handover_parsers(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "handover",
        help="for the check-plugin skill: write what a checker is to do, print the lines that send "
        "it there",
    )
    p.add_argument("plugin", help="the plugin's folder")
    p.add_argument("--agents", action="append", choices=discover.targets(), help="default: all")
    p.add_argument("--start-hooks", action="store_true", help="the person agreed to it")
    p.add_argument("--command", dest="tool", default="context-report", help="how to run the tool")
    p.add_argument(
        "--fixed-since",
        metavar="FOLDER|FILE",
        help="the findings someone has worked on: an earlier check's folder, or a file",
    )
    p.add_argument(
        "--instructions", metavar="FILE", help="the checker's own text, for an agent without it"
    )

    a = subparsers.add_parser(
        "answer", help="for the checker: save its remarks, read from standard input"
    )
    a.add_argument("folder", help="the folder that holds the order")

    for name, what in (
        ("order", "for the checker: print its order"),
        ("result", "print the answer"),
    ):
        r = subparsers.add_parser(name, help=what)
        r.add_argument("folder", help="a folder that `handover` made")


def _named(path: str | Path) -> str:
    """The full path, refused when it could add a line of its own to the order."""
    full = str(Path(path).resolve())
    if printable(full) != full:
        raise OSError(f"{full} has a character in it that cannot be shown")
    return full


def _own_file(path: Path) -> str | None:
    """The text of a plain file, never of a link or anything else under that name."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        return path.read_text(encoding="utf-8", errors="replace")  # CRLF read as LF
    except (OSError, ValueError):
        return None


def _made_here(given: str) -> Path | None:
    """The folder, when `handover` made it: directly in the temporary folder, no link on the way,
    this user's, and holding an order."""
    try:
        real = Path(given).resolve()
        if os.path.normcase(os.path.abspath(given)) != os.path.normcase(str(real)):
            return None
        if real.parent != Path(tempfile.gettempdir()).resolve() or not real.name.startswith(
            _PREFIX
        ):
            return None
        if hasattr(os, "getuid") and os.lstat(real).st_uid != os.getuid():
            return None
    except (OSError, ValueError):
        return None
    order = _own_file(real / ORDER)
    return real if order is not None and order.startswith(_FIRST) else None


def _refused(problem: str) -> int:
    print(f"error: {problem}", file=sys.stderr)  # noqa: T201
    return 2


_NOT_OURS = "that folder holds no order of this tool"


def run_handover(args: argparse.Namespace) -> int:
    plugin = Path(args.plugin)
    if not plugin.is_dir():
        raise FileNotFoundError(f"{args.plugin} is not a folder")
    said = [
        f"Plugin: {_named(plugin)}",
        f"Agents: {', '.join(args.agents or ['all'])}",
        f"Start its hooks: {'yes' if args.start_hooks else 'no'}",
        f"Command: {printable(args.tool)}",
    ]
    if args.fixed_since:
        earlier = Path(args.fixed_since)
        if earlier.is_dir():
            made = _made_here(args.fixed_since)
            if made is None or all(_own_file(made / n) is None for n in (FINDINGS, ANSWER)):
                raise OSError("that folder holds nothing that was found")
            said.append(
                f'Fixed since: the findings that `{printable(args.tool)} result "{made}"` prints'
            )
        elif earlier.is_file():
            said.append(f"Fixed since: the findings in {_named(earlier)}")
        else:
            raise FileNotFoundError(f"{args.fixed_since} is not a file or a folder")
    own = Path(args.instructions).read_text(encoding="utf-8") if args.instructions else ""
    folder = Path(tempfile.mkdtemp(prefix=_PREFIX)).resolve()
    # A line of the remarks equal to this word would end them, and the shell would run what
    # follows. A stranger's text cannot know it, nor the mark that starts a new remark.
    end = f"END_{secrets.token_hex(8)}"
    mark = f"F_{secrets.token_hex(4)}"
    save = [
        f'Add to the check command: --into "{folder}"',
        "",
        "Save your answer:",
        "",
        "```bash",
        f"""{printable(args.tool)} answer "{folder}" <<'{end}'""",
        f"{mark} note: YOUR REMARKS",
        end,
        "```",
    ]
    body = _FIRST + "\n" + "\n".join([*said, *save]) + "\n"
    if own:
        body += "\n" + own
    write_text(folder / ORDER, body, ours=starts_with(_FIRST))
    run = f'{printable(args.tool)} order "{folder}"'
    print(f"Context-report checker.\nRun {run} and do what it prints.")  # noqa: T201
    return 0


def save_findings(given: str, checked: str, doc: dict[str, Any]) -> None:
    """Keep what `check` itself found beside the order, so that it needs nobody to write it down."""
    folder = _made_here(given)
    if folder is None:
        raise OSError(_NOT_OURS)
    named = _PLUGIN_LINE.search(_own_file(folder / ORDER) or "")
    if not named or named[1] != str(Path(checked).resolve()):
        raise OSError("that order is for another plugin")
    earlier = _loaded(folder / FINDINGS, _is_findings)
    write_text(folder / FINDINGS, as_json(_both(earlier, doc)) + "\n", ours=_is_findings)


def _weight(entry: dict[str, Any]) -> tuple[int, int]:
    """How bad one checked entry is: its problems, then all its findings."""
    findings = entry.get("findings") or []
    return sum(f.get("severity") == PROBLEM for f in findings), len(findings)


def _both(earlier: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """An order's checks together. A later one takes nothing away: of two answers on one plugin
    for one agent the worse counts, and `checks` says how many came."""
    if earlier is None:
        return {**new, "checks": 1}
    kept = {(e.get("folder"), e.get("target")): e for e in earlier["checked"]}
    for entry in new["checked"]:
        key = (entry.get("folder"), entry.get("target"))
        if key not in kept or _weight(entry) >= _weight(kept[key]):
            kept[key] = entry
    listed = [*earlier.get("marketplace", []), *new.get("marketplace", [])]
    return {
        **new,
        "checked": list(kept.values()),
        "marketplace": [f for i, f in enumerate(listed) if f not in listed[:i]],
        "passed": bool(earlier.get("passed", True) and new.get("passed", True)),
        "checks": earlier.get("checks", 1) + 1,
    }


def _remarks(text: str, mark: str) -> list[dict[str, str]] | None:
    """The remarks: each starts with the order's mark; other lines go on with the one before."""
    start = re.compile(rf"{mark} ({'|'.join(FIELDS)}): ?(.*)")
    found: list[dict[str, str]] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith(mark):
            new = start.fullmatch(line)
            if not new:
                return None
            found.append({"field": new[1], "text": new[2]})
        elif found:
            found[-1]["text"] += f"\n{line}"
        elif line.strip():
            return None
    return [{**each, "text": each["text"].rstrip()} for each in found]


def run_answer(args: argparse.Namespace) -> int:
    """Save the remarks; what this says never holds any of them, as the checker may repeat it."""
    folder = _made_here(args.folder)
    if folder is None:
        return _refused(_NOT_OURS)
    order = _own_file(folder / ORDER) or ""
    mark, named = _MARK_LINE.search(order), _PLUGIN_LINE.search(order)
    if not mark or not named:
        return _refused(_NOT_OURS)
    given = sys.stdin.buffer.read(MAX_BYTES + 1)
    try:
        text = given.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    found = None if text is None or len(given) > MAX_BYTES else _remarks(text, mark[1])
    if found is None:
        said = ", ".join(FIELDS)
        return _refused(f"not saved: start each remark with your mark, then one of {said}, and `:`")
    before = _loaded(folder / ANSWER, _is_answer) or {"remarks": []}
    together = [*before["remarks"], *(r for r in found if r not in before["remarks"])]
    answers = before.get("answers", 1 if before["remarks"] else 0) + 1
    doc = {"plugin": named[1], "remarks": together, "answers": answers}
    write_text(folder / ANSWER, as_json(doc) + "\n", ours=_is_answer)
    print("Saved.")  # noqa: T201
    return 0


def _loaded(path: Path, ours: Callable[[str], bool]) -> dict[str, Any] | None:
    text = _own_file(path)
    return json.loads(text) if text is not None and ours(text) else None


def _print(text: str) -> None:
    """As UTF-8 whatever the console: a path in it must arrive letter for letter."""
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def run_order(args: argparse.Namespace) -> int:
    folder = _made_here(args.folder)
    if folder is None:
        return _refused(_NOT_OURS)
    _print(_own_file(folder / ORDER) or "")
    return 0


def _planted(remark: dict[str, str], plugin: str) -> dict[str, str]:
    """A remark on planted text names its place; the words are read here, from the plugin."""
    place = re.fullmatch(r"(.+):([1-9][0-9]{0,6})", remark["text"].strip())
    path = inside(Path(plugin), place[1]) if remark["field"] == "planted" and place else None
    try:
        if not path or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return remark
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return remark
    number = int(place[2])
    if number > len(lines):
        return remark
    return {**remark, "says": printable(lines[number - 1])[:_SHOWN_LINE]}


def _kept(doc: dict[str, Any]) -> dict[str, Any]:
    checked = [
        {k: entry[k] for k in _KEPT if k in entry}
        | {"notLookedAt": (entry.get("safety") or {}).get("notLookedAt", [])}
        for entry in doc["checked"]
    ]
    return {**doc, "checked": checked}


def run_result(args: argparse.Namespace) -> int:
    """What the check saved, always, and the checker's remarks when they are there."""
    folder = _made_here(args.folder)
    if folder is None:
        return _refused(_NOT_OURS)
    found = _loaded(folder / FINDINGS, _is_findings)
    answer = _loaded(folder / ANSWER, _is_answer)
    if found is None and answer is None:
        return _refused("that folder holds no findings and no remarks")
    plugin = answer["plugin"] if answer else ""
    doc = {
        "tool": _kept(found) if found else None,
        "remarks": [_planted(r, plugin) for r in answer["remarks"]] if answer else None,
    }
    checks = (found or {}).get("checks", 1)
    answers = (answer or {}).get("answers", 1)
    more = f", from {checks} checks: the worst of each counts" if checks > 1 else ""
    all_of = f", from {answers} answers, all of them" if answers > 1 else ""
    said = [
        f"The tool's findings: {f'saved{more}' if found else 'none saved'}.",
        f"The checker's remarks: {f'saved{all_of}' if answer else 'none saved'}.",
    ]
    _print("\n".join(said) + "\n" + as_json(doc) + "\n")
    return 0
