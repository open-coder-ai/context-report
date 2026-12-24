"""The files of one artifact, read within a limit, and what of them could not be read and why."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from context_report.produce.paths import file_inside, files_below
from context_report.safety_scan import Seen, rules

MAX_FILE = 1_000_000  #: a longer file is not read
MAX_ALL = 8_000_000  #: the most text read of one artifact
MAX_WALKED = 5_000
_PACKAGES = "node_modules"
#: How a compiled program begins: ELF, Windows, and Apple's forms.
_COMPILED = (b"\x7fELF", b"MZ", b"\xfe\xed\xfa", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")

#: Why something that can run was not read, as the end of "not looked at: N files ...".
TOO_LARGE = "too large to read"
COMPILED = "of compiled code"
NOT_TEXT = "that could not be read as text"
BUNDLE = "packing a tool server, not opened"
LEAVES = "behind a link that leaves the plugin"
BUILT_NAME = "named only while running"
UNREADABLE = "declaring what runs, that could not be read"
TOO_MANY = "after the first ones, which is as many as are read"


class Reader:
    """The files of one artifact, read within a limit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.room = MAX_ALL
        self.read_names: set[str] = set()
        self.scanned: set[str] = set()  # read whole by the signals, not only for its commands
        self.skipped: dict[str, str] = {}  # name -> why it was not read
        self.runs: set[str] = set()  # names the client or the agent can run or is told to read
        #: what can run and is not read, by reason: the names
        self.unread: dict[str, set[str]] = {}
        self.main: set[str] = set()  # read from the sources that were read before
        self.nul: set[str] = set()  # holding NUL bytes, which left a file out before
        self.programs: dict[str, bool] = {}  # asked once: resolving a name is slow on Windows
        self.walked: set[str] = set()  # names found by walking the folder, which follows no link
        self._at: dict[str, tuple[Path | None, int]] = {}
        self._text: dict[str, str | None] = {}

    def not_read(self, name: str, why: str) -> None:
        self.unread.setdefault(why, set()).add(name)

    def at(self, name: str) -> tuple[Path | None, int]:
        """The file of this name inside the artifact, and its size; (None, 0) if there is none.

        A walked file that is no link is inside already, so it is not resolved.
        """
        if name not in self._at:
            path: Path | None = self.root / name
            try:
                info = os.lstat(path)
                if name not in self.walked or not stat.S_ISREG(info.st_mode):
                    path = file_inside(self.root, name)
                    info = path.stat() if path else info
                self._at[name] = (path, info.st_size if path else 0)
            except (OSError, ValueError):
                self._at[name] = (None, 0)
        return self._at[name]

    def text(self, name: str, *, added: bool = False) -> str | None:
        """The text of a file. A NUL byte does not hide one: a shell runs what stands around it."""
        if name not in self._text:
            self._text[name] = self._read(name)
        if self._text[name] is not None and not added and name not in self.nul:
            self.main.add(name)
        return self._text[name]

    def _read(self, name: str) -> str | None:
        path, size = self.at(name)
        if path is None:
            return None
        try:
            if size > min(MAX_FILE, self.room):
                self.skipped[name] = TOO_LARGE
                return None
            raw = path.read_bytes() if size else b""
        except OSError:
            self.skipped[name] = NOT_TEXT
            return None
        if b"\0" in raw[:4096]:
            self.nul.add(name)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16", errors="replace")
        elif b"\0" not in raw:
            text = raw.decode("utf-8", errors="replace")
        elif raw.startswith(_COMPILED) or not self._is_read_as_text(name, raw):
            self.skipped[name] = COMPILED if raw.startswith(_COMPILED) else NOT_TEXT
            return None
        else:
            text = raw.replace(b"\0", b"").decode("utf-8", errors="replace")
        self.room -= size
        self.read_names.add(name)
        return text

    def _is_read_as_text(self, name: str, raw: bytes) -> bool:
        """Whether this is a file someone reads or runs, whatever bytes were put in it."""
        suffix = os.path.splitext(name)[1].lower()
        kinds = (*rules()["programs"], *rules()["texts"])
        return suffix in kinds or raw.startswith(b"#!") or name in self.runs

    def name_of(self, path: Path) -> str:
        return Path(os.path.relpath(path, self.root)).as_posix()

    def is_program(self, name: str) -> bool:
        suffix = os.path.splitext(name)[1].lower()
        if suffix:
            return suffix in rules()["programs"]
        path = file_inside(self.root, name)
        try:
            with path.open("rb") as f:  # type: ignore[union-attr]
                return f.read(2) == b"#!"
        except (OSError, AttributeError):
            return False

    def all_names(self) -> tuple[list[str], int]:
        """Every file outside .git and bundled packages, and how many such packages there are."""
        out: list[str] = []
        packages: set[tuple[str, ...]] = set()
        for path in files_below(self.root):
            name = self.name_of(path)
            parts = Path(name).parts
            if ".git" in parts:
                continue
            if _PACKAGES in parts:
                at = parts.index(_PACKAGES)
                scoped = parts[at + 1 : at + 2] and parts[at + 1].startswith("@")
                if len(parts) > at + 2:
                    packages.add(parts[: at + (3 if scoped else 2)])
                continue
            out.append(name)
            if len(out) == MAX_WALKED:
                break
        return sorted(out), len(packages)


def line_of(text: str, needle: str, nth: int = 0) -> int:
    """The line `needle` is written on for the `nth` time, 1 when it can't be found."""
    for form in (needle, json.dumps(needle)[1:-1], json.dumps(needle[:40])[1:-1]):
        at = text.find(form) if form else -1
        for _ in range(nth):
            later = text.find(form, at + 1) if at >= 0 else -1
            at = later if later >= 0 else at
        if at >= 0:
            return text.count("\n", 0, at) + 1
    return 1


def unread_facts(seen: Seen, reader: Reader) -> None:
    """One line for each reason something that can run was not read, with the first name."""
    for why, names in sorted(reader.unread.items()):
        first = min(names)
        count = "1 file" if len(names) == 1 else f"{len(names):,} files"
        seen.fact("not-read", f"{count} {why}", first, 0, f"not looked at: {count} {why}")
