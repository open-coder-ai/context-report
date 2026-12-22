"""Did this hook start at all? Told from what a shell or an interpreter says when it cannot.

An exit code alone does not say: a script that ran and then missed a program also ends with 127, and
one that says "entry not found" and refuses ends with 2. So the words must be an interpreter's own,
and they must be about the hook's own program or script, not about what that script looked for.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from context_report.produce.start import NOT_EXECUTABLE, NOT_FOUND, NotStarted

_SHELL = r"(?:\S*/)?(?:sh|bash|dash|zsh|ksh)"
_LINE = r"(?: (?:line )?\d+:)?"
_WHY = (
    r"(?:No such file(?: or directory)?|(?:command )?not found|Permission denied|Is a directory"
    r"|cannot execute.*|bad interpreter.*)"
)
_BY_CD = re.compile(
    rf"^{_SHELL}:{_LINE} cd: (?:can't cd to )?(?P<name>.+?)(?:: No such file or directory)?$", re.M
)
#: A shell about the command it was given. A script's own shell names the script first instead.
_BY_SHELL = re.compile(
    rf"^{_SHELL}:{_LINE}(?: \.:)? (?P<opens>(?:cannot|can't) open )?(?P<name>\S.*?): {_WHY}\s*$",
    re.M,
)
_BY_ZSH = re.compile(
    r"^zsh:(?:\d+:)? (?:command not found|no such file or directory|permission denied"
    r"|(?P<opens>can't open input file)): (?P<name>.+)$",
    re.M,
)
_BY_INTERPRETER = tuple(
    re.compile(p, re.M)
    for p in (
        r"^\S*python\S*: can't open file (?P<q>['\"])(?P<name>.+?)(?P=q):",
        r"^\S*python\S*: can't find '__main__' module in (?P<q>['\"])(?P<name>.+?)(?P=q)",
        r'^Can\'t open perl script "(?P<name>.+?)":',
        r"^ruby: No such file or directory -- (?P<name>.+?) \(LoadError\)",
        r"^Could not open input file: (?P<name>.+)$",  # php
        r'^error: Module not found "(?:file://)?(?P<name>.+?)"',  # bun, deno
        r"^error: Failed to spawn: `(?P<name>.+?)`",  # uv
        # timeout, nice, nohup and the like, about the program they were given
        r"^(?:\S*/)?(?:timeout|nice|nohup|xargs|setsid|stdbuf|ionice): "
        r"(?:failed to (?:run|execute) (?:command )?)?['\u2018]?(?P<name>.+?)['\u2019]?: "
        r"(?:No such file or directory|Permission denied)$",
        # Node says the same for a missing dependency, but then names what required it.
        r"^Error: Cannot find module '(?P<name>.+?)'"
        r"(?=[\s\S]*requireStack: \[(?:\]|\s*'internal/preload'))",
    )
)
_BY_ENV = re.compile(
    r"^(?:\S*/)?env: ['\u2018]?(?P<name>.+?)['\u2019]?: No such file or directory\s*$",
    re.M,  # some versions add a line of advice
)
_SYNTAX = re.compile(
    rf"^(?P<who>{_SHELL}|\S+):(?: -c:)? (?:line )?\d+: "
    r"(?:[Ss]yntax error|unexpected EOF|Bad substitution|\S+: bad substitution)",
    re.M,
)
_PARTS = re.compile(r"&&|\|\||[;|&\n]")
#: What may stand beside a program without being the hook's work.
_BESIDE = frozenset({"true", ":", "exit", "cat", "echo", "printf", "cd", "set", "export", "test"})


def _given(command: str, argv: tuple[str, ...] | None) -> str:
    """Every word of the command, its variables filled in and its escaped spaces plain."""
    text = os.path.expandvars(command if argv is None else "\n".join(argv))
    return text + "\n" + text.replace("\\", "")


def _names(given: str, name: str) -> bool:
    """Whether the command has this name as a word of its own, not as a part of a longer one."""
    return bool(re.search(rf"(?<![\w.-]){re.escape(os.path.basename(name))}(?![\w.-])", given))


def _own_script(given: str, root: Path) -> Path | None:
    """A script in the plugin that the command names and that is there: it is what then speaks."""
    for base in dict.fromkeys((str(root), str(root.resolve()))):
        for found in re.finditer(re.escape(base) + r"/([^\"'\n;|&<>]+)", given):
            words = found[1].split(" ")
            for n in range(len(words), 0, -1):  # a name may hold spaces, or an argument may follow
                path = Path(base, " ".join(words[:n]).strip())
                if path.is_file():
                    return path
    return None


def _is_only_input(given: str, name: str) -> bool:
    """A file the command reads or sources, which it may do well without."""
    before = r"(?:<\s*|(?:^|[\s;&|\"'])(?:\.|source)\s+)[\"']?[^\s\"';|&]*"
    return bool(re.search(before + re.escape(os.path.basename(name)), given))


def _is_all_there_is(command: str, name: str) -> bool:
    """Whether nothing else in the command could have done the hook's work."""
    firsts = [part.split()[0] for part in _PARTS.split(command) if part.split()]
    return all(f in _BESIDE or os.path.basename(f.strip("'\"")) == name for f in firsts)


