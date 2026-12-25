"""A verdict is not turned upside down: by a checker that reads half a rule, or a chatty judge."""

from __future__ import annotations

import pytest

from context_report.efficacy.backends import parse_yesno
from context_report.efficacy.fastjudge import TabsIndent


@pytest.mark.parametrize(
    "rule",
    [
        "Always indent with 4 spaces, never tabs",
        "Indent with spaces, not tabs.",
        "Do not use tabs for indentation",
        "Never indent with tabs",
        "Open each result in new tabs",
    ],
)
def test_the_tabs_checker_leaves_alone_a_rule_that_does_not_ask_for_tabs(rule: str) -> None:
    assert not TabsIndent().applies(rule)


@pytest.mark.parametrize("rule", ["Use tabs for indentation", "Indent with a tab."])
def test_it_still_takes_a_rule_that_does(rule: str) -> None:
    assert TabsIndent().applies(rule)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nothing in the output breaks the rule: YES", True),
        ("**YES**", True),
        ("__No__.", False),
        ("Not one line breaks it, so the answer is yes", True),
        ("Verdict: **NO**", False),
    ],
)
def test_a_dressed_up_verdict_is_read(text: str, *, expected: bool) -> None:
    assert parse_yesno(text) is expected


def test_two_verdicts_in_one_answer_are_none() -> None:
    with pytest.raises(ValueError, match="verdict"):
        parse_yesno("It could be yes or it could be no, hard to say")
