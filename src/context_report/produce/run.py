"""`context-report produce`: run every v0.1 producer against one artifact for one target agent."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from context_report import __version__, terminal
from context_report.produce import added, aggregate, discover, payloads, static
from context_report.produce.conformance import conformance_row
from context_report.produce.cost import SURFACE, context_tokens_row, latency_rows
from context_report.produce.fault import client_dependent_rows, malformed_output_row
from context_report.produce.parts import (
    beside,
    hooks_inside,
    parts_of,
    plugin_name,
    uncounted,
)
from context_report.produce.reachability import reachability_row, start_folders
from context_report.produce.workdir import NO_BYTECODE, scoped_environ, workdir
from context_report.rows import (
    ATTRIBUTES,
    CLAIMED,
    ERROR,
    NOT_APPLICABLE,
    NOT_AVAILABLE,
    Row,
    not_applicable_for,
    not_measured,
)
from context_report.statement import (
    SUBJECT_KINDS,
    Producer,
    Target,
    digest_path,
    now_utc,
    statement,
    validate,
)
from context_report.terminal import printable
from context_report.write import NotWrittenError, is_statement, refusal, write_text

DEFAULT_PRODUCER_ID = "https://github.com/open-coder-ai/context-report#local"
EXECUTABLE_KINDS = frozenset({"plugin", "hook", "mcp-server"})
EXEC_ATTRIBUTES = (
    "reachability",
    "fault.malformedOutput",
    "cost.latency_ms",
    "fault.scriptMissing",
    "fault.interpreterMissing",
    "fault.timeout",
)
_ORDER = {name: i for i, name in enumerate(ATTRIBUTES)}


def _recorded(given: dict[str, str]) -> dict[str, str]:
    """The caller's variables by name only: a report is made to be shared, and one may be secret."""
    return {**NO_BYTECODE, **dict.fromkeys(given, "<given>")}


def _with_environment(row: Row, env: dict[str, str]) -> Row:
    """Record the variables the command was run under; a hook's reachability depends on them."""
    if not env:
        return row
    return dataclasses.replace(row, environment={**(row.environment or {}), "env": dict(env)})


def _with_payload(row: Row, provenance: dict[str, Any]) -> Row:
    """Record which payload shape probed the hook; a generic shape may have hit an early exit."""
    return dataclasses.replace(row, conditions={**(row.conditions or {}), "payload": provenance})


def _exec_rows_without_a_run(
    result: str, why: str, subject_kind: str, binding: tuple[object, ...]
) -> list[Row]:
    return [
        not_measured(attr, result, why, inputs=(subject_kind,), binding=binding)
        for attr in EXEC_ATTRIBUTES
    ]


def _why_nothing_runs(subject_kind: str) -> str:
    if subject_kind not in EXECUTABLE_KINDS:
        return f"subjectKind {subject_kind} has nothing to execute"
    return "no hook command was declared for this artifact"


def _told_of_unread(
    rows: list[Row], unread: tuple[str, ...], binding: tuple[object, ...]
) -> list[Row]:
    """The rows on a plugin's hooks, which must not pass over a file that may hold more of them."""
    if not unread:
        return rows
    why = f"{', '.join(unread)} may declare hooks, but the block at the top can't be read"
    out = []
    for row in rows:
        if row.result == NOT_APPLICABLE:
            out.append(
                not_measured(row.attribute, NOT_AVAILABLE, why, inputs=unread, binding=binding)
            )
        elif row.attribute == "reachability" and row.values is not None:
            out.append(dataclasses.replace(row, values={**row.values, "notRead": list(unread)}))
        else:
            out.append(row)
    return out


def declares_hooks(subject: Path, subject_kind: str, target: str) -> bool:
    """Whether a skill or agent file has hooks of its own, or may have some that can't be read."""
    if subject_kind not in ("skill", "subagent"):
        return False
    inside_parts = hooks_inside(subject, subject_kind, target)
    return bool(inside_parts.unread or any(h for p in inside_parts.found.values() for _, h in p))


def _apply_applicability(
    rows: list[Row], subject_kind: str, binding: tuple[object, ...]
) -> list[Row]:
    """A (kind, attribute) pair the spec lists as not applicable is a NotApplicable row, always."""
    excluded = not_applicable_for(subject_kind)
    out = []
    for row in rows:
        if row.attribute not in excluded or row.result == NOT_APPLICABLE:
            out.append(row)
            continue
        out.append(
            not_measured(
                row.attribute,
                NOT_APPLICABLE,
                f"{row.attribute} does not apply to subjectKind {subject_kind} in v0.1",
                basis=row.basis,
                inputs=(subject_kind,),
                binding=binding,
            )
        )
    return out


