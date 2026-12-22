"""Aggregate the three per-hook producers over a plugin's several pre-tool hooks into one row."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from context_report.produce.cost import latency_rows
from context_report.produce.discover import Hook
from context_report.produce.fault import (
    CONTROL_CASE,
    MALFORMED_OUTPUT_ATTRIBUTE,
    MALFORMED_OUTPUT_REASONING,
    hashed_cases,
    malformed_cases,
    malformed_output_row,
)
from context_report.produce.payloads import portable
from context_report.produce.reachability import ATTRIBUTE as REACHABILITY_ATTRIBUTE
from context_report.produce.reachability import CWD_LABELS, reachability_row
from context_report.produce.static import BROKEN, UNKNOWN, Resolution
from context_report.rows import (
    ERROR,
    FAILED,
    NOT_AVAILABLE,
    PASSED,
    PERCENTILES,
    RE_DERIVABLE,
    Measurement,
    Row,
    input_hash,
    not_measured,
)

#: Why latency and malformed-input rows leave a hook out: both are defined per tool call.
SKIPPED_REASON = "this row is measured per tool call, so for pre-tool hooks only"


def _hooks_condition(hooks: list[Hook]) -> list[dict[str, str]]:
    """`conditions.hooks`: the hook ids and commands an aggregate row was computed over."""
    return [{"hook_id": h.hook_id, "command": h.command} for h in hooks]


def _skipped_hooks(skipped: list[Hook]) -> list[dict[str, str]]:
    return [
        {"hook_id": h.hook_id, "event": h.event, "command": h.command, "reason": SKIPPED_REASON}
        for h in skipped
    ]


def _run_hooks(
    hooks: list[Hook],
    subject: Path,
    payload: dict[str, Any],
    *,
    folders: tuple[str, ...],
    binding: tuple[object, ...],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Each hook's own reachability values, and the ids of the hooks that could not be measured."""
    per_hook: dict[str, dict[str, Any]] = {}
    errored: list[str] = []
    for h in hooks:
        row = reachability_row(
            h.command,
            subject,
            payload=payload,
            folders=folders,
            argv=h.argv,
            binding=binding,
        )
        if row.result == ERROR:
            errored.append(h.hook_id)
        else:
            per_hook[h.hook_id] = {"method": "run", **row.values}
    return per_hook, errored


def aggregate_reachability(  # noqa: PLR0913 -- keyword-only; the probe's whole configuration
    hooks: list[Hook],
    subject: Path,
    *,
    payload: dict[str, Any],
    read: list[tuple[Hook, Resolution]] = (),
    folders: tuple[str, ...] = CWD_LABELS,
    binding: tuple[object, ...] = (),
) -> Row:
    """reachability across every hook: FAILED if any hook cannot start from some folder.

    `hooks` (the pre-tool ones) are run from each of `folders`. `read` holds every other hook with
    what its command says about whether it can start: running those would fire a session-start or
    stop hook outside any session. One whose command cannot be followed is listed in
    `values.skippedHooks`; when that is all there is, the row is NotAvailable.

    A hook whose own run errors (a subprocess exception, not a result) makes the whole aggregate
    an honest Error naming that hook -- there is no measured answer to combine.
    """
    hooks_cond = _hooks_condition([*hooks, *(h for h, _ in read)])
    inputs = (hooks_cond, portable(payload), list(folders))
    per_hook, errored = _run_hooks(hooks, subject, payload, folders=folders, binding=binding)
    if errored:
        return not_measured(
            REACHABILITY_ATTRIBUTE,
            ERROR,
            f"reachability could not be measured for hook(s): {', '.join(errored)}",
            inputs=inputs,
            binding=binding,
        )
    unreachable = {c for v in per_hook.values() for c in v["unreachable_from"]}
    ran = bool(per_hook)
    broken = [r.finding for _, r in read if r.status == BROKEN]
    unknown = [(h, r) for h, r in read if r.status == UNKNOWN]
    for h, r in read:
        if r.status != UNKNOWN:
            starts = r.status != BROKEN
            per_hook[h.hook_id] = {"method": "read", "starts": starts, "detail": r.detail}
    if not per_hook:
        why = "; ".join(f"{h.hook_id}: {r.detail}" for h, r in unknown)
        return not_measured(
            REACHABILITY_ATTRIBUTE,
            NOT_AVAILABLE,
            f"no hook could be judged by reading its command ({why}), and only pre-tool hooks "
            "are run",
            inputs=inputs,
            binding=binding,
        )
    values: dict[str, Any] = {
        "perHook": per_hook,
        "reachable_from": [c for c in folders if ran and c not in unreachable],
        "unreachable_from": [c for c in folders if c in unreachable],
    }
    if unknown:
        values["skippedHooks"] = [
            {"hook_id": h.hook_id, "event": h.event, "command": h.command, "reason": r.detail}
            for h, r in unknown
        ]
    return Row(
        attribute=REACHABILITY_ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=FAILED if unreachable or broken else PASSED,
        input_hash=input_hash(*binding, REACHABILITY_ATTRIBUTE, *inputs),
        conditions={"cwdTested": list(folders) if ran else [], "hooks": hooks_cond},
        values=values,
        reasoning="; ".join(f.message for f in broken) or None,
        evidence=(),
    )


