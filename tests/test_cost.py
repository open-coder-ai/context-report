"""Tests for the cost.* producer: latency and context tokens."""

from __future__ import annotations

import re
import sys

from context_report import rows
from context_report.produce.cost import (
    NAMES_ONLY,
    context_tokens_row,
    latency_rows,
    pretooluse_payload,
)
from context_report.produce.parts import SKILL, TEXT, Part
from context_report.statement import Producer, Target, digest_path, statement, validate

NOOP_CMD = f'{sys.executable} -c "import sys; sys.stdin.read(); sys.exit(0)"'
SLEEP_CMD = f'{sys.executable} -c "import time; time.sleep(5)"'
BAD_CMD = "definitely-not-a-real-command-xyz"


def test_latency_rows_passes_and_validates(tmp_path):
    row = latency_rows(NOOP_CMD, pretooluse_payload(), n=5)
    assert row.result == rows.PASSED
    assert row.measurement.n == 5
    assert row.measurement.unit == "ms"
    assert row.environment_sensitive is True
    assert row.values["exit_codes"] == [0]

    (tmp_path / "hook.sh").write_text("#!/bin/sh\nexit 0\n")
    stmt = statement(
        subject_name="hook",
        subject_sha256=digest_path(tmp_path),
        subject_kind="hook",
        target=Target("claude_code"),
        producer=Producer("https://example.com/wf@v1"),
        rows=[row],
    )
    assert validate(stmt) == []


def test_latency_rows_reports_command_that_cannot_start(tmp_path):
    # With shell=True, subprocess.run itself refuses to even attempt the run for things the
    # shell can't do anything about, e.g. a cwd that doesn't exist -- that's an OSError before
    # any process exists. This is distinct from the shell running and reporting "not found" as
    # exit 127 (see test_latency_rows_reports_command_never_started below).
    missing_cwd = str(tmp_path / "does-not-exist")
    row = latency_rows(NOOP_CMD, pretooluse_payload(), n=3, cwd=missing_cwd)
    assert row.result == rows.ERROR
    assert row.reasoning


def test_latency_rows_reports_command_never_started():
    # cost.latency_ms measures the hook's latency. If every run exits 127 (shell "not found"),
    # the hook never ran, so a PASSED measurement here would be timing the shell's failure, not
    # the hook -- exactly the misleading number this format exists to prevent.
    row = latency_rows(BAD_CMD, pretooluse_payload(), n=3)
    assert row.result == rows.ERROR
    assert "never started" in row.reasoning
    assert "never started on any of 3 runs" in row.reasoning


def test_latency_rows_mixed_exit_codes_stays_passed(tmp_path):
    # A command that sometimes exits 127 and sometimes 0 is a real, if strange, measurement --
    # not a "never started" case -- so it stays PASSED with both codes recorded.
    marker = tmp_path / "seen"
    script = (
        "import sys, pathlib; "
        f"p = pathlib.Path({str(marker)!r}); "
        "code = 0 if p.exists() else 127; "
        "p.touch(); "
        "sys.stdin.read(); "
        "sys.exit(code)"
    )
    cmd = f'{sys.executable} -c "{script}"'
    row = latency_rows(cmd, pretooluse_payload(), n=3)
    assert row.result == rows.PASSED
    assert row.values["exit_codes"] == [0, 127]


def test_latency_rows_that_never_exit_zero_is_an_error_with_numbers_kept():
    # A script the shell finds but python cannot open exits 2 on every run: the hook never made
    # a decision, so the timing is of the failure path. Found in the first dogfood, where an
    # unresolved plugin-root variable produced a confident 16 ms "latency".
    cmd = f'{sys.executable} -c "import sys; sys.stdin.read(); sys.exit(2)"'
    row = latency_rows(cmd, pretooluse_payload(), n=3)
    assert row.result == rows.ERROR
    assert "no run exited 0" in row.reasoning and "[2]" in row.reasoning
    assert row.measurement.n == 3, "the numbers stay for inspection; the result does not vouch"
    assert row.values["exit_codes"] == [2]


def test_latency_rows_reports_timeout():
    row = latency_rows(SLEEP_CMD, pretooluse_payload(), n=3, timeout_s=0.5)
    assert row.result == rows.ERROR
    assert row.reasoning


def _texts(*paths):
    """Files that are in the context whole."""
    return [Part(TEXT, p) for p in paths]