def _plugin_exec_rows(  # noqa: PLR0913 -- the plugin's whole measurement configuration
    subject: Path,
    target: str,
    env: dict[str, str],
    n: int,
    binding: tuple[object, ...],
    *,
    run_hooks: bool,
) -> list[Row]:
    """The six executable rows for a plugin: its pre-tool hooks run, every other hook read.

    `env` is the plugin's own root variables (e.g. `CLAUDE_PLUGIN_ROOT`) merged with whatever the
    caller passed -- the caller wins, so `--env` can still override a discovered default.
    With `run_hooks` false, the rows that need a run are left out rather than guessed.
    """
    if discover.layout(target) is None:
        known = ", ".join(discover.targets())
        why = f"where {target} keeps a plugin's hooks is not recorded; known agents: {known}"
        return _exec_rows_without_a_run(NOT_AVAILABLE, why, "plugin", binding)
    bundle = discover.read_bundle(subject, target)
    if bundle.unreadable:  # what they declare is unknown, which is not the same as "no hooks"
        why = "; ".join(f"{f.path} {f.message}" for f in bundle.unreadable)
        return _exec_rows_without_a_run(ERROR, why, "plugin", binding)
    hooks = discover.hooks_in(bundle)
    if not hooks:
        why = "the plugin's hooks files declare no hook that runs a command"
        return _exec_rows_without_a_run(NOT_APPLICABLE, why, "plugin", binding)
    events = payloads.pre_tool_events(target)
    pre_hooks = [h for h in hooks if h.event in events]
    others = [h for h in hooks if h not in pre_hooks]
    read = [(h, static.resolve(h, subject, target)) for h in others]
    setting = discover.user_setting(target)
    read += [(h, static.resolve(h, subject, target)) for h in pre_hooks if setting in h.command]
    if not pre_hooks:
        why = f"the plugin declares hooks, but none on {target}'s pre-tool event"
        rows = [
            r
            for r in _exec_rows_without_a_run(NOT_APPLICABLE, why, "plugin", binding)
            if r.attribute != "reachability"
        ]
        payload, _ = payloads.pre_tool_payload(target, "true", cwd=str(subject))
        reach = aggregate.aggregate_reachability(
            [], subject, payload=payload, read=read, binding=binding
        )
        return [reach, *rows]
    client_rows = client_dependent_rows(target, binding=binding)
    if not run_hooks:
        return client_rows

    used = list(dict.fromkeys(h.event for h in pre_hooks))
    with workdir(subject, target) as work, scoped_environ({**work.variables, **env}):
        shaped = {
            e: payloads.pre_tool_payload(target, "true", cwd=str(work.plugin), event=e)
            for e in used
        }
        sent = {e: payload for e, (payload, _) in shaped.items()}
        reach = aggregate.aggregate_reachability(
            pre_hooks,
            work.plugin,
            payload=sent,
            read=read,
            folders=start_folders(target, used[0]),
            binding=binding,
        )
        malformed = aggregate.aggregate_malformed_output(
            pre_hooks,
            work.plugin,
            target=target,
            control_payload=sent,
            skipped=others,
            binding=binding,
        )
        recorded = {**work.recorded, **_recorded(env)}
        latency = aggregate.aggregate_latency(
            pre_hooks,
            sent,
            n=n,
            cwd=str(work.plugin),
            env_note={"env": recorded},
            skipped=others,
            binding=binding,
        )
    known = [provenance for _, provenance in shaped.values()]
    probe = known[0] if len(known) == 1 else {"shapes": known}
    return [
        _with_environment(_with_payload(reach, probe), recorded),
        _with_environment(_with_payload(malformed, probe), recorded),
        _with_payload(latency, probe),
        *client_rows,
    ]


def _command_exec_rows(  # noqa: PLR0913 -- the hook's whole measurement configuration
    subject: Path,
    target: str,
    hook_command: str,
    *,
    env: dict[str, str],
    n: int,
    binding: tuple[object, ...],
) -> list[Row]:
    """The six executable rows for one hook command the caller named.

    It runs in a copy, so the command's own mention of the subject is pointed there; the rows write
    `<subject>` for it. It gets no variable a plugin would: a command that needs one starts only if
    the caller gave it with `--env`.
    """
    if not subject.is_dir():
        raise ValueError("--hook-command needs a folder as --subject: the one its script is in")
    recorded = _recorded(env)
    with workdir(subject, target) as work, scoped_environ(env):
        command, named = hook_command, hook_command
        for own in dict.fromkeys((str(subject.absolute()), str(subject.resolve()), str(subject))):
            if len(own) > 1 and own != subject.name:
                whole = re.compile(re.escape(own) + r"(?=[/\s\"';|&)]|$)")
                command = whole.sub(lambda _: str(work.plugin), command)
                named = whole.sub("<subject>", named)
        payload, provenance = payloads.pre_tool_payload(target, "true", cwd=str(work.plugin))
        reach = reachability_row(
            command, work.plugin, payload=payload, named=named, binding=binding
        )
        malformed = malformed_output_row(
            command,
            work.plugin,
            target=target,
            control_payload=payload,
            named=named,
            binding=binding,
        )
        latency = latency_rows(
            command,
            payload,
            n=n,
            cwd=str(work.plugin),
            env_note={"env": recorded},
            named=named,
            binding=binding,
        )
    return [
        _with_environment(_with_payload(reach, provenance), recorded),
        _with_environment(_with_payload(malformed, provenance), recorded),
        _with_payload(latency, provenance),
        *client_dependent_rows(target, binding=binding),
    ]


