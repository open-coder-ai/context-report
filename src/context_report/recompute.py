"""Recompute a report's `re-derivable` rows from the artifact itself, and say which disagree."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from context_report.produce.cost import METHOD, NAMES_ONLY, SURFACE
from context_report.produce.discover import discover_hooks, is_plugin
from context_report.produce.findings import PROBLEM
from context_report.produce.run import EXEC_ATTRIBUTES, declares_hooks, derived_rows
from context_report.produce.static import UNIX_ONLY, resolve
from context_report.rows import (
    ATTRIBUTES,
    FAILED,
    NOT_APPLICABLE,
    PASSED,
    RE_DERIVABLE,
    WARNED,
)
from context_report.statement import digest_path
from context_report.verify import Diff, recompute_rows, rows_match

#: More latency samples than this would let a report keep its verifier busy for hours.
MAX_SAMPLES = 1000
#: What `cost.context_tokens` was counted by in reports of 0.1.0 to 0.4.0.
_OLDER_METHODS = ("approx-regex-v1", "approx-regex-v2")
_OLD_WAY = "counted the old way: names and descriptions, without the rest of the agent's own list"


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
    #: attribute -> how a row that was checked differs from what this version would write.
    noted: dict[str, str] = field(default_factory=dict)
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


def _result_of(findings: list[dict[str, Any]]) -> str:
    if any(f.get("severity") == PROBLEM for f in findings):
        return FAILED
    return WARNED if findings else PASSED


def _without_unix(row: dict[str, Any]) -> dict[str, Any]:
    """A conformance row without what only Linux and macOS can see of a script.

    A row whose result does not follow from its own findings is left as it is, to be refused.
    """
    values = row.get("values") or {}
    listed = values.get("findings")
    listed = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    if row.get("result") != _result_of(listed):
        return row
    kept = [f for f in listed if not UNIX_ONLY.fullmatch(str(f.get("message")))]
    values = {**values, "findings": kept}
    return {**row, "result": _result_of(kept), "values": values, "reasoning": None}


def _unseen_on_windows(
    reported: list[dict[str, Any]], derived: dict[str, dict[str, Any]], subject: Path, target: str
) -> dict[str, str]:
    """On Windows, the rows that rest on whether the plugin's own scripts may be executed.

    The artifact decides which, not the report. What else such a row says must still agree.
    """
    if os.name != "nt" or not any(
        resolve(h, subject, target).direct for h in discover_hooks(subject, target)
    ):
        return {}
    why = "Windows does not keep whether a script may be executed; this plugin starts one directly"
    unseen = {"reachability": why}
    here = derived.get("conformance")
    said = next((r for r in reported if r["attribute"] == "conformance"), None)
    if here and said and rows_match(_without_unix(said), _without_unix(here)):
        unseen["conformance"] = why + "; the rest of the row agrees"
    return unseen


def _really_is(subject: Path, kind: str, target: str, given: str | None) -> str | None:
    """What the artifact is, when the report calls it something whose hooks nobody looks for.

    One hook of a skill, with its command given, may be reported by itself; and any text file may be
    an agent's instructions, whatever its front matter says.
    """
    if kind != "plugin" and subject.is_dir() and is_plugin(subject, target):
        return "plugin"
    alone = "skill" if subject.is_dir() else "subagent"
    if given or (kind == "instruction-file" and not subject.is_dir()):
        return None
    hidden = kind not in ("plugin", alone) and declares_hooks(subject, alone, target)
    return alone if hidden else None


def _counted_otherwise(reported: list[dict[str, Any]]) -> dict[str, str]:
    """The rows an older version counted in its own way, and which are neither true nor false."""
    return {
        row["attribute"]: f"it was counted by another method, {method}; this version counts by "
        f"{METHOD}. Ask for a report made with this version, or check it with the one that made it"
        for row in reported
        if row["attribute"] == "cost.context_tokens" and row["basis"] == RE_DERIVABLE
        if (method := (row.get("conditions") or {}).get("tokenizer")) in _OLDER_METHODS
    }


def _names_only(reported: list[dict[str, Any]]) -> bool:
    """Whether the tokens were counted as 0.5 did: this version still can, to check such a row."""
    return any(
        row["attribute"] == "cost.context_tokens"
        and row["basis"] == RE_DERIVABLE
        and (row.get("conditions") or {}).get("tokenizer") == METHOD
        and (row.get("conditions") or {}).get("surface") == NAMES_ONLY
        for row in reported
    )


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
    old_way = _names_only(reported)
    derived = {
        r.attribute: r.to_dict()
        for r in derived_rows(
            subject=subject,
            subject_kind=kind,
            target=target["name"],
            binding=binding,
            env=env,
            n=1 if "cost.latency_ms" in refused else n,
            run_hooks=run_hooks,
            hook_command=given,
            surface=NAMES_ONLY if old_way else SURFACE,
        )
    }
    refused.update(_counted_otherwise(reported))
    for attribute in refused:
        derived.pop(attribute, None)
    not_recomputed = (
        _unseen_on_windows(reported, derived, subject, target["name"]) if kind == "plugin" else {}
    )
    for attribute in not_recomputed:
        derived.pop(attribute, None)
    said = {row["attribute"]: row.get("result") for row in reported}
    really = _really_is(subject, kind, target["name"], given)
    for attribute in EXEC_ATTRIBUTES:
        if really:  # its hooks would go unmentioned
            derived.pop(attribute, None)
            why = f"the artifact is a {really}; the report names another kind: {kind}"
            refused[attribute] = why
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
        noted={"cost.context_tokens": _OLD_WAY} if old_way else {},
        refused={a: why for a, why in refused.items() if a in checked},
        missing=[a for a in ATTRIBUTES if a in must_be_checkable - named],
        relabelled=[a for a in ATTRIBUTES if a in must_be_checkable & claimed],
    )
