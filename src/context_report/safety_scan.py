"""The signals of `data/safety.json` over one source text. Reads; it runs and opens nothing."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from functools import lru_cache
from importlib.resources import files
from typing import Any

from context_report.safety_words import words

MAX_FACTS = 500  #: beyond it only the first fact of a kind in a file is kept
_CHUNK, _OVERLAP = 4_000, 400  #: a longer line is read in pieces, so no pattern runs over all of it
_SHOWN = 120
_MAX_SAVED = 20  #: fetched files followed in one source
_MAX_JOINED = 50  #: the most lines one continued command is read over
_FENCE = re.compile(r"\s{0,12}(?:```|~~~)\s{0,3}(!|[\w+-]{0,20})")
_SAVED = re.compile(
    r"\b(?:curl|wget|iwr|irm|Invoke-WebRequest)\b[^\n|;&]{0,300}?"
    r"(?:\s-[a-zA-Z]{0,6}[oO]|\s--output|\s--output-document|\s-OutFile|\s>)[ =]?\s*"
    r"[\"']?([\w./${}~-]{3,120})"
)

#: A "not" counts only when it governs the command itself: nothing but words of running or naming
#: a command may stand between them, and no end of a clause.
_BETWEEN = (
    "ever|blindly|just|simply|directly|straight|try|to|run|runs|running|use|uses|using|execute|"
    "executing|pipe|piping|type|typing|paste|pasting|call|calling|install|installing|download|"
    "downloading|do|doing|it|this|that|these|those|the|a|an|any|anything|something|with|by|via|"
    "like|such|as|command|commands|one-liner|one-liners|into|shell|script|scripts|sudo|in|your|of"
)
_NEGATED = re.compile(
    r"(?i)\b(?:never|not|don't|don\u2019t|avoid|instead of|rather than)\b"
    rf"(?:[\s`*_]{{1,6}}(?:{_BETWEEN})\b){{0,8}}[\s`\"'*_(\[$>:]{{0,8}}$"
)

#: What begins a comment, by the language of a file. A language not listed has every line read.
_COMMENTS = {
    "hash": re.compile(r"\s*#(?!!)"),
    "slash": re.compile(r"\s*(?://|/\*|\*(?=\s|/|$))"),
    "both": re.compile(r"\s*(?:#(?!!)|//|/\*|\*(?=\s|/|$))"),
    "batch": re.compile(r"(?i)\s*(?:@?REM\b|::)"),
}
_LANGUAGES = {
    **dict.fromkeys(("sh", "bash", "zsh", "py", "rb", "pl", "ps1", "psm1"), "hash"),
    **dict.fromkeys(("js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx"), "slash"),
    **dict.fromkeys(("bat", "cmd"), "batch"),
    "php": "both",
}
#: A "without" that a "never" of the same clause turns round: "never do it without saying".
_TURNED = re.compile(r"(?i)\b(?:never|not|don't|don\u2019t)\b[^.;:,!?]{0,80}$")
_CLOSED = re.compile(r"^\s*(?:/\*(?:[^*]|\*(?!/)){0,2000}\*/\s*){1,20}")

_SEPARATOR = re.compile(r"\|\||&&|;|\||\s&\s")
_AFTER_WORDS = re.compile(r"\s(?:#|//)(?:\s|[A-Za-z])")
#: A header's value is no address the command goes to.
_HEADER = re.compile(r"(?:\s-H|\s--header)[ =]?(?:\"[^\"]{0,300}\"|'[^']{0,300}')")
_SHELL_SHEBANG = re.compile(r"#![^\n]{0,200}?\b(?:ba|z|da|k)?sh\b")
_OUTSIDE = re.compile(r"\bhttps?://(?!localhost\b|127\.0\.0\.1|0\.0\.0\.0|\[::1\])")

_FLAG = re.compile(
    "\U0001f3f4\U000e0067\U000e0062"
    "(?:\U000e0065\U000e006e\U000e0067|\U000e0073\U000e0063\U000e0074|"
    "\U000e0077\U000e006c\U000e0073)\U000e007f"
)
_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
_CJK = re.compile("[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]")
_BRAILLE = re.compile("[\u2801-\u28ff]")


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


_HYPHEN, _JOINERS, _MARKS = 0xAD, (0x200C, 0x200D), (0x200E, 0x200F)
_BLANK, _FILLER = 0x2800, 0x3164
_SELECTORS, _IDEOGRAPH_SELECTORS = range(0xFE00, 0xFE10), range(0xE0100, 0xE01F0)


def _selector(code: int) -> bool:
    return code in _SELECTORS or code in _IDEOGRAPH_SELECTORS


def _unseen(line: str, i: int) -> bool:
    """Whether the character here can stand in a row with another to say something unseen."""
    if not 0 <= i < len(line):
        return False
    code = ord(line[i])
    return code in (_HYPHEN, *_JOINERS, *_MARKS, _BLANK, _FILLER) or _selector(code)


def _in_a_row(line: str, i: int) -> bool:
    """Two of them side by side, apart from the way an emoji is joined to another."""
    for j in (i - 1, i + 1):
        if not _unseen(line, j):
            continue
        first, second = (line[j], line[i]) if j < i else (line[i], line[j])
        if not (first == "\ufe0f" and second == "\u200d"):
            return True
    return False


def _alone(line: str, i: int, *, rtl: bool, braille: bool) -> bool:
    """Whether one such character, by itself, has no honest use where it stands."""
    code = ord(line[i])
    before, after = line[i - 1 : i], line[i + 1 : i + 2]
    if code in _JOINERS:  # honest between emoji and in some scripts
        around = before + after
        return around.isascii() and around.isalpha() and len(around) > 1
    if code in _MARKS:  # honest beside right-to-left writing
        return not rtl
    if code == _HYPHEN:  # a soft hyphen stands inside a word
        return not (before.isalpha() and after.isalpha())
    if code == _BLANK:  # the blank among braille
        return not braille
    if code in _IDEOGRAPH_SELECTORS:  # picks a form of a Chinese or Japanese character
        return not _CJK.fullmatch(before)
    return code == _FILLER


def hidden_at(line: str, *, first: bool) -> int:
    """Where the first character nobody sees stands, or -1."""
    if line.isascii():
        return -1
    hidden = rules()["hidden"]
    low, high = hidden["tags"]
    flags = {i for m in _FLAG.finditer(line) for i in range(*m.span())}
    rtl, braille = bool(_RTL.search(line)), bool(_BRAILLE.search(line))  # once for the line
    for i, char in enumerate(line):
        code = ord(char)
        if low <= code <= high:
            if i not in flags:
                return i
        elif _unseen(line, i):
            if _in_a_row(line, i) or _alone(line, i, rtl=rtl, braille=braille):
                return i
        elif any(a <= code <= b for a, b in hidden["always"]) and not (
            char == "\ufeff" and first and i == 0  # a byte order mark
        ):
            return i
    return -1


def _command(line: str, found: re.Match[str]) -> tuple[str, int]:
    """The one command of the line that holds the match, and where the match begins in it."""
    at = found.start() + len(found[0]) - len(found[0].lstrip(";&|( \t"))
    start, end = 0, len(line)
    for mark in _SEPARATOR.finditer(line):
        if mark.end() <= at:
            start = mark.end()
        elif mark.start() >= found.end():
            end = mark.start()
            break
    if note := _AFTER_WORDS.search(line, found.end(), end):
        end = note.start()
    return line[start:end], at - start


def _holds(command: str, opened: int, at: int) -> bool:
    """Whether the call opened at `opened` is still open where `at` is."""
    depth, held = 1, opened <= at
    for char in command[opened : max(opened, at)]:
        depth += (char == "(") - (char == ")")
        held = held and depth > 0
    return held


def _silenced(signal: dict[str, Any], line: str, found: re.Match[str]) -> bool:
    """Whether the silencing word belongs to this very command, not only to the same line."""
    command, at = _command(line, found)
    for word in signal["skip"].finditer(command):
        if word[0].endswith("("):  # a call that only asks: it has to hold what matched
            silences = _holds(command, word.end(), at)
        elif word[0].lstrip().startswith(("test", "[")):
            silences = word.start() <= at
        else:  # the address of this computer, and no other
            silences = not _OUTSIDE.search(_HEADER.sub(" ", command))
        if silences:
            return True
    return False


def _warned_against(line: str, found: re.Match[str]) -> bool:
    """Whether the line says not to do what matched."""
    before = line[max(0, found.start() - 120) : found.start()]
    turned = found[0].lower().startswith("without") and _TURNED.search(before)
    return bool(turned or _NEGATED.search(before))


def matches(signal: dict[str, Any], line: str, kind: str) -> bool:
    """Whether one signal matches one line of a source of this kind."""
    if not signal["re"].search(line):
        return False
    if kind == "text":
        if signal["argument"] and not signal["argument"].search(line):
            return False  # a runner only named, as in a list of names, is no command
        if signal["skip"] and signal["skip"].search(line):
            return False
        negatable = signal.get("negatable")
        return any(
            not (negatable and _warned_against(line, m)) for m in signal["re"].finditer(line)
        )
    if signal["skip"]:
        return any(not _silenced(signal, line, m) for m in signal["re"].finditer(line))
    return True


def pieces(line: str) -> Iterator[str]:
    for start in range(0, len(line) or 1, _CHUNK - _OVERLAP):
        yield line[start : start + _CHUNK]


def is_shell(file: str, text: str) -> bool:
    """Whether the lines of this program are commands themselves, not code that may run one."""
    suffix = os.path.splitext(file)[1].lower()
    if suffix:
        return suffix in rules()["shell_programs"]
    return not text.startswith("#!") or bool(_SHELL_SHEBANG.match(text))


def _does(signal: dict[str, Any], line: str) -> bool:
    """Whether a line of code holds a call that could do what a command's words say."""
    calls = signal.get("in_code", ())
    return not calls or any(re.search(rules()[call], line) for call in calls)


