"""`context-report check|produce|verify`: statements of fact about artifacts, and what to fix."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

from context_report import __version__
from context_report.check import add_check_parser, run_check
from context_report.efficacy.cli import add_efficacy_parser, run_efficacy
from context_report.produce.run import add_produce_parser, parse_env, run_produce
from context_report.recompute import Recomputation, recompute
from context_report.run.cli import add_run_parser, run_run
from context_report.run.ingest_cli import add_ingest_eval_parser, run_ingest_eval
from context_report.run.judge_cli import (
    add_compare_parser,
    add_judge_parser,
    run_compare,
    run_judge,
)
from context_report.verify import Verification, verify_statement


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="context-report")
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_check_parser(subparsers)
    add_produce_parser(subparsers)
    add_efficacy_parser(subparsers)
    add_run_parser(subparsers)
    add_ingest_eval_parser(subparsers)
    add_judge_parser(subparsers)
    add_compare_parser(subparsers)

    verify_parser = subparsers.add_parser(
        "verify",
        help="check a statement is well-formed and, with --subject, that its rows are true of it",
    )
    verify_parser.add_argument("statement", help="path to the statement JSON file")
    verify_parser.add_argument(
        "--subject",
        default=None,
        help="path to the subject artifact: checks the digest and recomputes the re-derivable rows",
    )
    verify_parser.add_argument(
        "--run-hooks",
        action="store_true",
        help="also recompute the rows that run the plugin's own hooks, with your permissions",
    )
    verify_parser.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="VAR=VALUE",
        help="a variable the report was produced with; used by --run-hooks",
    )
    verify_parser.add_argument(
        "--json", action="store_true", dest="as_json", help="print the Verification as JSON"
    )
    return parser


def _row_note(attribute: str, basis: str, recomputation: Recomputation | None) -> str:
    """What recomputing said about one row; empty when nothing was recomputed."""
    if basis == "claimed":
        return " (author-reported)"
    if recomputation is None:
        return ""
    if attribute in recomputation.not_recomputed:
        return f"  not recomputed: {recomputation.not_recomputed[attribute]}"
    if any(d.attribute == attribute for d in recomputation.mismatches):
        return "  DOES NOT MATCH the artifact"
    return "  matches"


def _difference(reported: dict[str, Any], recomputed: dict[str, Any]) -> str:
    """The first thing a reader can act on: the result, then the number, then the rest."""
    if reported.get("result") != recomputed.get("result"):
        return f"report says {reported.get('result')}, the artifact gives {recomputed['result']}"
    mine, theirs = recomputed.get("measurement") or {}, reported.get("measurement") or {}
    if mine.get("mean") != theirs.get("mean") and recomputed.get("environmentSensitive") is None:
        return f"report says {theirs.get('mean')}, the artifact gives {mine.get('mean')}"
    if reported.get("inputHash") != recomputed.get("inputHash"):
        return "it was computed from other inputs, or by another version of context-report"
    return "its values differ"


def _recomputed_lines(recomputation: Recomputation, produced_by: str | None) -> list[str]:
    lines = [
        f"  {d.attribute}: {_difference(d.reported_row, d.recomputed_row)}"
        for d in recomputation.mismatches
    ]
    lines.extend(f"  {a}: the report leaves this row out" for a in recomputation.missing)
    if lines and produced_by not in (None, __version__):
        lines.append(
            f"  the report was made by context-report {produced_by} and this is {__version__}, "
            "which may count differently; compare using the same version"
        )
    done = len(recomputation.diffs)
    lines.insert(
        0,
        f"recomputed {done} row(s) from the artifact: "
        f"{done - len(recomputation.mismatches)} match, {len(recomputation.mismatches)} do not; "
        f"{len(recomputation.not_recomputed)} not recomputed",
    )
    return lines


def _human_report(
    verification: Verification,
    recomputation: Recomputation | None = None,
    produced_by: str | None = None,
) -> str:
    lines = [
        f"{row.attribute}  {row.basis}  {row.result}"
        f"{_row_note(row.attribute, row.basis, recomputation)}"
        for row in verification.rows
    ]
    lines.append("")
    lines.append(
        f"{len(verification.rows)} row(s): {len(verification.rederivable)} re-derivable, "
        f"{len(verification.claimed)} claimed (author-reported), "
        f"{len(verification.unmeasured)} unmeasured"
    )
    if verification.schema_errors:
        lines.append(f"schema errors ({len(verification.schema_errors)}):")
        lines.extend(f"  - {e}" for e in verification.schema_errors)
    if verification.subject_digest_matches is False:
        lines.append("subject digest MISMATCH: this report does not describe the given artifact")
    # Deliberately "well-formed and bound", never "good" or "passed" -- see Verification.ok.
    lines.append(f"well-formed and bound: {verification.ok}")
    if recomputation:
        lines.extend(_recomputed_lines(recomputation, produced_by))
    elif verification.subject_digest_matches is None:
        lines.append("no row was checked against the artifact; pass --subject to recompute them")
    return "\n".join(lines)


def _load_json(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns an exit code; never raises SystemExit itself."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    dispatch = {
        "check": run_check,
        "produce": run_produce,
        "efficacy": run_efficacy,
        "run": run_run,
        "ingest-eval": run_ingest_eval,
        "judge": run_judge,
        "compare": run_compare,
    }
    if args.command in dispatch:
        return dispatch[args.command](args)
    if args.command != "verify":
        return 2
    return _run_verify(args)


def _run_verify(args: argparse.Namespace) -> int:
    try:
        stmt = _load_json(args.statement)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: could not read {args.statement}: {exc}", file=sys.stderr)  # noqa: T201
        return 2

    try:
        env = parse_env(args.env)
        verification = verify_statement(stmt, subject_path=args.subject)
        recomputation = None
        if args.subject and verification.ok:  # otherwise there is nothing sound to compare
            recomputation = recompute(stmt, args.subject, run_hooks=args.run_hooks, env=env)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201
        return 2

    if args.as_json:
        doc = dataclasses.asdict(verification)
        if recomputation:
            doc["recomputation"] = {**dataclasses.asdict(recomputation), "ok": recomputation.ok}
        print(json.dumps(doc, indent=2))  # noqa: T201
    else:
        produced_by = stmt.get("predicate", {}).get("producer", {}).get("version", {})
        text = _human_report(verification, recomputation, produced_by.get("context-report"))
        print(text)  # noqa: T201

    return 0 if verification.ok and (recomputation is None or recomputation.ok) else 1


if __name__ == "__main__":
    sys.exit(main())