def _independent_token_count(text: str) -> int:
    """The words and marks, and half as much again, which is what Claude takes."""
    return int(len(re.findall(r"\w+|[^\w\s]", text)) * 1.5 + 0.5)


def test_context_tokens_row_matches_independent_count(tmp_path):
    a = tmp_path / "a.md"
    b = tmp_path / "b.md"
    a.write_text("Hello, world! This is a test.")
    b.write_text("Another file: with punctuation, and words.")

    row = context_tokens_row(_texts(a, b), root=tmp_path)
    expected = _independent_token_count(a.read_text()) + _independent_token_count(b.read_text())

    assert row.result == rows.PASSED
    assert row.measurement.mean == expected
    assert row.measurement.min == expected
    assert row.measurement.max == expected
    assert row.measurement.n == 1
    assert set(row.values["perFile"]) == {"a.md", "b.md"}  # subject-relative, never absolute
    assert row.values["perFile"]["a.md"]["alwaysOn"] == _independent_token_count(a.read_text())
    assert row.values["perFile"]["b.md"]["alwaysOn"] == _independent_token_count(b.read_text())


def test_context_tokens_row_input_hash_changes_on_byte_change(tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("hello world")
    first = context_tokens_row(_texts(f)).input_hash

    again = context_tokens_row(_texts(f)).input_hash
    assert again == first

    f.write_text("hello world!")
    changed = context_tokens_row(_texts(f)).input_hash
    assert changed != first


def test_context_tokens_row_skips_binary_and_lists_it(tmp_path):
    text_file = tmp_path / "ok.txt"
    text_file.write_text("some words here")
    binary_file = tmp_path / "bad.bin"
    binary_file.write_bytes(b"\xff\xfe\x00\x01\x80\x81")

    row = context_tokens_row(_texts(text_file, binary_file), root=tmp_path)
    assert row.result == rows.PASSED
    assert "bad.bin" in row.values["skipped"]
    assert "ok.txt" in row.values["perFile"]


def test_context_tokens_input_hash_does_not_depend_on_where_the_subject_sits(tmp_path):
    """The same subject checked out in two places recomputes to the same inputHash."""
    here = tmp_path / "clone-a" / "skill"
    there = tmp_path / "elsewhere" / "deeper" / "skill"
    for root in (here, there):
        root.mkdir(parents=True)
        (root / "SKILL.md").write_text("Fetch the source, not the PDF.")
        (root / "notes.md").write_text("Some notes.")
    first = context_tokens_row(_texts(*here.glob("*.md")), root=here)
    second = context_tokens_row(_texts(*there.glob("*.md")), root=there)
    assert first.input_hash == second.input_hash
    assert set(first.values["perFile"]) == {"SKILL.md", "notes.md"}

    as_file = context_tokens_row(_texts(here / "SKILL.md"), root=here / "SKILL.md")
    assert set(as_file.values["perFile"]) == {"SKILL.md"}  # a file subject is named by basename


def test_context_tokens_row_empty_dir_is_not_applicable():
    row = context_tokens_row([])
    assert row.result == rows.NOT_APPLICABLE
    assert row.reasoning == "no text files to count"


def test_a_skill_is_counted_by_its_listing_and_its_body_apart(tmp_path):
    """Only the name and description are in every session; the body loads when the skill is used."""
    skill = tmp_path / "SKILL.md"
    skill.write_text("---\nname: deploy\ndescription: Ship it safely\n---\n" + "word " * 300)
    row = context_tokens_row([Part(SKILL, skill)], root=tmp_path)
    # - deploy : Ship it safely, half as much again
    assert row.measurement.mean == 9
    assert row.values["onInvoke"] == 450
    assert row.values["perFile"]["SKILL.md"] == {"alwaysOn": 9, "onInvoke": 450}
    assert row.conditions["surface"] == "always-on-as-listed"
    old = context_tokens_row([Part(SKILL, skill)], root=tmp_path, surface=NAMES_ONLY)
    assert old.measurement.mean == 6  # deploy, Ship, it, safely
    assert old.conditions["surface"] == "always-on"
    assert old.input_hash != row.input_hash


def test_what_the_count_leaves_out_is_on_the_row(tmp_path):
    f = tmp_path / "a.md"
    f.write_text("x")
    row = context_tokens_row(_texts(f), root=tmp_path, left_out=["MCP tool descriptions"])
    assert row.values["notCounted"] == ["MCP tool descriptions"]
    assert "notCounted" not in context_tokens_row(_texts(f), root=tmp_path).values
