"""The plain part of regular expressions, tried in a time that depends only on their length.

A matcher comes from a plugin nobody vouches for, and Python's own engine can take years over a
short one. This one follows every way through a pattern at once (Thompson, 1968), so none is slow.
It knows what matchers use and every client reads alike: letters, `.`, `^`, `$`, `|`, groups, sets
such as `[a-z]`, the escapes for a digit, a word character and a word's edge, and `*`, `+`, `?`. The
names it is tried on are ASCII. Anything else is `UnknownPatternError`, never a guess.
"""

from __future__ import annotations

import re

_LETTER = re.compile(r"[A-Za-z0-9_\-:/ ,@#%&=~<>!;'\"]")
_ESCAPED = re.compile(r"[.*+?^$|()\[\]{}/\\-]")
_DEEPEST = 20
_ALL = frozenset(map(chr, range(128)))
_DIGITS = frozenset("0123456789")
_WORD = frozenset(c for c in _ALL if c.isalnum() or c == "_")
_CLASSES = {"w": _WORD, "W": _ALL - _WORD, "d": _DIGITS, "D": _ALL - _DIGITS}
#: One step of a program: (what it does, the letters it takes or its first target, its second).
_Step = tuple[str, "frozenset[str] | int", int]


class UnknownPatternError(ValueError):
    """The pattern holds something this module does not follow; it may well be right."""


class InvalidPatternError(ValueError):
    """No client can read the pattern."""


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.at = 0
        self.steps: list[_Step] = []

    def peek(self) -> str:
        return self.text[self.at : self.at + 1]

    def add(self, kind: str, first: frozenset[str] | int = 0, second: int = 0) -> int:
        self.steps.append((kind, first, second))
        return len(self.steps) - 1

    def branches(self, depth: int) -> None:
        """One or more alternatives with `|` between them."""
        if depth > _DEEPEST:
            raise UnknownPatternError("too many groups in each other")
        ends = []
        while True:
            fork = self.add("fork")
            self.sequence(depth)
            if self.peek() != "|":
                break
            self.at += 1
            ends.append(self.add("go"))
            self.steps[fork] = ("fork", fork + 1, len(self.steps))
        self.steps[fork] = ("go", fork + 1, 0)
        for end in ends:
            self.steps[end] = ("go", len(self.steps), 0)

    def sequence(self, depth: int) -> None:
        while (c := self.peek()) and c not in "|)":
            start = self.add("go")  # room for a fork, if a repeat follows
            self.steps[start] = ("go", start + 1, 0)
            anchor = self.atom(c, depth)
            self.repeat(start, anchor=anchor)

    def atom(self, c: str, depth: int) -> bool:
        """One letter, group or anchor; whether it was an anchor."""
        self.at += 1
        if c in "*+?":
            raise InvalidPatternError("nothing to repeat")
        if c == "(":
            self.group(depth)
        elif c == "[":
            self.character_set()
        elif c == "\\":
            return self.escape()
        elif c == ".":
            self.add("take", _ALL)
        elif c in "^$":
            self.add("start" if c == "^" else "end")
            return True
        elif _LETTER.fullmatch(c):
            self.add("take", frozenset(c))
        else:
            raise UnknownPatternError(f"the character {c!r}")
        return False

    def group(self, depth: int) -> None:
        if self.peek() == "?":
            if self.text[self.at : self.at + 2] != "?:":
                raise UnknownPatternError("a special group")
            self.at += 2
        self.branches(depth + 1)
        if self.peek() != ")":
            raise InvalidPatternError("a ( without its )")
        self.at += 1

    def escaped(self) -> frozenset[str]:
        """What the character after a backslash stands for, in a set or outside one."""
        c = self.peek()
        self.at += 1
        if c in _CLASSES:
            return _CLASSES[c]
        if not _ESCAPED.fullmatch(c):
            raise UnknownPatternError("an escape")
        return frozenset(c)

    def escape(self) -> bool:
        """An escape outside a set; whether it was an anchor."""
        if self.peek() == "b":
            self.at += 1
            self.add("edge")
            return True
        self.add("take", self.escaped())
        return False

    def character_set(self) -> None:
        rest = re.sub(r"\\.", "..", self.text[self.at :])
        if rest[:1] == "]" or rest[:2] == "^]":
            raise UnknownPatternError("a set that begins with ]")
        if "]" not in rest:
            raise InvalidPatternError("a [ without its ]")
        inner = rest[: rest.index("]")]
        if "[" in inner or any(twice in inner for twice in ("&&", "--", "~~")):
            raise UnknownPatternError("a set made of sets")  # in Rust; not in JavaScript
        end = self.at + len(inner)
        negated = self.peek() == "^"
        self.at += negated
        taken: set[str] = set()
        while self.at < end:
            first = self.in_set()
            if self.peek() == "-" and self.at + 1 < end:
                self.at += 1
                first = self.between(first, self.in_set())
            taken |= first
        self.at = end + 1
        self.add("take", _ALL - taken if negated else frozenset(taken))

    def in_set(self) -> frozenset[str]:
        c = self.peek()
        self.at += 1
        if c == "\\":
            return self.escaped()
        if c not in _ALL:
            raise UnknownPatternError(f"the character {c!r}")
        return frozenset(c)

    @staticmethod
    def between(first: frozenset[str], last: frozenset[str]) -> frozenset[str]:
        if len(first) > 1 or len(last) > 1:
            raise UnknownPatternError("a range of classes")
        low, high = ord(min(first)), ord(min(last))
        if low > high:
            raise InvalidPatternError("a range that runs backwards")
        return frozenset(map(chr, range(low, high + 1)))

    def repeat(self, start: int, *, anchor: bool) -> None:
        c = self.peek()
        if c == "{":
            raise UnknownPatternError("a counted repeat")
        if not c or c not in "*+?":
            return
        if anchor:
            raise UnknownPatternError("a repeated anchor")  # an error for some clients only
        self.at += 1
        if self.peek() == "?":  # as few as possible: other parts, the same names
            self.at += 1
        if self.peek() and self.peek() in "*+?{":
            raise UnknownPatternError("a repeat of a repeat")
        if c in "*+":
            self.add("fork", start if c == "*" else start + 1, len(self.steps) + 1)
        if c in "*?":
            self.steps[start] = ("fork", start + 1, len(self.steps))