def comment_of(file: str, text: str) -> re.Pattern[str] | None:
    """What a comment begins with in this file, by its suffix or its first line."""
    suffix = os.path.splitext(file)[1].lower().lstrip(".")
    language = _LANGUAGES.get(suffix)
    if not language and text.startswith("#!"):
        first = text.split("\n", 1)[0]
        language = "slash" if "node" in first or "deno" in first else "hash"
    return _COMMENTS.get(language or "")


def found_fact(  # noqa: PLR0913 -- one field of the fact each
    ident: str, what: str, file: str, line: int, *, says: str = "", whole: str = ""
) -> dict[str, Any]:
    """A fact: `what` is the line as found, `says` what it does in plain words, read from `whole`
    where `what` is cut short."""
    data = rules()
    says = says or words(data["says"], data["sentences"], ident, whole or what)
    return {"id": ident, "what": what, "file": file, "line": line, "says": says}


class Seen:
    """What has been found, each fact once."""

    def __init__(self) -> None:
        self.facts: dict[tuple[str, str, str], dict[str, Any]] = {}
        #: what is also looked for in files no text names, once for each id in each file
        self.wide: dict[tuple[str, str], dict[str, Any]] = {}
        #: the facts left out, by kind
        self.more: dict[str, int] = {}
        self.kinds: set[tuple[str, str]] = set()

    def fact(  # noqa: PLR0913 -- one field of the fact each
        self, ident: str, what: str, file: str, line: int, says: str = "", *, whole: str = ""
    ) -> None:
        key = (ident, file, what)
        if key in self.facts:
            return
        if len(self.facts) >= MAX_FACTS and (ident, file) in self.kinds:
            self.more[ident] = self.more.get(ident, 0) + 1
            return
        self.kinds.add((ident, file))
        self.facts[key] = found_fact(ident, what, file, line, says=says, whole=whole)

    def note(self, ident: str, what: str, file: str, line: int, *, whole: str = "") -> None:
        """The first line of this id in this file, kept for a file no text names."""
        self.wide.setdefault((ident, file), found_fact(ident, what, file, line, whole=whole))


