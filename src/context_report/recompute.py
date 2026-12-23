"""Recompute a report's `re-derivable` rows from the artifact itself, and say which disagree."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from context_report.produce.discover import is_plugin
from context_report.produce.run import EXEC_ATTRIBUTES, derived_rows
from context_report.produce.static import UNIX_ONLY
from context_report.rows import ATTRIBUTES, NOT_APPLICABLE, RE_DERIVABLE
from context_report.statement import digest_path
from context_report.verify import Diff, recompute_rows

#: More latency samples than this would let a report keep its verifier busy for hours.
MAX_SAMPLES = 1000


@dataclass(frozen=True)
class Recomputation:
    """What came of recomputing a report: `mismatches` is empty only if every row done agrees."""

    diffs: list[Diff] = field(default_factory=list)
    #: attribute -> why this row was not recomputed. Never a pass: the report's word stands alone.
    not_recomputed: dict[str, str] = field(default_factory=dict)
    #: rows every report on this artifact must hold that this one leaves out.
    missing: list[str] = field(default_factory=list)
    #: rows called `claimed` that can be recomputed: the label would excuse them from this check.
    relabelled: list[str] = field(default_factory=list)
    #: attribute -> what in the report keeps it from being checked, though the caller asked.
    refused: dict[str, str] = field(default_factory=dict)

    @property
    def mismatches(self) -> list[Diff]:
        return [d for d in self.diffs if not d.matches]

    @property
    def ok(self) -> bool:
        return not (self.mismatches or self.missing or self.relabelled or self.refused)


@dataclass(frozen=True)
class _Derived:
    """The Recomputer over rows already derived from the subject."""

    rows: dict[str, dict[str, Any]]

    def recompute(self, row: dict[str, Any], subject_path: str) -> dict[str, Any] | None:  # noqa: ARG002
        return self.rows.get(row.get("attribute", ""))


def _samples(rows: list[dict[str, Any]]) -> int:
    for row in rows:
        if row.get("attribute") == "cost.latency_ms":
            n = (row.get("conditions") or {}).get("n")
            return n if isinstance(n, int) and n > 0 else 1
    return 1


def _seen_on_unix_only(reported: list[dict[str, Any]]) -> dict[str, str]:
    """On Windows, the rows that say something of a file which Windows neither keeps nor uses."""
    if os.name != "nt":
        return {}
    why = "it rests on a file's permission or first line, which Windows does not use"
    texts = {row["attribute"]: json.dumps(row, ensure_ascii=False) for row in reported}
    return {a: why for a, text in texts.items() if any(words in text for words in UNIX_ONLY)}


def _given(hook_command: str | None, kind: str) -> str | None:
    """The command the caller knows, for a report that is about one."""
    if hook_command and kind == "plugin":
        raise ValueError("--hook-command is not for a report on a plugin: its own files name them")
    return hook_command


def recompute(
    stmt: dict[str, Any],
    subject_path: str | Path,
    *,
    run_hooks: bool = False,
    env: dict[str, str] | None = None,
    hook_command: str | None = None,
) -> Recomputation:
    """Derive every row again from `subject_path` and compare.

    Nothing from the artifact runs unless `run_hooks` is true; the rows that need it are then
    listed in `not_recomputed`. They run in a copy of the artifact. A command or a variable named
    only by the report is never used: the report is what is being checked. A report on a single hook
    therefore needs `hook_command`, the command as the caller knows it.
    """
    subject = Path(subject_path)
    predicate = stmt["predicate"]
    kind, target = predicate["subjectKind"], predicate["target"]
    reported = predicate["attributes"]
    binding = (
        digest_path(subject),
        target["name"],
        (target.get("annotations") or {}).get("clientVersion"),
    )
    n = _samples(reported)
    refused: dict[str, str] = {}
    if n > MAX_SAMPLES and run_hooks:
        why = f"the report asks for {n} runs, more than the {MAX_SAMPLES} allowed"
        refused["cost.latency_ms"] = why
    given = _given(hook_command, kind) if run_hooks else None
    derived = {
        r.attribute: r.to_dict()
        for r in derived_rows(
            subject=subject,
            subject_kind=kind,
            target=target["name"],
            binding=binding,
            env=env,
            n=1 if refused else n,
            run_hooks=run_hooks,
            hook_command=given,
        )
    }
    for attribute in refused:
        derived.pop(attribute, None)
    not_recomputed = _seen_on_unix_only(reported)
    for attribute in not_recomputed:
        derived.pop(attribute, None)
    said = {row["attribute"]: row.get("result") for row in reported}
    disguised = kind != "plugin" and subject.is_dir() and is_plugin(subject, target["name"])
    for attribute in EXEC_ATTRIBUTES:
        if disguised:
            # Its hooks would go unmentioned: every kind but a plugin has none to report on.
            derived.pop(attribute, None)
            refused[attribute] = f"the artifact is a plugin; the report names another kind: {kind}"
        elif (
            given is None
            and kind in ("hook", "mcp-server")
            and said.get(attribute) != NOT_APPLICABLE
        ):
            derived.pop(attribute, None)
            why = "only the report names the command; give it yourself with --hook-command"
            (refused if run_hooks else not_recomputed)[attribute] = why
    for row in reported:
        attribute = row["attribute"]
        known = attribute in derived or attribute in not_recomputed or attribute in refused
        if row["basis"] != RE_DERIVABLE or known:
            continue
        if attribute in EXEC_ATTRIBUTES:
            why = "it runs the plugin's hooks; pass --run-hooks to allow that"
            not_recomputed[attribute] = why
        else:
            not_recomputed[attribute] = "this version does not know how to derive it"
    claimed = {row["attribute"] for row in reported if row["basis"] != RE_DERIVABLE}
    checked = {row["attribute"] for row in reported if row["basis"] == RE_DERIVABLE}
    named = {row["attribute"] for row in reported}
    must_be_checkable = set(ATTRIBUTES) - {"efficacy"}
    return Recomputation(
        diffs=recompute_rows(stmt, str(subject), [_Derived(derived)]),
        not_recomputed={a: why for a, why in not_recomputed.items() if a in checked},
        refused={a: why for a, why in refused.items() if a in checked},
        missing=[a for a in ATTRIBUTES if a in must_be_checkable - named],
        relabelled=[a for a in ATTRIBUTES if a in must_be_checkable & claimed],
    )
