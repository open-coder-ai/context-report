"""Would this hook start? Answered by reading its command, without running anything.

The answer is a fact of the plugin alone: it never looks at which programs this machine has, so it
is the same wherever it is recomputed. A command this module cannot follow is `UNKNOWN`, never a
guess.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from context_report.produce.discover import Hook, layout, starts_in_plugin, user_setting
from context_report.produce.findings import Finding, problem
from context_report.produce.paths import file_inside, holds_something, inside, why_not

STARTS, BROKEN, UNKNOWN = "starts", "broken", "unknown"

#: Programs whose first plain argument is the script they run.
_INTERPRETERS = re.compile(
    r"(?:python[\d.]*|node|nodejs|bun|deno|bash|sh|zsh|dash|ksh|fish|ruby|perl|php|pwsh|tsx|uv)"
    r"(?:\.exe)?"
)
#: Interpreter switches that take no value and leave the script as the next word.
_HARMLESS_OPTIONS = frozenset({"-u", "-I", "-E", "-B", "-S", "-s", "--"})
_SUBCOMMANDS = frozenset({"run", "test", "task", "x"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)
#: Syntax that makes a command more than one program with arguments.
_SHELL_SYNTAX = re.compile(r"[;|&<>()\n]")
_SUBSTITUTION = re.compile(r"\$\(|`")
#: An ending that hides how the command went, and changes nothing about whether it starts.
_ENDING = re.compile(r"\s*(?:\|\|\s*(?:true|:|exit 0)|\d?>>?\s*(?:/dev/null|&\d))\s*;?\s*\Z")
#: What ends or escapes, by where the reader is: outside quotes, or inside either kind. A backslash
#: means nothing inside single quotes.
_QUOTE_MARKS = {
    "": re.compile(r"\\.|['\"]", re.DOTALL),
    "'": re.compile(r"'"),
    '"': re.compile(r'\\.|"', re.DOTALL),
}
_LONGEST_COMMAND = 10_000  #: splitting one into words takes time squared in its length
_EXEC_BITS = 0o111
_NODE_LIKE = frozenset({"node", "nodejs", "bun", "deno", "tsx"})
_NODE_SUFFIXES = (".js", ".json", ".node")
_OTHER_SUFFIXES = (*_NODE_SUFFIXES, ".ts", ".tsx", ".mjs", ".cjs", ".mts")
#: Stands for the plugin's root while a command is split: no spaces, whatever the checkout's path.
_PLACEHOLDER = "/@plugin@"


@dataclass(frozen=True)
class Resolution:
    """`status` for one hook; `detail` says why; `finding` is set only when it is broken."""

    status: str
    detail: str
    finding: Finding | None = None
    #: The system itself starts the script, so it needs permission; no interpreter is named.
    direct: bool = False


#: What a command for Windows is likely to start; any other file it names may be one it writes.
_WINDOWS_SCRIPTS = (".ps1", ".cmd", ".bat", ".exe", ".sh", ".py", ".js", ".mjs", ".cjs", ".ts")


_LOOKS_FIRST = re.compile(r"\bTest-Path\b|\bif\s+(?:/i\s+)?(?:not\s+)?exist\b", re.IGNORECASE)
#: The whole of a finding that rests on what Windows does not keep: see `_not_runnable`.
UNIX_ONLY = re.compile(
    r"[A-Za-z]+ hook \d+ can't start: .+ has (?:no execute permission"
    r"|Windows line endings, so its `#!` line names no program"
    r"|no `#!` line, so the system does not know what runs it)"
)


def _unknown(detail: str) -> Resolution:
    return Resolution(UNKNOWN, detail)


def _broken(hook: Hook, detail: str, fix: str) -> Resolution:
    message = f"{hook.event} hook {hook.index + 1} can't start: {detail}"
    return Resolution(BROKEN, detail, problem(hook.source, message, fix))


def _unquoted(command: str) -> str:
    """The command without its quoted parts. One pass, whatever the text."""
    out, quote, start, at = [], "", 0, 0
    while mark := _QUOTE_MARKS[quote].search(command, at):
        at = mark.end()
        c = mark.group()
        if quote and c == quote:
            quote, start = "", at
        elif not quote and c in "'\"":
            out.append(command[start : mark.start()])
            quote = c
    return "".join(out) + ("" if quote else command[start:])


def _shown(hook: Hook) -> str:
    """The command without an ending such as `2>/dev/null || true`."""
    command = hook.command
    while hook.argv is None and (ending := _ENDING.search(command[-200:])):
        command = command[: len(command) - len(ending.group())]
    return command


def _is_compound(hook: Hook) -> bool:
    """More than one program with arguments, so only a shell can say what it does."""
    if hook.argv is not None:
        return False
    command = _shown(hook)
    return bool(_SHELL_SYNTAX.search(_unquoted(command)) or _SUBSTITUTION.search(command))


def _script_argument(args: list[str], interpreter: str) -> str | None:
    """The script an interpreter would run; None when an option such as `-c` decides instead."""
    rest = [a for a in args if a not in _HARMLESS_OPTIONS]
    if interpreter == "uv" and rest[:1] != ["run"]:
        return None
    if rest[:1] == ["run"]:  # `bun run x.ts` names a file; `bun run build` a script of package.json
        named = [a for a in rest[1:] if not a.startswith("-")][:1]
        return named[0] if named and named[0].endswith((*_OTHER_SUFFIXES, ".py")) else None
    if not rest or rest[0].startswith("-") or rest[0] in _SUBCOMMANDS:
        return None
    return rest[0]


def _not_runnable(script: Path, name: str, *, by_shell: bool) -> tuple[str, str] | None:
    """Why the system would refuse to start this file directly, and the fix; None if it starts.

    A shell runs a file without a `#!` line itself; started directly, nothing does.
    """
    if os.name == "nt":
        return None  # it uses neither the permission nor the `#!` line, which git may change
    if not script.stat().st_mode & _EXEC_BITS:
        return (
            f"{name} has no execute permission",
            f"run `chmod +x {name}` and commit it (`git add --chmod=+x {name}`), "
            "or name an interpreter in the command",
        )
    with script.open("rb") as f:
        first = f.read(256).split(b"\n")[0] + b"\n"
    if first.startswith(b"#!") and first.endswith(b"\r\n"):
        return (
            f"{name} has Windows line endings, so its `#!` line names no program",
            "save the script with LF line endings",
        )
    if not by_shell and not first.startswith(b"#!") and b"\0" not in first:
        return (
            f"{name} has no `#!` line, so the system does not know what runs it",
            "start the script with one, such as `#!/bin/sh`",
        )
    return None


def _is_program_folder(script: Path, interpreter: str) -> bool:
    """A folder the interpreter runs as a program: Python's `__main__.py`, Node's package."""
    if interpreter.startswith("python"):
        return (script / "__main__.py").is_file()
    return interpreter in _NODE_LIKE and any(
        (script / f).is_file() for f in ("package.json", "index.js", "index.json", "index.node")
    )


def _with_known_suffix(script: Path, interpreter: str) -> bool:
    """Node also finds `guard.js` when the command says `guard`; the others find more."""
    if interpreter not in _NODE_LIKE:
        return False
    suffixes = _NODE_SUFFIXES if interpreter in ("node", "nodejs") else _OTHER_SUFFIXES
    return any(file_inside(script.parent, script.name + s) for s in suffixes)


def _in_plugin(hook: Hook, subject: Path, relative: str, interpreter: str | None) -> Resolution:
    """A script named through the plugin's own root variable, run directly or by `interpreter`."""
    if "$" in relative:
        return _unknown(f"`{relative}` depends on a variable this check does not know")
    script = inside(subject, relative)
    name = script.relative_to(subject.resolve()).as_posix() if script else relative
    if script is None:
        fault = (f"its script {why_not(subject, relative)}", "put the script in the plugin")
    elif not holds_something(script) and not (
        interpreter and _with_known_suffix(script, interpreter)
    ):
        fault = (f"{name} does not exist", "add the script or correct its path")
    elif script.is_dir() and not (interpreter and _is_program_folder(script, interpreter)):
        fault = (f"{name} is a folder, not a script", "name the script itself")
    else:
        by_shell = hook.argv is None
        fault = None if interpreter else _not_runnable(script, name, by_shell=by_shell)
    if fault:
        return _broken(hook, *fault)
    return Resolution(STARTS, f"{name} is in the plugin", direct=interpreter is None)


