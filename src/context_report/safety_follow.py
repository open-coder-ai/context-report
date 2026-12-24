"""From a command or a program to the files of the plugin it runs or loads."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

from context_report import safety_reader as why
from context_report.produce.paths import file_inside, inside
from context_report.safety_reader import MAX_WALKED, Reader
from context_report.safety_scan import Seen, is_shell, scan

_NAMED = re.compile(r"[\w.${}~@/\\-]{1,200}")
_VARIABLE = re.compile(r"^(?:\$\{?[A-Za-z_]\w{0,60}\}?|\.)/")
#: The plugin's own folder, and the folder of the script itself, as they are written.
_HERE = re.compile(
    r"\$\{?(?:CLAUDE_PLUGIN_ROOT|PLUGIN_ROOT|CURSOR_PLUGIN_ROOT|COPILOT_PLUGIN_ROOT|extensionPath)"
    r"\}?|%CLAUDE_PLUGIN_ROOT%|\$env:(?:CLAUDE_)?PLUGIN_ROOT"
    r"|\$\(\s*dirname\s+[^)]{0,60}\)|\$\{BASH_SOURCE%/\*\}|\$\{0%/\*\}|\$PSScriptRoot"
)
#: Folders a command may name that are not the plugin's: what runs from them is not in it.
_ELSEWHERE = re.compile(r"\$\{?(?:CLAUDE_PLUGIN_DATA|PLUGIN_DATA|CLAUDE_PROJECT_DIR|HOME)\b|^~")
_INTERPRETER = re.compile(
    r"(?:^|[\s;&|(`])(?:\S{0,60}/)?"
    r"(sh|bash|zsh|dash|ksh|source|\.|python[23]?(?:\.\d{1,2})?|node|nodejs|deno\s+run|bun\s+run|bun"
    r"|ruby|perl|php|pwsh|powershell)(?=\s)"
    r"((?:\s+-[\w=:.-]{1,40}){0,8})\s+([^\s;&|()<>]{1,300})"
)
_FED = re.compile(r"(?:<\s*|\bcat\s+)([^\s;&|()<>]{1,300})")
_STARTS = re.compile(
    r"(?:^|[;&|(])[ \t]{0,40}(?:(?:exec|sudo|nohup|env)[ \t]{1,40})?([^\s;&|()<>]{1,300})",
    re.MULTILINE,
)
_JS_LOAD = re.compile(
    r"(?:\brequire\s*\(\s*|\bimport\s*\(\s*|\bfrom\s+|^[ \t]{0,40}import[ \t]{1,40})"
    r"[\"']([^\"'\n]{1,200})[\"']",
    re.MULTILINE,
)
_JS_BUILT = re.compile(r"\b(?:require|import)\s*\(\s*(?![\"'\s)])[\w$`]")
_PY_LOAD = re.compile(
    r"^[ \t]{0,40}(?:from[ \t]+([\w.]{1,100})[ \t]+import[ \t]+([\w ,]{1,200})"
    r"|import[ \t]+([\w., ]{1,200}))",
    re.MULTILINE,
)
_JS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")


def _plain(command: str) -> str:
    """The command with the plugin's folder written as `.` and no quotes around words."""
    return _HERE.sub(".", command).replace('"', "").replace("'", "").replace("\\", "/")


def _resolve(reader: Reader, word: str, source: str) -> str | None:
    """The plugin's file this word names, beside the file that says it or from the top."""
    word = _VARIABLE.sub("", word).rstrip(".,:")
    if not word or "$" in word or word.startswith(("/", "~")):
        return None
    # a settings file's commands start from the plugin's folder, not from the file's
    beside = "" if source.endswith((".json", ".toml")) else os.path.dirname(source)
    for base in (beside, ""):
        name = os.path.normpath(os.path.join(base, word))
        if file_inside(reader.root, name) is not None:
            return Path(name).as_posix()
        if os.path.islink(reader.root / name) and inside(reader.root, name) is None:
            reader.not_read(Path(name).as_posix(), why.LEAVES)
    return None


def run_by(reader: Reader, command: str, source: str, *, direct: bool) -> Iterator[str]:
    """The files a command runs, whatever they are called. `direct` is a command the client runs
    itself, where a name that is only built while running is said."""
    text = _plain(command)
    said = [(m[3], m[1]) for m in _INTERPRETER.finditer(text) if not _inline(m[2])]
    said += [(m[1], "") for m in _STARTS.finditer(text) if "/" in m[1]]
    if re.search(r"\|\s*(?:ba|z|da)?sh\b|\b(?:ba|z|da)?sh\s+(?:-s\s+)?<", text):
        said += [(m[1], "sh") for m in _FED.finditer(text)]
    for word, interpreter in dict.fromkeys(said):  # asked of the file system once
        if interpreter.startswith("python") and "-m " in f"{command} " and "/" not in word:
            word = word.replace(".", "/") + ".py"  # noqa: PLW2901 -- `-m` names a module
        if name := _resolve(reader, word, source):
            yield name
        elif direct and interpreter and "$" in word and not _ELSEWHERE.search(word):
            reader.not_read(source, why.BUILT_NAME)


