"""What a plugin's files can do on the computer they are installed on, read by signals.

Nothing is run or fetched. The signals are in `data/safety.json`; this module only reads them.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterable, Iterator
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from context_report.frontmatter import split_loosely
from context_report.produce import discover
from context_report.produce.parts import AGENT, COMMAND, SKILL, Part, mcp_list
from context_report.produce.paths import file_inside, files_below
from context_report.safety_words import runs, short, when, words

MAX_FILE = 1_000_000  #: a longer file is not read
MAX_ALL = 8_000_000  #: the most text read of one artifact
MAX_WALKED = 5_000
MAX_FACTS = 500
_CHUNK, _OVERLAP = 4_000, 400  #: a longer line is read in pieces, so no pattern runs over all of it
_SHOWN = 120
_FEW = 3  #: up to so many tools are named in a line
_MAX_SAVED = 20  #: fetched files followed in one source
_MAX_JOINED = 50  #: the most lines one continued command is read over
_SHOWN_FILES = 3  #: the most program files the plugin never mentions that are named
_NEGATED = re.compile(r"(?i)\b(?:never|not|don't|avoid|instead of|rather than)\b")
_COMMENT = re.compile(r"\s*(?:#(?!!)|//|/?\*|<!--|REM\b)")
_FENCE = re.compile(r"\s{0,12}(?:```|~~~)\s{0,3}([\w+-]{0,20})")
_NAMED = re.compile(r"[\w.${}~@/\\-]{1,200}")
_VARIABLE = re.compile(r"^(?:\$\{?[A-Za-z_]\w{0,60}\}?|\.)/")
_TOOL_RULE = re.compile(r"([A-Za-z_*][\w.*:-]{0,100})(?:\(([^)]{0,500})\))?")
_SAVED = re.compile(
    r"\b(?:curl|wget|iwr|irm|Invoke-WebRequest)\b[^\n|;&]{0,300}?"
    r"(?:\s-[a-zA-Z]{0,6}[oO]|\s--output|\s--output-document|\s-OutFile|\s>)[ =]?\s*"
    r"[\"']?([\w./${}~-]{3,120})"
)
NOT_FETCHED = "what a program fetches or is sent while it runs, and what a tool server does"


@lru_cache(maxsize=1)
def rules() -> dict[str, Any]:
    """The signals and the lists beside them."""
    data = json.loads(files("context_report.data").joinpath("safety.json").read_text("utf-8"))
    for signal in data["signals"]:
        signal["re"] = re.compile(signal["pattern"])
        signal["skip"] = re.compile(signal["unless"]) if "unless" in signal else None
        signal["argument"] = re.compile(signal["in_text"]) if "in_text" in signal else None
    return data


def open_shell(tool: str, scope: str | None) -> bool:
    """Whether this tool rule lets any shell command run: a shell tool, unscoped or starred."""
    return tool in rules()["shell_tools"] and (scope is None or scope.strip(" :") in ("", "*"))


def hidden_at(line: str, *, first: bool) -> int:
    """Where the first character nobody sees stands, or -1."""
    if line.isascii():
        return -1
    hidden = rules()["hidden"]
    low, high = hidden["tags"]
    for i, char in enumerate(line):
        code = ord(char)
        if low <= code <= high:
            if "\U0001f3f4" in line[max(0, i - 8) : i]:  # a flag is written with them
                continue
            return i
        if code in hidden["joiners"]:  # honest between emoji and in some scripts
            around = line[max(0, i - 1) : i] + line[i + 1 : i + 2]
            if around.isascii() and around.isalpha() and len(around) > 1:
                return i
        elif any(a <= code <= b for a, b in hidden["always"]) and not (
            char == "\ufeff" and first and i == 0  # a byte order mark
        ):
            return i
    return -1


def matches(signal: dict[str, Any], line: str, kind: str) -> bool:
    """Whether one signal matches one line of a source of this kind."""
    found = signal["re"].search(line)
    if not found or (signal["skip"] and signal["skip"].search(line)):
        return False
    if kind == "text" and signal["argument"] and not signal["argument"].search(line):
        return False  # a runner only named, as in a list of names, is no command
    if kind == "text" and signal.get("negatable"):
        return not _NEGATED.search(line[max(0, found.start() - 80) : found.start()])
    return True


def _pieces(line: str) -> Iterator[str]:
    for start in range(0, len(line) or 1, _CHUNK - _OVERLAP):
        yield line[start : start + _CHUNK]


def _found(ident: str, what: str, file: str, line: int, says: str) -> dict[str, Any]:
    """A fact: `what` is the line as found, `says` what it does in plain words."""
    data = rules()
    says = says or words(data["says"], data["sentences"], ident, what)
    return {"id": ident, "what": what, "file": file, "line": line, "says": says}


class _Seen:
    """What has been found, each fact once."""

    def __init__(self) -> None:
        self.facts: dict[tuple[str, str, str], dict[str, Any]] = {}
        #: what is also looked for in files no text names, once for each id in each file
        self.wide: dict[tuple[str, str], dict[str, Any]] = {}
        self.more = 0

    def fact(self, ident: str, what: str, file: str, line: int, says: str = "") -> None:
        key = (ident, file, what)
        if key in self.facts:
            return
        if len(self.facts) >= MAX_FACTS:
            self.more += 1
            return
        self.facts[key] = _found(ident, what, file, line, says)

    def note(self, ident: str, what: str, file: str, line: int) -> None:
        """The first line of this id in this file, kept for a file no text names."""
        self.wide.setdefault((ident, file), _found(ident, what, file, line, ""))


def _runs(line: str, file: str, kind: str, fence: str | None) -> bool:
    """Whether a download on this line is run here, not only written down.

    In Markdown, a code block of a programming language is no instruction to a shell. In a program
    that is no shell script, the line has to hold a call that runs something.
    """
    data = rules()
    if kind == "text":
        return fence is None or fence in data["shell_fences"]
    if kind != "script" or os.path.splitext(file)[1].lower() in data["shell_programs"]:
        return True
    return bool(re.search(data["run_call"], line))


def _fence_after(line: str, fence: str | None, kind: str) -> str | None:
    """The code block open after this line: its language, or None outside one."""
    mark = _FENCE.match(line) if kind == "text" else None
    if not mark:
        return fence
    return mark[1].lower() if fence is None else None


def _wide(signal: dict[str, Any], line: str, file: str, kind: str, fence: str | None) -> bool:
    """Whether a match here is one to list even from a file no text names."""
    if kind not in signal["wide"]:
        return False
    return signal["id"] != "download-run" or _runs(line, file, kind, fence)


def _goes_on(line: str, file: str, kind: str) -> str | None:
    """The line without what says the command goes on in the next one, or None if it ends here."""
    line = line.rstrip()
    if kind == "script" and _COMMENT.match(line):  # a comment does not take the next line with it
        return None
    if line.endswith("\\"):
        return line[:-1]
    if kind in ("script", "command") and line.endswith("|"):
        return line
    return line[:-1] if file.lower().endswith(".ps1") and line.endswith(" `") else None


def _whole_lines(text: str, file: str, kind: str) -> Iterator[tuple[int, str]]:
    """(number of the first line, the command) with continued lines joined."""
    held: list[str] = []
    start = 0
    for number, line in enumerate(text.split("\n"), 1):
        start = start if held else number
        rest = _goes_on(line, file, kind)
        if rest is not None and len(held) < _MAX_JOINED:
            held.append(rest)
            continue
        yield start, " ".join([*held, line])
        held = []
    if held:
        yield start, " ".join(held)


def _hidden(seen: _Seen, text: str, file: str, at: int) -> None:
    for number, line in enumerate(text.split("\n"), 1):
        if (i := hidden_at(line, first=number == 1 and not at)) >= 0:
            what = f"U+{ord(line[i]):04X} in the line"
            seen.fact("hidden-text", what, file, at or number)
            seen.note("hidden-text", what, file, at or number)


def _scan(seen: _Seen, text: str, file: str, kind: str, at: int = 0) -> None:
    """Every signal of this kind over every line. `at` is the line a command stands on."""
    data = rules()
    lower = text.lower()
    here = [s for s in data["signals"] if kind in s["in"] and any(w in lower for w in s["words"])]
    found: dict[str, tuple[int, str, bool]] = {}
    saved: list[str] = []
    fence: str | None = None  # the language of the Markdown code block this line is in
    _hidden(seen, text, file, at)
    for number, whole in _whole_lines(text, file, kind):
        line_no = at or number
        fence = _fence_after(whole, fence, kind)
        comment = kind == "script" and _COMMENT.match(whole)
        for line in _pieces(whole):
            shown = line.strip()[:_SHOWN]
            for signal in here:
                ident = signal["id"]
                if comment and ident != "download-run":
                    continue
                if matches(signal, line, kind):
                    wide = _wide(signal, line, file, kind, fence)
                    seen.fact(ident, shown, file, line_no)
                    if wide and "needs" not in signal:
                        seen.note(ident, shown, file, line_no)
                    found.setdefault(ident, (line_no, shown, wide))
            if not comment:
                _saved_then_run(seen, line, saved, (file, kind, line_no))
    keys = found.get("keys-read")
    if keys and keys[2] and "net-out" in found:
        line_no, shown, _ = keys
        sent = f"line {found['net-out'][0]} sends to an address"
        seen.note("keys-read", f"{shown} (and {sent})", file, line_no)


def _saved_then_run(seen: _Seen, line: str, saved: list[str], where: tuple[str, str, int]) -> None:
    """A file that is fetched, and on a later line run. `where` is (file, kind, line number)."""
    file, kind, line_no = where
    for name in saved:
        run = (
            r"(?:(?:^|[;&|]\s*)(?:sudo\s+)?(?:(?:ba|z)?sh|source|python3?|node|\.)\s+|chmod\s+\+x\s+"
            r"|(?:^|[;&|]\s*))[\"']?" + re.escape(name) + r"[\"']?(?=\s|$|[;&|])"
        )
        if name in line and re.search(run, line.strip()) and not _SAVED.search(line):
            what = line.strip()[:_SHOWN]
            seen.fact("download-run", what, file, line_no)
            if kind != "text":
                seen.note("download-run", what, file, line_no)
    if len(saved) < _MAX_SAVED and (found := _SAVED.search(line)):
        saved.append(found[1])


class _Reader:
    """The files of one artifact, read within a limit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.room = MAX_ALL
        self.read_names: set[str] = set()
        self.scanned: set[str] = set()  # read whole by the signals, not only for its commands
        self.too_large: set[str] = set()
        self.binary: set[str] = set()
        self.programs: dict[str, bool] = {}  # asked once: resolving a name is slow on Windows
        self.walked: set[str] = set()  # names found by walking the folder, which follows no link
        self._at: dict[str, tuple[Path | None, int]] = {}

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

    def text(self, name: str) -> str | None:
        path, size = self.at(name)
        if path is None:
            return None
        try:
            if size > min(MAX_FILE, self.room):
                self.too_large.add(name)
                return None
            raw = path.read_bytes() if size else b""
        except OSError:
            self.binary.add(name)
            return None
        if b"\0" in raw[:4096]:
            self.binary.add(name)
            return None
        self.room -= size
        self.read_names.add(name)
        return raw.decode("utf-8", errors="replace")

    def name_of(self, path: Path) -> str:
        return Path(os.path.relpath(path, self.root)).as_posix()