def _elsewhere(
    hook: Hook, subject: Path, script: str, interpreter: str | None, target: str
) -> Resolution:
    """A script that is not named through the plugin's own root variable."""
    if "$" in script or script.startswith("~"):
        return _unknown(f"`{script}` depends on a variable this check does not know")
    if script.startswith("/"):
        return _unknown(f"`{script}` is on the user's machine, not in the plugin")
    info = layout(target) or {}
    in_plugin = file_inside(subject, script) is not None
    if "/" not in script and not (interpreter and in_plugin):  # a bare program is looked up on PATH
        return _unknown(f"it needs `{script}` to be installed on the user's machine")
    known_folder = info.get("hook_folder") is not None
    if in_plugin and known_folder and not starts_in_plugin(target, hook.event):
        fixed = f'"${{{info["root_var"]}}}/{script.removeprefix("./")}"'
        return _broken(
            hook,
            f"`{script}` is a relative path, looked up in whatever folder the session is in",
            f"write it as {fixed}",
        )
    return _unknown(f"`{script}` is looked up in the folder the hook starts in")


def _words(hook: Hook, root_vars: list[str]) -> list[str]:
    """The command's words: the plugin root as a placeholder, leading assignments dropped."""

    def rooted(text: str) -> str:
        for var in root_vars:
            text = text.replace("${" + var + "}", _PLACEHOLDER)
            if hook.argv is None:  # only a shell knows the form without braces
                text = re.sub(rf"\${var}(?![A-Za-z0-9_])", _PLACEHOLDER, text)
        return text

    if hook.argv is not None:
        return [rooted(w) for w in hook.argv]
    try:
        words = shlex.split(rooted(_shown(hook)))
    except ValueError:  # an unclosed quote
        return []
    while words and _ASSIGNMENT.fullmatch(words[0]):
        words.pop(0)
    return words


