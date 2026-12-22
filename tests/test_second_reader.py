"""Our facts about the agents beside agentseam's: two readers of the same pages, one mistake less.

`fixtures/agentseam.json` is a copy of its data at one commit. Where the two differ, either ours is
wrong or `KNOWN` says why it is not; an entry there that no longer differs fails too.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from context_report.produce import discover, payloads

SEAM = json.loads(
    (Path(__file__).parent / "fixtures" / "agentseam.json").read_text(encoding="utf-8")
)["agents"]
DATA = Path(discover.__file__).resolve().parents[1] / "data"
RULES = json.loads((DATA / "bundle-rules-v0.1.json").read_text(encoding="utf-8"))["targets"]
#: (agent, fact, value) -> why we do not follow agentseam there.
KNOWN = {
    ("cursor", "shell tool", "Shell"): (
        "https://cursor.com/docs/hooks shows it in the input of `preToolUse`; agentseam records no "
        "shell tool for Cursor, since its handlers use `beforeShellExecution`"
    ),
}


def _differences(agent: str) -> set[tuple[str, str, str]]:
    seam, layout = SEAM[agent], discover.layout(agent)
    assert layout is not None
    out = {("event", e) for e in set(seam["events"]) - set(RULES[agent]["events"]["names"])}
    if seam["manifest"] not in layout["manifests"]:
        out.add(("manifest", seam["manifest"]))
    roots = {r.strip("${}") for r in seam["plugin_root"]}
    out |= {("plugin_root", r) for r in roots - set(layout["root_vars"])}
    if seam["hooks_file"] not in [layout["hooks_file"], *layout["legacy_hooks_files"]]:
        out.add(("hooks_file", seam["hooks_file"]))
    fields = seam["fields"]
    commands = {*fields["command"], *(f"{f}.command" for f in fields.get("tool_input", []))}
    for event in payloads.pre_tool_events(agent):
        shape = payloads.shape(agent, event)
        assert shape is not None
        for fact, ours, theirs in (
            ("pre-tool event", shape["event_name"], seam["events"]),
            ("command", ".".join(shape["command_path"]), commands),
            ("cwd", shape["cwd_key"], fields["cwd"]),
            ("session", shape["session_key"], fields["session_id"]),
            ("tool", shape["tool_key"], [None, *fields["tool"]]),
            ("shell tool", shape["tool_value"], [None, *seam["shell_tools"]]),
        ):
            if ours not in theirs:
                out.add((fact, str(ours)))
    return {(agent, fact, value) for fact, value in out}


@pytest.mark.parametrize("agent", SEAM)
def test_we_differ_from_agentseam_only_where_we_say_why(agent: str) -> None:
    assert _differences(agent) == {k for k in KNOWN if k[0] == agent}


def test_every_agent_we_check_has_a_second_reader() -> None:
    assert set(SEAM) == set(discover.targets())