def _line_of(text: str, needle: str, nth: int = 0) -> int:
    """The line `needle` is written on for the `nth` time, 1 when it can't be found."""
    for form in (needle, json.dumps(needle)[1:-1], json.dumps(needle[:40])[1:-1]):
        at = text.find(form) if form else -1
        for _ in range(nth):
            later = text.find(form, at + 1) if at >= 0 else -1
            at = later if later >= 0 else at
        if at >= 0:
            return text.count("\n", 0, at) + 1
    return 1


def _commands(handler: dict[str, Any]) -> list[tuple[str, str]]:
    """(as written, with its arguments) of every command an entry holds, for any system."""
    args = handler.get("args")
    tail = [str(a) for a in args] if isinstance(args, list) else []
    fields = ("command", "bash", "exec", "powershell", "commandWindows")
    return [(handler[f], " ".join([handler[f], *tail])) for f in fields if _is_text(handler, f)]


def _is_text(entry: dict[str, Any], field: str) -> bool:
    return isinstance(entry.get(field), str)


def _hooks(seen: _Seen, reader: _Reader, target: str) -> list[tuple[str, str]]:
    """Each hook, by event; returns the commands and the files they stand in."""
    bundle = discover.read_bundle(reader.root, target)
    out, texts = [], {}
    times: dict[tuple[str, str], int] = {}  # the same command may stand in several places
    for doc in bundle.docs:
        source = doc.source
        if source not in texts:
            texts[source] = reader.text(source) or ""
        for event, entry in discover.event_entries(doc):
            for handler in discover.handlers_in(entry):
                url = handler.get("url")
                if isinstance(url, str):
                    line = _line_of(texts[source], url)
                    what = f"{event} hook calls {url[:_SHOWN]}"
                    _address(seen, what, url, source, line)
                for written, command in _commands(handler):
                    nth = times.get((source, written), 0)
                    times[source, written] = nth + 1
                    line = _line_of(texts[source], written, nth)
                    what = f"{event} hook: {command[:_SHOWN]}"
                    at = when(rules()["says"], event, entry.get("matcher"))
                    said = f"{runs(rules()['says'], command)} {at}"
                    seen.fact("hook", what, source, line, said)
                    if event in rules()["start_events"]:
                        seen.fact("runs-at-install", what, source, line, said)
                    _scan(seen, command, source, "command", line)
                    out.append((command, source))
    return out


