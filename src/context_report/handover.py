"""`context-report handover|answer`: what an agent and the checker it starts hand each other.

A message between two agents may be read by a filter at a person's workplace, and the plugin's
folder or a finding may hold a word it refuses. So the request stands in one file and the answer in
another, and a message holds only a fixed sentence and a folder this command made. The files hide
nothing: the agents read them.
"""

from __future__ import annotations

import argparse
import json
import secrets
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
    p.add_argument("--fixed-since", metavar="FILE", help="the findings someone has worked on")
    p.add_argument(
        "--instructions", metavar="FILE", help="the checker's own text, for an agent without it"
    )

    a = subparsers.add_parser(
        "answer", help="for the checker: save the JSON on standard input next to its order"
    )
    a.add_argument("folder", help="the folder that holds the order")


def _named(path: str | Path) -> str:
    """The full path, refused when it could add a line of its own to the order."""
    full = str(Path(path).resolve())
    if printable(full) != full:
        raise OSError(f"{full} has a character in it that cannot be shown")
    return full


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
        if not earlier.is_file():
            raise FileNotFoundError(f"{args.fixed_since} is not a file")
        said.append(f"Fixed since: the findings in {_named(earlier)}")
    own = Path(args.instructions).read_text(encoding="utf-8") if args.instructions else ""
    folder = Path(tempfile.mkdtemp(prefix="context-report-")).resolve()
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
    print(f'Context-report checker.\nRead "{folder / ORDER}" and do what is written there.')  # noqa: T201
    return 0


def run_answer(args: argparse.Namespace) -> int:
    """Save the answer; what this says never holds any of it, as the checker may repeat it."""
    folder = Path(args.folder)
    order = folder / ORDER
    if not order.is_file() or not starts_with(_FIRST)(order.read_text("utf-8", errors="replace")):
        print("error: that folder holds no order of this tool", file=sys.stderr)  # noqa: T201
        return 2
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