def derived_rows(  # noqa: PLR0913 -- keyword-only; everything a row's inputHash can depend on
    *,
    subject: Path,
    subject_kind: str,
    target: str,
    binding: tuple[object, ...],
    hook_command: str | None = None,
    env: dict[str, str] | None = None,
    n: int = 50,
    run_hooks: bool = True,
    surface: str = SURFACE,
) -> list[Row]:
    """Every `re-derivable` row: what `produce` writes and what `verify` recomputes.

    With `run_hooks` false nothing from the subject is executed, and the rows that would need it
    are absent from the result. `surface` is how the row of tokens is counted.
    """
    env = dict(env or {})
    if subject_kind == "plugin":
        # A plugin is self-describing: its own hooks.json says what runs and when, so a passed
        # --hook-command (a usage error the CLI already rejects) is simply ignored here too.
        rows = _plugin_exec_rows(subject, target, env, n, binding, run_hooks=run_hooks)
        bundle = discover.read_bundle(subject, target)
        rows = _told_of_unread(rows, bundle.unread_parts, binding)
        manifest = bundle.manifest
        said = added.unmeasured(target, discover.hooks_in(bundle))
        said += added.unstarted(target, discover.not_commands(bundle, target))
    else:
        manifest, said = None, []
        if hook_command:
            rows = _command_exec_rows(subject, target, hook_command, env=env, n=n, binding=binding)
        elif declares_hooks(subject, subject_kind, target):
            why = (
                f"the {subject_kind} declares hooks; whether they start can only be told where it "
                "is installed, so make the report on the plugin it belongs to"
            )
            rows = _exec_rows_without_a_run(NOT_AVAILABLE, why, subject_kind, binding)
        else:
            why = _why_nothing_runs(subject_kind)
            rows = _exec_rows_without_a_run(NOT_APPLICABLE, why, subject_kind, binding)
    parts = parts_of(subject, subject_kind, target, manifest)
    more = beside(subject, parts)
    rows.append(
        context_tokens_row(
            [*parts, *more.parts],
            root=subject,
            target=target,
            surface=surface,
            plugin=plugin_name(manifest),
            left_out=[*uncounted(subject, subject_kind, target, manifest), *more.left_out, *said],
            binding=binding,
        )
    )
    rows.append(conformance_row(subject, subject_kind, target, binding=binding))
    unmeasured = {
        "decision": "no declared positive/negative cases were supplied; v0.1 has no decision "
        "replay",
        "interference": "no co-installed artifacts were declared; v0.1 producer does not measure "
        "interference",
    }
    rows.extend(
        not_measured(attr, NOT_AVAILABLE, why, inputs=(subject_kind,), binding=binding)
        for attr, why in unmeasured.items()
    )
    return _apply_applicability(rows, subject_kind, binding)