class Pattern:
    """A pattern that can be tried on a name. Raises one of the two errors above."""

    def __init__(self, text: str) -> None:
        parser = _Parser(text)
        parser.branches(0)
        if parser.peek():
            raise InvalidPatternError("a ) without its (")
        parser.add("done")
        self._steps = parser.steps
        #: How many steps trying one letter takes at most.
        self.size = len(parser.steps)

    def _follow(self, at: int, reached: set[int], here: frozenset[str]) -> None:
        """Every step reachable from `at` without taking a letter."""
        waiting = [at]
        while waiting:
            i = waiting.pop()
            if i in reached:
                continue
            reached.add(i)
            kind, first, second = self._steps[i]
            if kind == "go":
                waiting.append(int(first))
            elif kind == "fork":
                waiting += [int(first), second]
            elif kind in here:
                waiting.append(i + 1)

    def picks(self, name: str, *, whole: bool) -> bool:
        """Whether it matches somewhere in `name`, or all of it when `whole`."""
        done = len(self._steps) - 1
        reached: set[int] = set()
        for at in range(len(name) + 1):
            here = _anchors(name, at)
            now: set[int] = set()
            for i in reached:
                self._follow(i, now, here)
            if at == 0 or not whole:
                self._follow(0, now, here)
            if done in now and (not whole or at == len(name)):
                return True
            if at == len(name):
                break
            takes = ((i, self._steps[i]) for i in now)
            reached = {
                i + 1
                for i, (kind, letters, _) in takes
                if kind == "take" and isinstance(letters, frozenset) and name[at] in letters
            }
        return False


def _anchors(name: str, at: int) -> frozenset[str]:
    """The anchors that hold before the letter at `at`."""
    before = name[at - 1 : at] if at else ""
    after = name[at : at + 1]
    edge = (before in _WORD) != (after in _WORD)
    holds = {"start": at == 0, "end": at == len(name), "edge": edge}
    return frozenset(kind for kind, true in holds.items() if true)