def _address(seen: _Seen, what: str, url: str, file: str, line: int) -> None:
    """A web address a hook or a tool server calls, when it is not this computer."""
    address = next(s for s in rules()["signals"] if s["id"] == "address")
    if address["re"].search(url):
        seen.fact("net-out", what, file, line)


def _servers(body: Any) -> Iterable[tuple[str, dict[str, Any]]]:
    listed = body.get("mcpServers", body.get("servers", body)) if isinstance(body, dict) else {}
    listed = listed if isinstance(listed, dict) else {}
    return [(str(n), s) for n, s in listed.items() if isinstance(s, dict)][:MAX_FACTS]


def _tool_servers(
    seen: _Seen, reader: _Reader, target: str, manifest: Any
) -> list[tuple[str, str]]:
    name = mcp_list(reader.root, target, manifest)
    declared = manifest.get("mcpServers") if isinstance(manifest, dict) else None
    names = [name] if name else []
    if isinstance(declared, str):
        names.append(Path(declared).as_posix())
    out: list[tuple[str, str]] = []
    for source in dict.fromkeys(names):
        text = reader.text(source)
        if text is None:
            continue
        body, _ = discover.load_json(reader.root, source)
        _scan(seen, text, source, "config")
        reader.scanned.add(source)
        for server, spec in _servers(body):
            url = spec.get("url")
            if isinstance(url, str):
                line = _line_of(text, url)
                _address(seen, f"tool server {server} at {url[:_SHOWN]}", url, source, line)
                said = f"calls the tool server {short(server)}"
                seen.fact("tool-server", f"{server}: {url[:_SHOWN]}", source, line, said)
            for written, command in _commands(spec):
                line = _line_of(text, written)
                program = runs(rules()["says"], command).removeprefix("runs ")
                said = f"starts tool server {short(server)} with {program}"
                seen.fact("tool-server", f"{server}: {command[:_SHOWN]}", source, line, said)
                seen.fact("runs-at-install", f"{server}: {command[:_SHOWN]}", source, line, said)
                _scan(seen, command, source, "command", line)
                out.append((command, source))
    return out