def _runs(line: str, file: str, kind: str, fence: str | None) -> bool:
    """Whether a download on this line is run here, not only written down.

    In Markdown, a code block of a programming language is no instruction to a shell. In a program
    that is no shell script, the line has to hold a call that runs something.
    """
    data = rules()
    if kind == "text":
        return fence is None or fence == "!" or fence in data["shell_fences"]
    if kind != "script" or os.path.splitext(file)[1].lower() in data["shell_programs"]:
        return True
    return bool(re.search(data["run_call"], line))


def fence_after(line: str, fence: str | None) -> str | None:
    """The Markdown code block open after this line: its language, or None outside one."""
    mark = _FENCE.match(line)
    if not mark:
        return fence
    return mark[1].lower() if fence is None else None


def _wide(signal: dict[str, Any], line: str, file: str, kind: str, fence: str | None) -> bool:
    """Whether a match here is one to list even from a file no text names."""
    if kind not in signal["wide"]:
        return False
    return signal["id"] != "download-run" or _runs(line, file, kind, fence)


def _goes_on(line: str, file: str, kind: str, comment: re.Pattern[str] | None) -> str | None:
    """The line without what says the command goes on in the next one, or None if it ends here."""
    line = line.rstrip()
    if comment and comment.match(line):  # a comment does not take the next line with it
        return None
    if line.endswith("\\"):
        return line[:-1]
    if kind in ("script", "command") and line.endswith("|"):
        return line
    return line[:-1] if file.lower().endswith(".ps1") and line.endswith(" `") else None


