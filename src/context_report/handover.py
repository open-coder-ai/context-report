"""`context-report handover|order|answer|result`: what an agent and its checker hand each other.

A message between two agents may be read by a filter at a person's workplace, and the plugin's
folder or a finding may hold a word it refuses. So the request stands in one file and the answer in
another, and a message holds only a fixed sentence and a folder this command made. The files hide
nothing: the agents read them. They lie in the temporary folder, where an agent's file tool asks
before it reads, so the agents reach them through this command, which opens nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

from context_report.produce import discover
from context_report.produce.paths import MAX_BYTES
from context_report.terminal import as_json, printable
from context_report.write import json_that, starts_with, write_text

ORDER = "order.md"
ANSWER = "answer.json"
_FIRST = "# Context-report order\n"
_PREFIX = "context-report-"

#: An earlier answer in the same folder, which a new one may replace.
_is_answer = json_that(lambda doc: isinstance(doc, dict) and "plugin" in doc)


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
        "answer", help="for the checker: save the JSON on standard input next to its order"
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
            if made is None or _own_file(made / ANSWER) is None:
                raise OSError("that folder holds no answer of this tool")
            said.append(
                f'Fixed since: the findings that `{printable(args.tool)} result "{made}"` prints'
            )
        elif earlier.is_file():
            said.append(f"Fixed since: the findings in {_named(earlier)}")
        else:
            raise FileNotFoundError(f"{args.fixed_since} is not a file or a folder")
    own = Path(args.instructions).read_text(encoding="utf-8") if args.instructions else ""
    folder = Path(tempfile.mkdtemp(prefix=_PREFIX)).resolve()
    # A line of the answer equal to this word would end it, and the shell would run what follows.
    # The answer copies a stranger's text, so the word is one that text cannot know.
    end = f"END_{secrets.token_hex(8)}"
    save = [
        "Save your answer:",
        "",
        "```bash",
        f"""{printable(args.tool)} answer "{folder}" <<'{end}'""",
        "YOUR JSON",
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


def run_answer(args: argparse.Namespace) -> int:
    """Save the answer; what this says never holds any of it, as the checker may repeat it."""
    folder = _made_here(args.folder)
    if folder is None:
        return _refused(_NOT_OURS)
    given = sys.stdin.buffer.read(MAX_BYTES + 1)
    try:
        text = given.decode("utf-8-sig")
        sound = len(given) <= MAX_BYTES and _is_answer(text)
    except UnicodeDecodeError:
        sound = False
    if not sound:
        print('error: not saved: give one JSON object with "plugin"', file=sys.stderr)  # noqa: T201
        return 2
    write_text(folder / ANSWER, as_json(json.loads(text)) + "\n", ours=_is_answer)
    print("Saved.")  # noqa: T201
    return 0


def _show(given: str, name: str, missing: str) -> int:
    """Print one of the two files of a folder `handover` made."""
    folder = _made_here(given)
    if folder is None:
        return _refused(_NOT_OURS)
    text = _own_file(folder / name)
    if text is None:
        return _refused(missing)
    # as UTF-8 whatever the console: a path in it must arrive letter for letter
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


def run_order(args: argparse.Namespace) -> int:
    return _show(args.folder, ORDER, _NOT_OURS)


def run_result(args: argparse.Namespace) -> int:
    return _show(args.folder, ANSWER, "that folder holds no answer")