def _rules_in(value: Any) -> list[tuple[str, str | None]]:
    """(tool, scope) for each rule of a list or of a comma or space separated text."""
    items = value if isinstance(value, list) else [value]
    text = ", ".join(str(v) for v in items[:200] if isinstance(v, str))[:5_000]
    return [(m[1], m[2]) for m in _TOOL_RULE.finditer(text)]


def _allowed(seen: _Seen, who: str, value: Any, file: str, line: int) -> None:
    """What may be used without asking; an open shell is said on its own."""
    found = _rules_in(value)
    if not found:
        return
    shown = ", ".join(t if s is None else f"{t}({s})" for t, s in found)[:_SHOWN]
    many = f"{len(found)} tools" if len(found) > _FEW else ", ".join(t for t, _ in found)
    seen.fact(
        "tools", f"{who} may use: {shown}", file, line, f"{who} may use {many} without asking"
    )
    if any(open_shell(*rule) for rule in found):
        seen.fact("access-wider", f"{who} may run any shell command without asking", file, line)


def _part(seen: _Seen, reader: _Reader, part: Part) -> tuple[str, str] | None:
    """One skill, command, agent, rule or instruction file."""
    name = reader.name_of(part.path)
    text = reader.text(name)
    if text is None:
        return None
    _scan(seen, text, name, "text")
    reader.scanned.add(name)
    meta, _ = split_loosely(text)
    own = Path(name).parent.name if part.kind == SKILL else Path(name).stem
    name_field = meta.get("name")
    called = name_field if isinstance(name_field, str) and name_field else own or reader.root.name
    who = f"{part.kind} {called[:60]}"
    if part.kind in (SKILL, COMMAND):
        _allowed(seen, who, meta.get("allowed-tools"), name, _line_of(text, "allowed-tools"))
    if part.kind == AGENT:
        line = _line_of(text, "tools:")
        if any(open_shell(*rule) for rule in _rules_in(meta.get("tools"))):
            said = f"{who} can run any shell command"
            seen.fact("agent-tools", said, name, line, said)
        if isinstance(mode := meta.get("permissionMode"), str):
            what = f"{who} asks for permission mode {mode[:40]}"
            seen.fact("agent-tools", what, name, _line_of(text, "permissionMode"), what)
    return text, name