def _inline(flags: str) -> bool:
    """Whether the words after the interpreter are the program itself, not a file."""
    return any(f in ("-c", "-e", "--eval", "-Command", "-p") for f in flags.split())


def _named(reader: Reader, text: str, source: str) -> Iterator[str]:
    """The program files of the plugin that this text names."""
    folder = os.path.dirname(source)
    for said in dict.fromkeys(_NAMED.findall(text)):
        word = _VARIABLE.sub("", said.replace("\\", "/")).rstrip(".")
        if "." not in word and "/" not in word:
            continue
        for base in (folder, ""):
            name = os.path.normpath(os.path.join(base, word))
            if name not in reader.programs:
                there = file_inside(reader.root, name) is not None
                reader.programs[name] = there and reader.is_program(name)
            if reader.programs[name]:
                yield Path(name).as_posix()
                break


def _module(reader: Reader, base: str, suffixes: tuple[str, ...]) -> str | None:
    for end in suffixes:
        name = os.path.normpath(base + end)
        if file_inside(reader.root, name) is not None:
            return Path(name).as_posix()
    return None


def _js_file(reader: Reader, base: str) -> str | None:
    """What `require` takes for this path: the file, or the folder's main or index."""
    ends = ("", *_JS, ".json")
    if found := _module(reader, base, ends):
        return found
    manifest = os.path.normpath(os.path.join(base, "package.json"))
    text = reader.text(manifest, added=True) or ""
    main = re.search(r'"main"\s*:\s*"([^"\n]{1,200})"', text)
    if main and (found := _module(reader, os.path.join(base, main[1]), ends)):
        return found
    return _module(reader, os.path.join(base, "index"), _JS)


def _packaged(reader: Reader, said: str, folder: str) -> str | None:
    """A module by its name, from the bundled packages nearest to the file that asks."""
    parts = Path(folder).parts
    for depth in range(len(parts), -1, -1):
        base = os.path.join(*parts[:depth], "node_modules", said)
        if inside(reader.root, base) is not None and (found := _js_file(reader, base)):
            return found
    return None


def _python(reader: Reader, text: str, folder: str) -> Iterator[str]:
    """The plugin's modules a Python program imports."""
    for dotted, imported, plain in _PY_LOAD.findall(text):
        names = [dotted] if dotted else [p.split(" as ")[0] for p in plain.split(",")]
        names += [f"{dotted}.{p.split(' as ')[0].strip()}" for p in imported.split(",") if p]
        for said in (n.strip() for n in names):
            up = len(said) - len(said.lstrip("."))
            path = said.lstrip(".").replace(".", "/")
            for start in [os.path.join(folder, *[".."] * (up - 1))] if up else [folder, ""]:
                base = os.path.join(start, path) if path else start
                if found := _module(reader, base, (".py", "/__init__.py")):
                    yield found


def loaded_by(reader: Reader, text: str, source: str, *, packages: int) -> Iterator[str]:
    """The files of the plugin this program loads: modules beside it and bundled packages."""
    folder = os.path.dirname(source)
    suffix = os.path.splitext(source)[1].lower()
    if suffix == ".py" or (not suffix and "python" in text[:80]):
        yield from _python(reader, text, folder)
        return
    for said in _JS_LOAD.findall(text):
        if said.startswith("."):
            found = _js_file(reader, os.path.join(folder, said))
        elif said.startswith(("node:", "/")):
            continue
        else:
            found = _packaged(reader, said, folder) if packages else None
        if found and not found.endswith(".json"):
            yield found
    if packages and suffix in _JS and _JS_BUILT.search(text):
        reader.not_read(source, why.BUILT_NAME)


def read_programs(  # noqa: PLR0913, PLR0917 -- what each kind of source gave
    seen: Seen,
    reader: Reader,
    named_in: list[tuple[str, str]],
    named_new: list[tuple[str, str]],
    run_files: list[str],
    packages: int,
) -> None:
    """Read whole every program that is run or named, and those they name, run or load.

    First those the earlier sources name, then those only the newly read ones lead to.
    """
    todo = [n for text, source in dict.fromkeys(named_in) for n in _named(reader, text, source)]
    later = [n for text, source in dict.fromkeys(named_new) for n in _named(reader, text, source)]
    later += run_files
    done: set[str] = set()
    for added in (False, True):
        todo = todo if not added else later
        while todo and len(done) < MAX_WALKED:
            name = todo.pop()
            if name in done:
                continue
            done.add(name)
            reader.runs.add(name)
            text = reader.text(name, added=added)
            if text is None:
                continue
            new = added or name in reader.nul
            scan(seen, text, name, "script", added=new)
            if not new:
                reader.scanned.add(name)
            if "node_modules" not in Path(name).parts:  # a package's text names files of its own
                todo.extend(_named(reader, text, name))
            found = list(loaded_by(reader, text, name, packages=packages))
            if is_shell(name, text):  # elsewhere a listed name is no file that is run
                found += run_by(reader, text, name, direct=False)
            later.extend(found)
    todo = later
    for name in todo:
        if name not in done:
            reader.not_read(name, why.TOO_MANY)
