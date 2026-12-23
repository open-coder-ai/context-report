"""The engine for matchers: the same answers as Python's own, and never slow."""

from __future__ import annotations

import random
import re
import time

import pytest

from context_report.produce.pattern import InvalidPatternError, Pattern, UnknownPatternError

NAMES = ["", "a", "b", "ab", "ba", "aab", "abab", "bbb", "aXb", "abcab", "a_b", "a-b", "b2-"]


def _random_pattern(rng: random.Random, depth: int = 0) -> str:
    """A pattern in the part this engine knows, repeats and empty branches included."""
    out = []
    for _ in range(rng.randint(0, 4)):
        kind = rng.random()
        if kind < 0.55 or depth > 2:
            atom = rng.choice([*"aabb.X", r"\w", r"\W", r"\d", "[ab]", "[^a]", "[a-c_]", r"[^\w-]"])
        elif kind < 0.65:
            out.append(rng.choice(["^", "$", r"\b"]))
            continue
        else:
            branches = (_random_pattern(rng, depth + 1) for _ in range(rng.randint(1, 3)))
            atom = rng.choice(["(", "(?:"]) + "|".join(branches) + ")"
        out.append(atom + rng.choice(["", "", "", "*", "+", "?", "*?", "+?"]))
    return "".join(out)


def test_it_agrees_with_pythons_own_engine() -> None:
    rng = random.Random(20261223)  # noqa: S311 -- the same patterns every time
    tried = 0
    for _ in range(22_000):
        text = "|".join(_random_pattern(rng) for _ in range(rng.randint(1, 2)))
        if sum(text.count(c) for c in "*+") > 3:
            continue  # Python's own engine can take minutes over these
        try:
            theirs = re.compile(text)
        except re.error:
            continue
        ours = Pattern(text)
        tried += 1
        for name in NAMES:
            assert ours.picks(name, whole=False) == bool(theirs.search(name)), (text, name)
            assert ours.picks(name, whole=True) == bool(theirs.fullmatch(name)), (text, name)
    assert tried > 10_000


@pytest.mark.parametrize(
    "text", ["(a", "a)", "*a", "(*a)", "a|+", "[ab", r"[ab\]", "((a)", "[z-a]"]
)
def test_what_no_client_can_read_is_invalid(text: str) -> None:
    with pytest.raises(InvalidPatternError):
        Pattern(text)
    with pytest.raises(re.error):
        re.compile(text)


@pytest.mark.parametrize(
    "text",
    [
        "[a[b]",
        "[a&&b]",
        r"[\w-z]",
        r"[\b]",
        r"\b*",
        "[é]",
        "[]a]",
        "[^]a",
        "(?=a)",
        "(?<n>a)",
        r"\s",
        r"\1",
        "a{2}",
        "^*",
        "a**",
        "é",
        "(" * 40,
    ],
)
def test_what_clients_read_differently_is_not_guessed(text: str) -> None:
    with pytest.raises(UnknownPatternError):
        Pattern(text)


@pytest.mark.parametrize(
    "text",
    [
        "(|||||)" * 28 + "!",
        "((((a*)*)*)*)*!",
        "(a|a|a)+" * 20 + "!",
        ".*" * 99 + "!",
        "(a?)" * 50 + "a" * 50,
        r"\)(|||||)(|||||)(|||||)(|||||)(|||||)(|||||)(|||||)(|||||)!",
    ],
)
def test_no_pattern_is_slow(text: str) -> None:
    start = time.perf_counter()
    assert not Pattern(text).picks("a" * 40, whole=False)
    assert time.perf_counter() - start < 2
