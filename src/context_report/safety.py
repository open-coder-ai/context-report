"""What a plugin's files can do on the computer they are installed on, read by signals.

Nothing is run or fetched. The signals are in `data/safety.json`; this package of `safety*` modules
only reads them. What a client runs or loads and cannot be read is said, never passed over.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from context_report import safety_reader as why
from context_report.frontmatter import split_loosely
from context_report.produce.parts import AGENT, SKILL, Part
from context_report.produce.paths import file_inside
from context_report.safety_follow import read_programs
from context_report.safety_loads import Loads
from context_report.safety_reader import MAX_FILE, MAX_WALKED, Reader, unread_facts
from context_report.safety_scan import Seen, hidden_at, matches, open_shell, rules, scan
from context_report.safety_words import short

__all__ = ["hidden_at", "look", "matches", "open_shell", "rules", "told"]

_SAYS_IT_RUNS = ("hook", "runs-at-install", "tool-server", "not-read")
_SHOWN_FILES = 3  #: the most files that are named in one line
NOT_FETCHED = "what a program fetches or is sent while it runs, and what a tool server does"


def _every_other(seen: Seen, reader: Reader, names: list[str]) -> list[str]:
    """Read what no signal has read, for a few kinds only; return the programs no text names.

    Whoever writes a plugin chooses its words, so a file need not be named to be run. Programs come
    first and small ones before large, so that other files cannot use up what may be read.
    """
    read = set(reader.read_names)
    named = set(reader.main)
    programs = {n for n in names if reader.is_program(n)}
    order = sorted(
        (n for n in names if n not in reader.scanned),
        key=lambda n: (n not in programs, reader.at(n)[1], n),
    )
    for name in order:
        text = reader.text(name)
        if text is None:
            continue
        apart = Seen()  # not all it holds is listed
        kind = "script" if name in programs else "text"
        scan(apart, text, name, kind, added=name in reader.nul)
        for key, found in apart.wide.items():
            seen.wide.setdefault(key, found if name in named else {**found, "unnamed": True})
    return sorted(programs - read - reader.skipped.keys())


def _files(count: int, noun: str) -> str:
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def _some(reader: Reader, names: list[str]) -> str:
    largest = sorted(names, key=lambda n: (-reader.at(n)[1], n))[:_SHOWN_FILES]
    more = ", ..." if len(names) > _SHOWN_FILES else ""
    return f"({', '.join(short(n) for n in largest)}{more})"


def _left_out(reader: Reader, unnamed: list[str], walked: int) -> list[str]:
    out = [NOT_FETCHED]
    if unnamed:
        out.append(
            f"only partly looked at: {_files(len(unnamed), 'program file')} the plugin never "
            f"mentions {_some(reader, unnamed)}"
        )
    large = [n for n, reason in reader.skipped.items() if reason == why.TOO_LARGE]
    binary = [n for n in reader.skipped if n not in large]
    if binary:
        are = "that is" if len(binary) == 1 else "that are"
        out.append(f"{_files(len(binary), 'file')} {are} not text {_some(reader, binary)}")
    if large:
        out.append(f"{_files(len(large), 'file')} too large to read {_some(reader, large)}")
    if walked == MAX_WALKED:
        out.append(f"files after the first {MAX_WALKED:,}")
    return out


def look(
    path: Path, kind: str, target: str, parts: list[Part], manifest: Any = None
) -> dict[str, Any]:
    """What the files of one artifact can do, as `check --json` gives it."""
    seen = Seen()
    reader = Reader(path if path.is_dir() else path.parent)
    plugin = kind == "plugin"
    loads = Loads(seen, reader, target, manifest, plugin=plugin)
    if plugin:
        loads.read()
    if path.is_dir():
        loads.settings()
    for part in dict.fromkeys(parts):
        loads.part(part)
    for part in dict.fromkeys(loads.entry_parts()):
        if part not in parts:
            loads.part(part, added=True)
    names, packages = reader.all_names() if path.is_dir() else ([], 0)
    reader.walked.update(names)
    skills = {os.path.dirname(reader.name_of(p.path)) for p in parts if p.kind == SKILL}
    named_in = loads.named_in + [
        (os.path.basename(n), n)
        for n in names
        if any(s and n.startswith(s + "/") for s in skills) or (kind == "skill" and "/" in n)
    ]
    read_programs(seen, reader, named_in, loads.named_new, loads.run_files, packages)
    unnamed = _every_other(seen, reader, names)
    for name, reason in reader.skipped.items():
        if name in reader.runs:
            reader.not_read(name, reason)
    if len(names) == MAX_WALKED:
        reader.not_read(names[-1], why.TOO_MANY)
    unread_facts(seen, reader)
    _tools_left_open(seen, reader, parts)
    sends = {(f["file"], f["line"]) for f in seen.facts.values() if f["id"] == "net-out"}
    facts = [
        f
        for f in seen.facts.values()
        if f["id"] != "address" or (f["file"], f["line"]) not in sends
    ]
    listed = {(f["id"], f["file"]) for f in facts}
    facts += [f for key, f in seen.wide.items() if key not in listed]
    facts += _only_bin(facts, loads.bin)
    return {
        "facts": sorted(_hidden_as_one(facts), key=lambda f: (f["id"], f["file"], f["line"])),
        "more": sum(seen.more.values()),
        "moreByKind": dict(sorted(seen.more.items())),
        "notLookedAt": _left_out(reader, unnamed, len(names)),
    }


def _only_bin(facts: list[dict[str, Any]], commands: list[str]) -> list[dict[str, Any]]:
    """Where no other line says that something runs, the commands of bin/ are what does."""
    if not commands or any(f["id"] in _SAYS_IT_RUNS for f in facts):
        return []
    first = commands[0]
    if len(commands) == 1:
        said = f"runs {short(Path(first).name)} when your agent calls it"
    else:
        said = f"runs {len(commands):,} commands of bin/ when your agent calls them"
    return [{"id": "hook", "what": first, "file": first, "line": 0, "says": said}]


def _hidden_as_one(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Invisible characters are said once: in how many files, and where the first one is."""
    hidden = sorted(
        (f for f in facts if f["id"] == "hidden-text"), key=lambda f: (f["file"], f["line"])
    )
    if not hidden:
        return facts
    count = len({f["file"] for f in hidden})
    many = f" in {count:,} files" if count > 1 else ""
    one = {**hidden[0], "says": f"holds invisible characters{many}", "files": count}
    one.pop("unnamed", None)
    return [*(f for f in facts if f["id"] != "hidden-text"), one]


