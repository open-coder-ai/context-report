"""Did this hook start at all? Told from what a shell or an interpreter says when it cannot.

An exit code alone does not say: a script that ran and then missed a program also ends with 127, and
one that says "entry not found" and refuses ends with 2. So the words must be an interpreter's own,
and what they name must be the hook's own program or script.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from context_report.produce.start import NOT_EXECUTABLE, NOT_FOUND, REFUSED_BY_SYSTEM

_SHELL = r"(?:\S*/)?(?:sh|bash|dash|zsh|ksh)"
_WHY = (
    r"(?:No such file(?: or directory)?|(?:command )?not found|Permission denied|Is a directory"
    r"|cannot execute.*|bad interpreter.*)"
)
#: A shell about the command it was given. A script's own shell names the script first instead.
_BY_SHELL = re.compile(
    rf"^{_SHELL}:(?: (?:line )?\d+:)?(?: \.:)? (?P<opens>(?:cannot|can't) open )?"
    rf"(?P<name>\S.*?): {_WHY}\s*$",
    re.MULTILINE,
)
_BY_ZSH = re.compile(r"^zsh:(?:\d+:)? command not found: (?P<name>.+)$", re.MULTILINE)
_BY_INTERPRETER = tuple(
    re.compile(p, re.MULTILINE)
    for p in (
        r"^\S*python\S*: can't open file '(?P<name>.+?)'",
        r"^\S*python\S*: can't find '__main__' module in '(?P<name>.+?)'",
        r'^Can\'t open perl script "(?P<name>.+?)"',
        r"^ruby: No such file or directory -- (?P<name>.+?) \(LoadError\)",
        r"^Could not open input file: (?P<name>.+)$",  # php
        r'^error: Module not found "(?:file://)?(?P<name>.+?)"',  # bun, deno
        # Node says the same for a missing dependency, but then names what required it.
        r"^Error: Cannot find module '(?P<name>.+?)'(?=[\s\S]*requireStack: \[\])",
    )
)
_BY_ENV = re.compile(r"^(?:\S*/)?env: \W?(?P<name>.+?)\W?: No such file or directory\s*$")
_SYNTAX = re.compile(
    rf"^(?P<who>{_SHELL}|\S+):(?: -c:)?(?: (?:line )?\d+:)? "
    r"(?:[Ss]yntax error|unexpected EOF|Bad substitution|\S+: bad substitution)",
    re.MULTILINE,
)


def _given(command: str, argv: tuple[str, ...] | None) -> str:
    """Every word of the command, its variables filled in."""
    return os.path.expandvars(command if argv is None else "\n".join(argv))


def _is_script(name: str, root: Path) -> bool:
    """A file kept in the plugin, or named by a relative path."""
    return "/" in name and (
        not name.startswith("/") or name.startswith((f"{root}/", f"{root.resolve()}/"))
    )


def missing(
    code: int, stderr: str, command: str, argv: tuple[str, ...] | None, root: Path
) -> str | None:
    """What this hook could not start for want of, or None when it started.

    The name is empty when something was missing but nothing says what.
    """
    if stderr.startswith(REFUSED_BY_SYSTEM):
        return ""
    given = _given(command, argv)
    never = code in (NOT_FOUND, NOT_EXECUTABLE)
    for pattern in (_BY_SHELL, _BY_ZSH, *_BY_INTERPRETER):
        for said in pattern.finditer(stderr):
            name = said["name"].split(": ")[0].strip("'\"")
            if not name or os.path.basename(name) not in given:
                continue  # something the script itself looked for
            program = pattern is _BY_ZSH or (pattern is _BY_SHELL and "/" not in name)
            if program and not (never or said.groupdict().get("opens")):
                continue  # one program of several; the rest of the command went on without it
            if code != 0 or _is_script(name, root):
                return name
    if not never:
        return None
    if not stderr.strip():
        return ""
    by_env = _BY_ENV.match(stderr)  # a `#!/usr/bin/env x` line names a program that is not here
    return by_env["name"] if by_env else None


def is_misspelled(code: int, stderr: str, command: str, argv: tuple[str, ...] | None) -> bool:
    """A shell that cannot read the command or script ends with 2, by which a hook refuses."""
    if code == 0:
        return False
    given = _given(command, argv)
    shell = re.compile(_SHELL)
    return any(
        shell.fullmatch(said["who"]) or os.path.basename(said["who"]) in given
        for said in _SYNTAX.finditer(stderr)
    )
