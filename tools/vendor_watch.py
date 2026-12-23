"""Compare each agent's recorded events and tools with its vendor's own list. Exit 1: they differ.

    python tools/vendor_watch.py            # fetch the pages
    python tools/vendor_watch.py FOLDER     # read saved ones: FOLDER/<target>-<number>.md

Names only, so a reworded page says nothing and a new event says exactly that. A page that can't be
read, or whose table is no longer found, counts as a difference: silence must mean "still the same".
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

AGENTS = Path(__file__).resolve().parents[1] / "src" / "context_report" / "data" / "agents"
_NAME = re.compile(r"`([\w-]+)`")
_MOST_BYTES = 5_000_000


def _fetch(url: str) -> str:
    if not url.startswith("https://"):
        raise ValueError(f"not an https address: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "vendor-watch"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310  # nosemgrep
        return response.read(_MOST_BYTES).decode("utf-8", "replace")


def _names_in(cell: str) -> set[str]:
    """The names in a cell; one written in another way than so far counts as a new name."""
    text = cell.strip()
    return set(_NAME.findall(text)) or ({text[:60]} if text.strip("-: ") else set())


def _in_table(page: str, start: str, columns: int) -> set[str]:
    found: set[str] = set()
    inside = False
    for line in map(str.strip, page.splitlines()):
        if line.startswith(start):
            inside = True
        elif inside and line.startswith("|"):
            for cell in line.strip("|").split("|")[:columns]:
                found.update(_names_in(cell))
        elif inside:
            break
    return found


def _in_lines(page: str, start: str, under: str) -> set[str]:
    found: set[str] = set()
    inside = False
    for line in map(str.strip, page.splitlines()):
        if line.startswith("## "):
            inside = line == under
        elif inside and line.startswith(start):
            found.update(_names_in(line.split(" - ")[0]))
    return found


def names_on(page: str, source: dict[str, Any]) -> set[str]:
    """The names in the vendor's own list, wherever the source says it is."""
    if "line" in source:
        return _in_lines(page, source["line"], source["under"])
    return _in_table(page, source["table"], source.get("columns", 1))


def differences(target: str, agent: dict[str, Any], source: dict[str, Any], page: str) -> list[str]:
    """What the vendor's list has and the recorded one lacks, and the other way round."""
    what = source["is"]
    rules = agent["rules"]
    ours = set(rules["events"]["names"] if what == "events" else rules["matchers"][what])
    theirs = names_on(page, source)
    if not theirs:
        return [f"{target}: the list of {what} was not found on {source['url']}"]
    new = theirs - ours - set(source.get("theirs_only", ()))
    gone = ours - theirs - set(source.get("ours_only", ()))
    return [
        *(f"{target}: `{n}` is new among the {what} on {source['url']}" for n in sorted(new)),
        *(
            f"{target}: `{n}` is no longer among the {what} on {source['url']}"
            for n in sorted(gone)
        ),
    ]


def main(argv: list[str]) -> int:
    saved = Path(argv[0]) if argv else None
    said: list[str] = []
    checked = 0
    for path in sorted(p for p in AGENTS.glob("*.json") if p.stem != "about"):
        agent = json.loads(path.read_text(encoding="utf-8"))
        for number, source in enumerate(agent["watch"]):
            checked += 1
            try:
                page = (
                    (saved / f"{path.stem}-{number}.md").read_text(encoding="utf-8")
                    if saved
                    else _fetch(source["url"])
                )
            except (OSError, ValueError) as exc:
                said.append(f"{path.stem}: {source['url']} could not be read: {exc}")
                continue
            said.extend(differences(path.stem, agent, source, page))
    text = "\n".join(f"- {line}" for line in said) or f"All {checked} lists are as recorded."
    print(text)  # noqa: T201
    return 1 if said else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