def aggregate_malformed_output(  # noqa: PLR0913 -- keyword-only; the probe's whole configuration
    hooks: list[Hook],
    subject: Path,
    *,
    target: str,
    control_payload: dict[str, Any] | None,
    skipped: list[Hook] = (),
    binding: tuple[object, ...] = (),
) -> Row:
    """fault.malformedOutput across every measured hook.

    `wouldAllowAny` is the OR over hooks and malformed cases. The benign control is left out: a
    hook is meant to allow that one.
    """
    hooks_cond = _hooks_condition(hooks)
    cases = malformed_cases(control_payload)
    case_values = hashed_cases(control_payload)
    per_hook: dict[str, dict[str, Any]] = {}
    errored: list[str] = []
    would_allow_any = False
    for h in hooks:
        row = malformed_output_row(
            h.command,
            subject,
            target=target,
            control_payload=control_payload,
            argv=h.argv,
            binding=binding,
        )
        if row.result == ERROR:
            errored.append(h.hook_id)
            continue
        per_hook[h.hook_id] = dict(row.values)
        would_allow_any = would_allow_any or any(
            case["would_allow"] for name, case in row.values.items() if name != CONTROL_CASE
        )
    if errored:
        return not_measured(
            MALFORMED_OUTPUT_ATTRIBUTE,
            ERROR,
            f"fault.malformedOutput could not be measured for hook(s): {', '.join(errored)}",
            inputs=(hooks_cond, case_values, target),
            binding=binding,
        )
    values: dict[str, Any] = {"perHook": per_hook, "wouldAllowAny": would_allow_any}
    if skipped:
        values["skippedHooks"] = _skipped_hooks(skipped)
    return Row(
        attribute=MALFORMED_OUTPUT_ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=PASSED,
        input_hash=input_hash(
            *binding, MALFORMED_OUTPUT_ATTRIBUTE, hooks_cond, case_values, target
        ),
        conditions={"cwd": "root", "cases": list(cases), "target": target, "hooks": hooks_cond},
        values=values,
        reasoning=MALFORMED_OUTPUT_REASONING,
    )


def aggregate_latency(  # noqa: PLR0913 -- keyword-only; the probe's whole configuration
    hooks: list[Hook],
    payload: dict[str, Any],
    *,
    n: int,
    cwd: str,
    env_note: dict[str, Any] | None,
    skipped: list[Hook] = (),
    binding: tuple[object, ...] = (),
) -> Row:
    """cost.latency_ms across every measured hook: the total is the sum of the per-hook stats.

    `measurement.stddev` is left unset on the total: the spec's sum-across-hooks rule names
    percentiles/min/max/mean only, and combining independent stddevs into one number the same
    way would assert a precision nobody derived.
    """
    hooks_cond = _hooks_condition(hooks)
    per_hook: dict[str, dict[str, Any]] = {}
    errored: list[str] = []
    measurements: list[Measurement] = []
    environment: dict[str, Any] | None = None
    for h in hooks:
        row = latency_rows(
            h.command, payload, n=n, cwd=cwd, env_note=env_note, argv=h.argv, binding=binding
        )
        if row.result == ERROR:
            errored.append(f"{h.hook_id} ({row.reasoning})")
            continue
        assert row.measurement is not None  # PASSED latency rows always carry a measurement
        per_hook[h.hook_id] = row.measurement.to_dict()
        measurements.append(row.measurement)
        environment = row.environment
    if errored:
        return not_measured(
            "cost.latency_ms",
            ERROR,
            f"latency could not be measured for hook(s): {'; '.join(errored)}",
            inputs=(hooks_cond, portable(payload), n),
            binding=binding,
        )
    total = Measurement(
        unit="ms",
        n=n,
        percentiles={str(p): sum(m.percentiles[str(p)] for m in measurements) for p in PERCENTILES},
        min=sum(m.min for m in measurements),
        max=sum(m.max for m in measurements),
        mean=sum(m.mean for m in measurements),
    )
    values: dict[str, Any] = {"perHook": per_hook}
    if skipped:
        values["skippedHooks"] = _skipped_hooks(skipped)
    return Row(
        attribute="cost.latency_ms",
        basis=RE_DERIVABLE,
        result=PASSED,
        input_hash=input_hash(*binding, "cost.latency_ms", hooks_cond, portable(payload), n),
        environment_sensitive=True,
        environment=environment,
        measurement=total,
        conditions={"n": n, "aggregation": "sum-across-hooks", "hooks": hooks_cond},
        values=values,
    )
