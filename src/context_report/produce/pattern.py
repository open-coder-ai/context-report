"""The plain part of regular expressions, tried in a time that depends only on their length.

A matcher comes from a plugin nobody vouches for, and Python's own engine can take years over a
short one. This one follows every way through a pattern at once (Thompson, 1968), so none is slow.
It knows what matchers use and every client reads alike: letters, `.`, `^`, `$`, `|`, groups, and
`*`, `+`, `?`. Anything else is `UnknownPatternError`, never a guess.
"""

from __future__ import annotations

import re

_LETTER = re.compile(r"[A-Za-z0-9_\-:/ ,@#%&=~<>!;'\"]")
_ESCAPED = re.compile(r"[.*+?^$|()\[\]{}/\\-]")
_DEEPEST = 20
#: One step of a program: (what it does, its letter or first target, its second target).
_Step = tuple[str, "str | int", int]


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

    def add(self, kind: str, first: str | int = 0, second: int = 0) -> int:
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
            self.escape()
        elif c == ".":
            self.add("any")
        elif c in "^$":
            self.add("start" if c == "^" else "end")
            return True
        elif _LETTER.fullmatch(c):
            self.add("letter", c)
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

    def escape(self) -> None:
        if not _ESCAPED.fullmatch(self.peek()):
            raise UnknownPatternError("an escape")
        self.add("letter", self.peek())
        self.at += 1

    def character_set(self) -> None:
        rest = re.sub(r"\\.", "..", self.text[self.at :])
        if rest[:1] == "]" or rest[:2] == "^]":
            raise UnknownPatternError("a set that begins with ]")
        if "]" not in rest:
            raise InvalidPatternError("a [ without its ]")
        raise UnknownPatternError("a set of characters")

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

    def _follow(self, at: int, reached: set[int], where: tuple[bool, bool]) -> None:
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
            elif (kind == "start" and where[0]) or (kind == "end" and where[1]):
                waiting.append(i + 1)

    def picks(self, name: str, *, whole: bool) -> bool:
        """Whether it matches somewhere in `name`, or all of it when `whole`."""
        done = len(self._steps) - 1
        reached: set[int] = set()
        for at in range(len(name) + 1):
            where = (at == 0, at == len(name))
            now: set[int] = set()
            for i in reached:
                self._follow(i, now, where)
            if at == 0 or not whole:
                self._follow(0, now, where)
            if done in now and (not whole or where[1]):
                return True
            if where[1]:
                return False
            reached = {
                i + 1
                for i in now
                if self._steps[i][0] == "any" or self._steps[i][:2] == ("letter", name[at])
            }
        return False