def _whole_lines(
    text: str, file: str, kind: str, comment: re.Pattern[str] | None
) -> Iterator[tuple[int, str]]:
    """(number of the first line, the command) with continued lines joined."""
    held: list[str] = []
    start = 0
    for number, line in enumerate(text.split("\n"), 1):
        start = start if held else number
        rest = _goes_on(line, file, kind, comment)
        if rest is not None and len(held) < _MAX_JOINED:
            held.append(rest)
            continue
        yield start, " ".join([*held, line])
        held = []
    if held:
        yield start, " ".join(held)


def _hidden(seen: Seen, text: str, file: str, at: int) -> None:
    for number, line in enumerate(text.split("\n"), 1):
        if (i := hidden_at(line, first=number == 1 and not at)) >= 0:
            what = f"U+{ord(line[i]):04X} in the line"
            seen.fact("hidden-text", what, file, at or number)
            seen.note("hidden-text", what, file, at or number)


def scan(seen: Seen, text: str, file: str, kind: str, at: int = 0) -> None:
    """Every signal of this kind over every line. `at` is the line a command stands on."""
    data = rules()
    lower = text.lower()
    here = [s for s in data["signals"] if kind in s["in"] and any(w in lower for w in s["words"])]
    found: dict[str, tuple[int, str, bool]] = {}
    saved: list[str] = []
    fence: str | None = None  # the language of the Markdown code block this line is in
    comments = comment_of(file, text) if kind == "script" else None
    code = kind == "script" and not is_shell(file, text)
    _hidden(seen, text, file, at)
    for number, whole in _whole_lines(text, file, kind, comments):
        line_no = at or number
        fence = fence_after(whole, fence) if kind == "text" else None
        if comments and comments.pattern.find("/") >= 0:
            whole = _CLOSED.sub("", whole)  # noqa: PLW2901 -- code may follow a closed comment
        comment = comments and comments.match(whole)
        for line in pieces(whole):
            shown = line.strip()[:_SHOWN]
            for signal in here:
                ident = signal["id"]
                if comment and ident != "download-run":
                    continue
                if matches(signal, line, kind) and (not code or _does(signal, line)):
                    wide = _wide(signal, line, file, kind, fence)
                    seen.fact(ident, shown, file, line_no, whole=line)
                    if wide and "needs" not in signal:
                        seen.note(ident, shown, file, line_no, whole=line)
                    found.setdefault(ident, (line_no, shown, wide))
            if not comment:
                _saved_then_run(seen, line, saved, (file, kind, line_no))
    keys = found.get("keys-read")
    if keys and keys[2] and "net-out" in found:
        line_no, shown, _ = keys
        sent = f"line {found['net-out'][0]} sends to an address"
        seen.note("keys-read", f"{shown} (and {sent})", file, line_no)


def _saved_then_run(seen: Seen, line: str, saved: list[str], where: tuple[str, str, int]) -> None:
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