def _tools_left_open(seen: Seen, reader: Reader, parts: list[Part]) -> None:
    """Say of the helper agents that name no tools which ones they get."""
    named_none = _without_tools(reader, parts) if any(p.kind == AGENT for p in parts) else []
    if silent := named_none.count(False):
        what = f"{silent} helper agents name no tools, so they get all the session has"
        seen.fact("agent-tools", what, "", 0, f"{silent} helper agents get every tool you have")
    if ruled := named_none.count(True):
        what = f"{ruled} helper agents name no tools, only ones they may not use"
        said = f"{ruled} helper agents get every tool you have except those they rule out"
        seen.fact("agent-tools", what, "", 0, said)


def _without_tools(reader: Reader, parts: list[Part]) -> list[bool]:
    """For each agent that names no tools, whether it names some it may not use."""
    found = []
    for part in parts:
        path = file_inside(reader.root, reader.name_of(part.path)) if part.kind == AGENT else None
        if path and path.stat().st_size <= MAX_FILE:
            meta, _ = split_loosely(path.read_text("utf-8", errors="replace"))
            if "tools" not in meta:
                found.append(bool(meta.get("disallowedTools")))
    return found


def told(looked: dict[str, Any], most: int) -> Iterator[str]:
    """One line for each thing done, up to `most` of a kind; a line that says the same once."""
    said: set[tuple[str, str, int]] = set()
    for ident in rules()["sentences"]:
        facts = []
        for f in looked["facts"]:
            key = (f["says"], f["file"], f["line"])
            if f["id"] == ident and key not in said:
                said.add(key)
                facts.append(f)
        for f in facts[:most]:
            where = ", in a file the plugin never mentions" if f.get("unnamed") else ""
            at = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
            yield f["says"] + where + (f" ({at})" if at else "")
        if len(facts) > most:
            yield f"and {len(facts) - most} more that: {rules()['sentences'][ident]}"