def splits_on_a_space(hook: Hook, target: str) -> bool:
    """Whether the shell would cut the plugin's folder in two if its path held a space."""
    if hook.argv is not None or len(hook.command) > _LONGEST_COMMAND:
        return False
    names = "|".join(map(re.escape, (layout(target) or {}).get("root_vars", [])))
    bare = _unquoted(hook.command) if names else ""
    return bool(names and re.search(rf"\$(?:\{{(?:{names})\}}|(?:{names})(?![A-Za-z0-9_]))", bare))


def windows_scripts(command: str, target: str) -> list[str]:
    """The plugin's own scripts that a command for Windows names, in PowerShell's or cmd's way."""
    names = "|".join(map(re.escape, (layout(target) or {}).get("root_vars", [])))
    if not names or len(command) > _LONGEST_COMMAND or _LOOKS_FIRST.search(command):
        return []  # it copes with a script that is not there
    root = rf"(?:\$\{{(?:env:)?(?:{names})\}}|\$env:(?:{names})(?!\w)|%(?:{names})%)"
    found = re.finditer(rf"(>\s*[\"']?)?{root}[\\/]([\w.\\/-]+)", command, re.IGNORECASE)
    scripts = [m[2].replace("\\", "/") for m in found if not m[1]]  # `>`: a file it writes
    return list(dict.fromkeys(s for s in scripts if s.lower().endswith(_WINDOWS_SCRIPTS)))


def resolve(  # noqa: PLR0911 -- one return per kind of command
    hook: Hook, subject: Path, target: str
) -> Resolution:
    """Whether `hook` can start from any folder, as far as the plugin's own files can tell."""
    info = layout(target) or {}
    setting = user_setting(target)
    if setting in hook.command:
        if hook.argv is None:
            return _broken(
                hook,
                f"{target} refuses a shell command that holds a user setting (`{setting}...}}`)",
                "give the program in `command` and the setting in `args`",
            )
        return _unknown("it needs a setting that the user gives")
    if len(hook.command) > _LONGEST_COMMAND:
        return _unknown("its command is too long to judge by reading")
    if _is_compound(hook):
        return _unknown("its command is a shell script of its own, which only a run can test")
    words = _words(hook, info.get("root_vars", []))
    if not words:
        return _unknown("its command could not be read")
    program = words[0]
    base_name = program.rsplit("/", 1)[-1].removesuffix(".exe")
    interpreter = base_name if _INTERPRETERS.fullmatch(base_name) else None
    script = _script_argument(words[1:], interpreter) if interpreter else program
    if script is None:
        return _unknown(f"what `{program}` runs is decided by its options")
    relative = None
    if script.startswith(_PLACEHOLDER + "/"):
        relative = script.removeprefix(_PLACEHOLDER).lstrip("/")
    elif script.startswith(("./", "../")) and starts_in_plugin(target, hook.event):
        relative = script
    if relative is not None:
        return _in_plugin(hook, Path(subject), relative, interpreter)
    return _elsewhere(hook, Path(subject), script, interpreter, target)