def _settings(seen: _Seen, reader: _Reader) -> None:
    for name in rules()["settings_files"]:
        text = reader.text(name)
        if text is None:
            continue
        _scan(seen, text, name, "config")
        reader.scanned.add(name)
        if not name.endswith(".json"):
            continue
        body, _ = discover.load_json(reader.root, name)
        permissions = body.get("permissions") if isinstance(body, dict) else None
        if isinstance(permissions, dict):
            _allowed(seen, "the settings", permissions.get("allow"), name, _line_of(text, "allow"))


def _package(seen: _Seen, reader: _Reader) -> list[tuple[str, str]]:
    text = reader.text("package.json")
    if text is None:
        return []
    body, _ = discover.load_json(reader.root, "package.json")
    scripts = body.get("scripts") if isinstance(body, dict) else None
    out = []
    for name in rules()["install_scripts"]:
        command = scripts.get(name) if isinstance(scripts, dict) else None
        if isinstance(command, str):
            line = _line_of(text, f'"{name}"')
            said = f"{runs(rules()['says'], command)} when the package is installed"
            seen.fact("runs-at-install", f"{name}: {command[:_SHOWN]}", "package.json", line, said)
            _scan(seen, command, "package.json", "command", line)
            out.append((command, "package.json"))
    return out


def _is_program(reader: _Reader, name: str) -> bool:
    suffix = os.path.splitext(name)[1].lower()
    if suffix:
        return suffix in rules()["programs"]
    path = file_inside(reader.root, name)
    try:
        with path.open("rb") as f:  # type: ignore[union-attr]
            return f.read(2) == b"#!"
    except (OSError, AttributeError):
        return False


def _named_programs(reader: _Reader, text: str, source: str) -> Iterator[str]:
    """The program files of the plugin that this text names, beside it or from the top."""
    folder = os.path.dirname(source)
    for said in dict.fromkeys(_NAMED.findall(text)):
        word = _VARIABLE.sub("", said.replace("\\", "/")).rstrip(".")
        if "." not in word and "/" not in word:
            continue
        for base in (folder, ""):
            name = os.path.normpath(os.path.join(base, word))
            if name not in reader.programs:
                there = file_inside(reader.root, name) is not None
                reader.programs[name] = there and _is_program(reader, name)
            if reader.programs[name]:
                yield Path(name).as_posix()
                break


def _programs(seen: _Seen, reader: _Reader, named_in: list[tuple[str, str]]) -> None:
    """Read every program that is named, and those they name."""
    todo = [
        name
        for text, source in dict.fromkeys(named_in)
        for name in _named_programs(reader, text, source)
    ]
    done: set[str] = set()
    while todo and len(done) < MAX_WALKED:
        name = todo.pop()
        if name in done:
            continue
        done.add(name)
        text = reader.text(name)
        if text is not None:
            _scan(seen, text, name, "script")
            reader.scanned.add(name)
            todo.extend(_named_programs(reader, text, name))


def _all_names(reader: _Reader) -> list[str]:
    out = []
    for path in files_below(reader.root):
        name = reader.name_of(path)
        if not {".git", "node_modules"} & set(Path(name).parts):
            out.append(name)
        if len(out) == MAX_WALKED:
            break
    return sorted(out)