def produce_statement(  # noqa: PLR0913 -- keyword-only; these are the CLI's flags
    *,
    subject: Path,
    subject_kind: str,
    target: str,
    hook_command: str | None = None,
    env: dict[str, str] | None = None,
    producer_id: str = DEFAULT_PRODUCER_ID,
    n: int = 50,
    client_version: str | None = None,
    efficacy_row: Row | None = None,
    byproducts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Every v0.1 attribute gets a row. What v0.1 cannot measure says so; nothing is silent.

    `efficacy_row` is the measured row from the efficacy engine when a run produced one; without
    it the row is the honest NotAvailable. `byproducts` lists what the run recorded (transcripts).
    """
    if subject_kind not in SUBJECT_KINDS:
        raise ValueError(f"subjectKind must be one of {SUBJECT_KINDS}, not {subject_kind!r}")
    env = dict(env or {})
    started = now_utc()
    digest_before = digest_path(subject)  # the artifact as the user has it, before anything runs
    # Every inputHash starts with these three, so a row is bound to this subject and this target.
    binding: tuple[object, ...] = (digest_before, target, client_version)
    rows = derived_rows(
        subject=subject,
        subject_kind=subject_kind,
        target=target,
        binding=binding,
        hook_command=hook_command,
        env=env,
        n=n,
    )
    if efficacy_row is not None:
        if efficacy_row.attribute != "efficacy":
            raise ValueError(f"efficacy_row must be an efficacy row, not {efficacy_row.attribute}")
        rows.append(efficacy_row)
    else:
        rows.append(
            not_measured(
                "efficacy",
                NOT_AVAILABLE,
                "efficacy (paired ablation) was not run; use `context-report run` with models",
                basis=CLAIMED,
            )
        )
    rows = _apply_applicability(rows, subject_kind, binding)
    rows.sort(key=lambda r: _ORDER.get(r.attribute, len(_ORDER)))

    if (
        digest_path(subject) != digest_before
    ):  # a producer bug: measuring must not alter the subject
        raise ValueError(
            "a producer changed the subject while measuring it; refusing to bind a statement to "
            "an artifact that no longer matches what the user has"
        )

    args_blob = json.dumps(
        {
            "subjectKind": subject_kind,
            "target": target,
            "hookCommand": hook_command,
            "env": sorted(env),
            "n": n,
            "clientVersion": client_version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    configuration = [
        {
            "name": "produce-args",
            "digest": {"sha256": hashlib.sha256(args_blob.encode("utf-8")).hexdigest()},
            "mediaType": "application/json",
        }
    ]
    stmt = statement(
        subject_name=subject.resolve().name,
        subject_sha256=digest_before,
        subject_kind=subject_kind,
        target=Target(target, client_version),
        producer=Producer(producer_id, {"context-report": __version__}),
        rows=rows,
        started_on=started,
        finished_on=now_utc(),
        configuration=configuration,
        byproducts=byproducts,
    )
    errors = validate(stmt)
    if errors:  # a producer bug, never a user error -- surface loudly
        raise ValueError("produced statement failed its own schema: " + "; ".join(errors))
    return stmt


def _check_out_location(out: str | None, subject: Path) -> None:
    """Writing the report into the artifact would change the digest the report is bound to."""
    if out and Path(out).resolve().is_relative_to(subject.resolve()):
        raise ValueError("--out must not be inside --subject: it would change the artifact digest")


def _check_hook_command_usage(subject_kind: str, hook_command: str | None) -> None:
    """A plugin discovers its own hooks; naming one on the command line is a usage mistake."""
    if subject_kind == "plugin" and hook_command:
        raise ValueError(
            "--hook-command is not allowed with --kind plugin: plugins are self-describing, "
            "their hooks are discovered from the bundle's own hooks file"
        )


def parse_env(pairs: list[str]) -> dict[str, str]:
    env: dict[str, str] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ValueError(f"--env expects VAR=VALUE, got {pair!r}")
        key, value = pair.split("=", 1)
        env[key] = value
    return env


def add_produce_parser(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "produce",
        help="write a report others can verify; for a plugin this runs its hooks",
        description="Measure one artifact for one agent and write a report others can verify. "
        "For a plugin this runs its hooks, in a copy but with your permissions: use it only on "
        "code you trust. To look without running anything, use `check`.",
    )
    p.add_argument("--subject", required=True, help="artifact path (file or directory)")
    p.add_argument("--kind", required=True, choices=SUBJECT_KINDS, dest="subject_kind")
    p.add_argument("--target", required=True, choices=discover.targets(), help="the agent")
    p.add_argument("--hook-command", default=None, help="the hook command exactly as registered")
    p.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="VAR=VALUE",
        help="a variable for the hooks; the report holds its name, never its value",
    )
    p.add_argument("--producer-id", default=DEFAULT_PRODUCER_ID)
    p.add_argument("--client-version", default=None)
    p.add_argument("--n", type=int, default=50, help="latency samples")
    p.add_argument("--out", default=None, help="write the statement here instead of stdout")


def run_produce(args: argparse.Namespace) -> int:
    try:
        _check_hook_command_usage(args.subject_kind, args.hook_command)
        env = parse_env(args.env)
        subject = Path(args.subject)
        if not subject.exists():
            raise FileNotFoundError(args.subject)
        _check_out_location(args.out, subject)
        if args.out and (why := refusal(args.out, is_statement)):  # before any hook is run
            raise NotWrittenError(why)
        stmt = produce_statement(
            subject=subject,
            subject_kind=args.subject_kind,
            target=args.target,
            hook_command=args.hook_command,
            env=env,
            producer_id=args.producer_id,
            n=args.n,
            client_version=args.client_version,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)  # noqa: T201
        return 2
    text = terminal.as_json(stmt) + "\n"
    if args.out:
        write_text(args.out, text, ours=is_statement)
    else:
        sys.stdout.write(text)
    return 0