def missing(
    proc: subprocess.CompletedProcess[str], command: str, argv: tuple[str, ...] | None, root: Path
) -> str | None:
    """What this hook could not start for want of, or None when it started.

    The name is empty when it did not start and nothing says for want of what.
    """
    if isinstance(proc, NotStarted):
        return ""
    code, stderr = proc.returncode, proc.stderr or ""
    given = _given(command, argv)
    own = _own_script(given, root)
    never = code in (NOT_FOUND, NOT_EXECUTABLE)
    for pattern in (_BY_CD, _BY_SHELL, _BY_ZSH, *_BY_INTERPRETER):
        for said in pattern.finditer(stderr):
            name = said["name"].split(": ")[0].strip("'\"")
            in_plugin = name.startswith((f"{root}/", f"{root.resolve()}/"))
            if not _names(given, name) and (own or not in_plugin or code == 0):
                continue  # something the hook's own script looked for
            by_shell = pattern in (_BY_SHELL, _BY_ZSH)
            if by_shell and "/" not in name and not said["opens"]:  # a program, not a script
                if never or _is_all_there_is(command, name):
                    return name
                continue  # one of several; the rest went on without it
            if code != 0:
                return name
            hidden = in_plugin or not name.startswith("/")
            if hidden and pattern is not _BY_CD and not _is_only_input(given, name):
                return name
    if (
        own is None
        and code != 0
        and any(_by_the_commands_shell(m) for m in _SYNTAX.finditer(stderr))
    ):
        return ""  # the shell could not read the command itself
    return _silently_missing(stderr, own) if never else None


def _by_the_commands_shell(said: re.Match[str]) -> bool:
    return re.fullmatch(_SHELL, said["who"]) is not None


def _silently_missing(stderr: str, own: Path | None) -> str | None:
    """For an exit code by which a shell says that something did not start."""
    by_env = _BY_ENV.match(stderr)  # a `#!/usr/bin/env x` line names a program that is not here
    if own is None:
        return by_env["name"] if by_env else (None if stderr.strip() else "")
    with own.open("rb") as f:
        first = f.readline(256).decode("utf-8", "replace")
    named = by_env is not None and first.startswith("#!") and _names(first, by_env["name"])
    return by_env["name"] if by_env and named else None


def ended_by_a_fault(
    proc: subprocess.CompletedProcess[str], command: str, argv: tuple[str, ...] | None, root: Path
) -> bool:
    """Whether a shell or interpreter gave up, whatever the exit code looks like.

    One that cannot read a script, or cannot find a file of the plugin that the script starts, often
    ends with 2, by which a hook refuses an action.
    """
    if proc.returncode == 0:
        return False
    given, stderr = _given(command, argv), proc.stderr or ""
    folders = (f"{root}/", f"{root.resolve()}/")
    lost = (m["name"] for p in (_BY_SHELL, _BY_ZSH, *_BY_INTERPRETER) for m in p.finditer(stderr))
    return any(name.startswith(folders) and not Path(name).exists() for name in lost) or any(
        _by_the_commands_shell(said) or _names(given, said["who"])
        for said in _SYNTAX.finditer(stderr)
    )
