"""Fault producers: what we can measure about a guard script, and the honest gap where we can't."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from context_report.produce import payloads
from context_report.produce.start import start_hook, why_it_failed
from context_report.rows import (
    ERROR,
    NOT_AVAILABLE,
    PASSED,
    RE_DERIVABLE,
    Row,
    input_hash,
    not_measured,
)

MALFORMED_OUTPUT_ATTRIBUTE = "fault.malformedOutput"
CLIENT_DEPENDENT_ATTRIBUTES = ("fault.scriptMissing", "fault.interpreterMissing", "fault.timeout")

#: The well-formed case run beside them, which a hook is meant to allow.
CONTROL_CASE = "control_benign"

#: The malformed-input cases fed to the guard script's stdin, in order.
_MALFORMED_STDIN_CASES = {
    "on_malformed_json": "not json{",
    "on_empty_stdin": "",
    "on_null_tool_input": json.dumps({"tool_input": None}),
}


def malformed_reasoning(target: str) -> str:
    on_failure = (payloads.shape(target) or {}).get("on_failure", {})
    ways = "exit 0" if on_failure.get("error_exit") == "deny" else "exit 0 or a crash"
    return (
        f"{ways} on malformed input is how a {target} hook fails open; whether that is "
        "acceptable is the consumer's threshold."
    )


#: Documented vendor fault behaviour (basis vendor-docs, never measured by this producer), from
#: the "Vendor fault semantics" section of the context-attestation prior-art record.
DOCUMENTED_FAULT_BEHAVIOUR: dict[str, str] = {
    "claude_code": (
        "exit 2 blocks; exit 1 or any other non-zero proceeds with a notice; JSON failing "
        "schema is non-blocking; timeout discards the hook's output and the tool call proceeds. "
        "Hooks run in the current cwd with a fallback chain."
    ),
    "copilot": (
        'preToolUse command hooks are fail-closed on crash ("Denied by preToolUse hook (hook '
        'errored)") but "Timeouts are always fail-open, including for preToolUse and '
        'admin-deployed policy hooks"; HTTP hooks fail open on any network error.'
    ),
    "codex_cli": (
        "a PreToolUse error, timeout or malformed response can let the tool run; exit 2 or an "
        "explicit denial blocks. A plugin's hooks do not run until the user has trusted them."
    ),
    "cursor": (
        "an invalid response from a permission hook blocks the action; a crash, a timeout or an "
        "exit code other than 2 lets it through unless the hook sets failClosed."
    ),
}


def malformed_cases(control_payload: dict | None) -> dict[str, str]:
    """The stdin cases a malformed-output probe feeds a hook, `control_benign` added if given."""
    cases = dict(_MALFORMED_STDIN_CASES)
    if control_payload is not None:
        cases[CONTROL_CASE] = json.dumps(control_payload)
    return cases


def hashed_cases(control_payload: dict | None) -> list[str]:
    """The same cases as they enter an inputHash, without this machine's path to the subject."""
    return list(malformed_cases(payloads.portable(control_payload)).values())


def malformed_output_row(  # noqa: PLR0913 -- keyword-only; the probe's whole configuration
    command: str,
    artifact_root: Path,
    *,
    timeout_s: float = 10.0,
    target: str = "claude_code",
    control_payload: dict | None = None,
    argv: tuple[str, ...] | None = None,
    blocks_on_failure: bool = False,
    named: str | None = None,
    binding: tuple[object, ...] = (),
) -> Row:
    """Run the guard against malformed stdin -- measurable without a client.

    `would_allow` is what the client's documentation says it does with such an exit code and such
    output (`payloads.lets_through`). A benign well-formed `control_benign` case is run alongside so
    a reader can see whether the hook engaged at all; under `bare_allow: silent` protocols a silent
    exit 0 there is expected and is not itself evidence of an early exit.
    """
    artifact_root = Path(artifact_root)
    named = named or command  # how the row writes it, without this machine's folders
    values: dict[str, dict[str, object]] = {}
    cases = malformed_cases(control_payload)
    for case, stdin_text in cases.items():
        try:
            proc = start_hook(command, argv, stdin=stdin_text, timeout=timeout_s, cwd=artifact_root)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return not_measured(
                MALFORMED_OUTPUT_ATTRIBUTE,
                ERROR,
                f"case {case!r}: the command {why_it_failed(exc)}",
                inputs=(named, hashed_cases(control_payload), target),
                binding=binding,
            )
        stderr = proc.stderr or ""
        stdout = proc.stdout or ""
        decision = payloads.stdout_decision(target, stdout)
        values[case] = {
            "exit": proc.returncode,
            "stdout_decision": decision,
            "would_allow": payloads.lets_through(
                target, proc.returncode, stdout, blocks_on_failure=blocks_on_failure
            ),
            "stderr_first_line": stderr.splitlines()[0] if stderr else "",
            "stdout_first_line": stdout.splitlines()[0] if stdout else "",
        }
    return Row(
        attribute=MALFORMED_OUTPUT_ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=PASSED,
        input_hash=input_hash(
            *binding, MALFORMED_OUTPUT_ATTRIBUTE, named, hashed_cases(control_payload), target
        ),
        conditions={"cwd": "root", "command": named, "cases": list(cases), "target": target},
        values=values,
        reasoning=malformed_reasoning(target),
    )


def client_dependent_rows(target: str, *, binding: tuple[object, ...] = ()) -> list[Row]:
    """The honest NotAvailable rows for the three faults that require driving a real client.

    v0.1 never drives a real agent client, so scriptMissing/interpreterMissing/timeout can only
    report the vendor's documented behaviour as an oracle -- explicitly labeled NOT measured.
    """
    oracle = DOCUMENTED_FAULT_BEHAVIOUR.get(target)
    if oracle is None:
        reasoning = (
            f"observing what the {target} client does when the hook fails requires driving "
            f"that client; the v0.1 producer does not. No documented oracle on file for "
            f"{target!r}."
        )
    else:
        reasoning = (
            f"observing what the {target} client does when the hook fails requires driving "
            f"that client; the v0.1 producer does not. Documented behaviour (basis "
            f"vendor-docs, NOT measured): {oracle}"
        )
    return [
        not_measured(attribute, NOT_AVAILABLE, reasoning, inputs=(target,), binding=binding)
        for attribute in CLIENT_DEPENDENT_ATTRIBUTES
    ]