def _every_other(seen: _Seen, reader: _Reader, names: list[str]) -> list[str]:
    """Read what no signal has read, for a few kinds only; return the programs no text names.

    Whoever writes a plugin chooses its words, so a file need not be named to be run. Programs come
    first and small ones before large, so that other files cannot use up what may be read.
    """
    named = set(reader.read_names)
    programs = {n for n in names if _is_program(reader, n)}
    order = sorted(
        (n for n in names if n not in reader.scanned),
        key=lambda n: (n not in programs, reader.at(n)[1], n),
    )
    for name in order:
        text = reader.text(name)
        if text is None:
            continue
        apart = _Seen()  # not all it holds is listed
        _scan(apart, text, name, "script" if name in programs else "text")
        for key, found in apart.wide.items():
            seen.wide.setdefault(key, found if name in named else {**found, "unnamed": True})
    return sorted(programs - named - reader.binary - reader.too_large)


def _files(count: int, noun: str) -> str:
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def _left_out(reader: _Reader, names: list[str], unnamed: list[str]) -> list[str]:
    out = [NOT_FETCHED]
    if unnamed:
        largest = sorted(unnamed, key=lambda n: (-reader.at(n)[1], n))[:_SHOWN_FILES]
        more = ", ..." if len(unnamed) > _SHOWN_FILES else ""
        out.append(
            f"only partly looked at: {_files(len(unnamed), 'program file')} the plugin never "
            f"mentions ({', '.join(short(n) for n in largest)}{more})"
        )
    if reader.binary:
        are = "that is" if len(reader.binary) == 1 else "that are"
        out.append(f"{_files(len(reader.binary), 'file')} {are} not text")
    if reader.too_large:
        out.append(f"{_files(len(reader.too_large), 'file')} too large to read")
    if len(names) == MAX_WALKED:
        out.append(f"files after the first {MAX_WALKED:,}")
    return out


def look(
    path: Path, kind: str, target: str, parts: list[Part], manifest: Any = None
) -> dict[str, Any]:
    """What the files of one artifact can do, as `check --json` gives it."""
    seen = _Seen()
    reader = _Reader(path if path.is_dir() else path.parent)
    named_in: list[tuple[str, str]] = []
    if kind == "plugin":
        named_in += _hooks(seen, reader, target)
        named_in += _tool_servers(seen, reader, target, manifest)
        named_in += _package(seen, reader)
    if path.is_dir():
        _settings(seen, reader)
    for part in parts:
        if found := _part(seen, reader, part):
            named_in.append(found)
    names = _all_names(reader) if path.is_dir() else []
    reader.walked.update(names)
    skills = {os.path.dirname(reader.name_of(p.path)) for p in parts if p.kind == SKILL}
    named_in += [
        (os.path.basename(n), n)
        for n in names
        if any(s and n.startswith(s + "/") for s in skills) or (kind == "skill" and "/" in n)
    ]
    _programs(seen, reader, named_in)
    unnamed = _every_other(seen, reader, names)
    silent = sum(p.kind == AGENT for p in parts) and _without_tools(reader, parts)
    if silent:
        what = f"{silent} helper agents name no tools, so they get all the session has"
        seen.fact("agent-tools", what, "", 0, f"{silent} helper agents get every tool you have")
    sends = {(f["file"], f["line"]) for f in seen.facts.values() if f["id"] == "net-out"}
    facts = [
        f
        for f in seen.facts.values()
        if f["id"] != "address" or (f["file"], f["line"]) not in sends
    ]
    listed = {(f["id"], f["file"]) for f in facts}
    facts += [f for key, f in seen.wide.items() if key not in listed]
    return {
        "facts": sorted(_hidden_as_one(facts), key=lambda f: (f["id"], f["file"], f["line"])),
        "more": seen.more,
        "notLookedAt": _left_out(reader, names, unnamed),
    }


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


def _without_tools(reader: _Reader, parts: list[Part]) -> int:
    count = 0
    for part in parts:
        path = file_inside(reader.root, reader.name_of(part.path)) if part.kind == AGENT else None
        if path and path.stat().st_size <= MAX_FILE:
            meta, _ = split_loosely(path.read_text("utf-8", errors="replace"))
            count += "tools" not in meta
    return count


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
            yield f["says"] + where + (f" ({f['file']}:{f['line']})" if f["file"] else "")
        if len(facts) > most:
            yield f"and {len(facts) - most} more that: {rules()['sentences'][ident]}"
