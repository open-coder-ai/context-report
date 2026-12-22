"""Is the plugin or skill put together the way its target agent reads it? Reads files, runs none."""

from __future__ import annotations

import difflib
import json
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

from context_report.frontmatter import FrontmatterError, split
from context_report.produce.discover import (
    Bundle,
    HooksDoc,
    event_entries,
    layout,
    load_json,
    read_bundle,
)
from context_report.produce.findings import PROBLEM, Finding, problem, warning
from context_report.produce.parts import AGENT, COMMAND, SKILL, Part, field_text, parts_of
from context_report.produce.paths import file_inside, inside, links_leaving, why_not
from context_report.rows import (
    FAILED,
    NOT_AVAILABLE,
    PASSED,
    RE_DERIVABLE,
    WARNED,
    Row,
    input_hash,
    not_measured,
)

ATTRIBUTE = "conformance"
CHECKED_KINDS = frozenset({"plugin", "skill", "subagent"})

_BAD_NAME = re.compile(r"[\s@:/\\\x00-\x1f\x7f]")
_LONGEST_NAME = 64
_OPEN_FORMAT = "https://agent-plugins.org/schemas/"  #: how an Agent Plugins manifest names itself
_PLUGIN_FOLDERS = ("skills", "commands", "agents", "hooks")


def _rules() -> dict[str, Any]:
    blob = files("context_report.data").joinpath("bundle-rules-v0.1.json").read_text("utf-8")
    return json.loads(blob)


def _manifest_findings(root: Path, bundle: Bundle, target: str) -> list[Finding]:
    path = bundle.manifest_path
    if path is None:
        info = layout(target) or {}
        if not info.get("manifest_required"):
            return []
        first = info["manifests"][0]
        return [problem(first, f"is missing, and {target} loads no plugin without it", "add it")]
    if bundle.manifest is None and any(f.path == path for f in bundle.unreadable):
        return []  # already reported
    if not isinstance(bundle.manifest, dict):
        return [problem(path, "is not a JSON object", 'write it as {"name": "..."}')]
    out = []
    name = bundle.manifest.get("name")
    if not isinstance(name, str) or not name:
        out.append(problem(path, "has no `name`, which is required", 'add "name": "my-plugin"'))
    elif target == "claude_code" and _BAD_NAME.search(name):
        out.append(
            problem(
                path,
                f"`name` is {name!r}; spaces, `@`, `:` and slashes are not allowed",
                "use lower-case words joined by hyphens",
            )
        )
    folder = Path(path).parent
    if folder.name:
        out.extend(
            warning(
                (folder / d).as_posix(),
                f"is inside {folder.as_posix()}/, where only the manifest is read",
                f"move it to {d}/ at the top of the plugin",
            )
            for d in _PLUGIN_FOLDERS
            if (root / folder / d).is_dir()
        )
    return out


def _event_finding(source: str, event: str, rules: dict[str, Any], target: str) -> Finding | None:
    names = rules["events"]["names"]
    if event in names:
        return None
    by_lower = {n.lower(): n for n in names}
    likely = event[:_LONGEST_NAME].lower()  # comparing takes time squared in the length
    close = difflib.get_close_matches(likely, by_lower, n=1, cutoff=0.8)
    if rules["events"]["complete"] and close:
        return problem(
            source,
            f"`{event}` is not a {target} event, so its hooks never run",
            f"did you mean `{by_lower[close[0]]}`?",
        )
    return warning(
        source,
        f"`{event}` is not an event this tool knows for {target}; its hooks may never run",
        f"did you mean `{by_lower[close[0]]}`?" if close else "check the agent's list of events",
    )


def _handler_finding(
    source: str, where: str, handler: Any, rules: dict[str, Any], target: str
) -> Finding | None:
    required = rules["handlers"]
    if not isinstance(handler, dict):
        return problem(source, f"{where} is not an object", "write it as an object with a `type`")
    kind = handler.get("type", rules["default_handler"])
    if not isinstance(kind, str):
        fault = (
            "has no `type`, which is required" if kind is None else "has a `type` that is not text"
        )
        return problem(source, f"{where} {fault}", 'add "type": "command"')
    if kind in rules["skipped_handlers"]:
        return problem(
            source,
            f"{where} is a {kind} hook, which {target} skips in a plugin",
            "use a command hook",
        )
    if kind not in required:
        known = ", ".join(sorted(required))
        return problem(source, f"{where} has the unknown type {kind!r}", f"use one of: {known}")
    missing = _missing_fields(handler, required[kind])
    if missing:
        fields = ", ".join(missing)
        return problem(
            source, f"{where} is a {kind} hook without {fields} as text", f"add {fields} as text"
        )
    return None


def _missing_fields(handler: dict[str, Any], required: list[str | list[str]]) -> list[str]:
    """The required fields that are absent, empty or not text; a list needs any one of its names."""

    def has(field: str) -> bool:
        return isinstance(handler.get(field), str) and bool(handler[field])

    groups = [f if isinstance(f, list) else [f] for f in required]
    return [" or ".join(f"`{f}`" for f in g) for g in groups if not any(has(f) for f in g)]


def _entry_findings(
    source: str, where: str, entry: dict[str, Any], rules: dict[str, Any], target: str
) -> list[Finding]:
    nested = rules["entry"] == "nested" or (rules["entry"] is None and "hooks" in entry)
    handlers = entry.get("hooks") if nested else [entry]
    if not isinstance(handlers, list):
        return [
            problem(
                source,
                f"{where} has no `hooks` list, so nothing in it runs",
                'write it as {"hooks": [{"type": "command", "command": "..."}]}',
            )
        ]
    found = (_handler_finding(source, where, h, rules, target) for h in handlers)
    return [f for f in found if f]


def _entries_finding(source: str, event: str, entries: Any) -> Finding | None:
    if not isinstance(entries, list):
        return problem(source, f"`{event}` is not a list", "write it as a list")
    if any(not isinstance(e, dict) for e in entries):
        return problem(
            source,
            f"`{event}` holds an entry that is not an object, so it never runs",
            "write each entry as an object",
        )
    return None


def _doc_findings(doc: HooksDoc, rules: dict[str, Any], target: str) -> list[Finding]:
    if not isinstance(doc.body, dict):
        return [problem(doc.source, "is not a JSON object", 'write it as {"hooks": {...}}')]
    wrapped = "hooks" in doc.body
    if not wrapped and rules["modules"] and "modules" in doc.body:
        return []  # a file may hold only code modules; those are checked by _module_findings
    if not wrapped and not doc.inline:
        return [
            problem(
                doc.source,
                'has no top-level "hooks" key, so the file is not loaded',
                'wrap the events: {"hooks": {...}}',
            )
        ]
    events = doc.body["hooks"] if wrapped else doc.body
    if not isinstance(events, dict):
        return [problem(doc.source, '"hooks" is not an object', 'write it as {"EventName": [...]}')]
    out: list[Finding | None] = []
    for event, entries in events.items():
        if not wrapped and not isinstance(entries, list):
            continue  # a stamp such as Cursor's `version`, not an event
        out.append(_event_finding(doc.source, event, rules, target))
        out.append(_entries_finding(doc.source, event, entries))
    counts: dict[str, int] = {}
    for event, entry in event_entries(doc):
        if event not in rules["events"]["names"]:
            continue  # reported above; how its entries are written changes nothing
        counts[event] = counts.get(event, 0) + 1
        where = f"{event} entry {counts[event]}"
        out.extend(_entry_findings(doc.source, where, entry, rules, target))
    return [f for f in out if f]


def _module_findings(root: Path, doc: HooksDoc, rules: dict[str, Any]) -> list[Finding]:
    """A hooks file may also name code modules, relative to itself; each must be there."""
    listed = doc.body.get("modules") if rules["modules"] and isinstance(doc.body, dict) else None
    folder = Path(doc.source).parent
    return [
        problem(
            doc.source,
            f"names the module {m}, which does not exist",
            f"add {(folder / m).as_posix()} or correct the path",
        )
        for m in (listed if isinstance(listed, list) else [])
        if isinstance(m, str) and not file_inside(root, folder / m)
    ]


def _declared_part_findings(root: Path, bundle: Bundle, target: str) -> list[Finding]:
    """The manifest's own `skills`, `commands`, `agents` and `rules` paths must lead somewhere."""
    manifest = bundle.manifest
    if not isinstance(manifest, dict):
        return []
    schema = str(manifest.get("$schema"))
    if target != "claude_code" and schema.startswith(_OPEN_FORMAT):
        return []  # the Agent Plugins format has no such fields: they are ignored
    out = []
    for field in (f"{kind}s" for kind in (layout(target) or {}).get("parts", {})):
        declared = manifest.get(field)
        if declared is None or isinstance(declared, dict):
            continue
        for item in declared if isinstance(declared, list) else [declared]:
            path = inside(root, item) if isinstance(item, str) else None
            if isinstance(item, dict) or (path is not None and path.exists()):
                continue
            if not isinstance(item, str):
                fault = "which is not a path"
            else:
                fault = f"which {why_not(root, item)}"
            out.append(
                problem(
                    bundle.manifest_path or "",
                    f"`{field}` names {json.dumps(item)[:200]}, {fault}, so it is not loaded",
                    "correct the path",
                )
            )
    return out


def _mcp_findings(root: Path, target: str) -> list[Finding]:
    name = (layout(target) or {}).get("mcp_file")
    if not name or not file_inside(root, name):
        return []
    _, bad = load_json(root, name)
    return [bad] if bad else []


def _link_findings(root: Path) -> list[Finding]:
    return [
        warning(
            name,
            f"was not read: it {why_not(root, name)}",
            "replace the link with the file itself",
        )
        for name in links_leaving(root)
    ]


def _description_findings(
    part: Part, name: str, meta: dict[str, Any], target: str, listing_max: int | None
) -> list[Finding]:
    """What is missing from, or too long in, the text the model chooses this part by."""
    missing = [f for f in ("name", "description") if not field_text(meta, f)]
    if part.kind == AGENT and target == "claude_code" and missing:
        fields = " and ".join(f"`{f}`" for f in missing)
        return [problem(name, f"has no {fields}, so the agent is skipped", f"add {fields}")]
    if "description" in missing:
        return [
            warning(
                name,
                "has no `description`, which is how the model decides to use it",
                "add a `description` that says when to use it",
            )
        ]
    listed = len(field_text(meta, "description")) + len(field_text(meta, "when_to_use"))
    if part.kind == SKILL and listing_max and listed > listing_max:
        return [
            warning(
                name,
                f"its description is {listed} characters; {target} cuts it at {listing_max}",
                "shorten it, with the most important use first",
            )
        ]
    return []


def _part_findings(part: Part, name: str, target: str, listing_max: int | None) -> list[Finding]:
    """What a skill, command or agent file's frontmatter gets wrong."""
    try:
        text = part.path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return [problem(name, "is missing or is not UTF-8 text", "add it as a UTF-8 file")]
    if part.kind == COMMAND and not text.startswith("---"):
        return []  # a command may be plain text
    try:
        meta, _ = split(text)
    except FrontmatterError as exc:
        return [
            warning(
                name,
                "has no `---` block of valid YAML at the top, so its name and description may not "
                "be read",
                "start the file with one; quote text that contains `: `",
                str(exc).splitlines()[0],
            )
        ]
    return _description_findings(part, name, meta, target, listing_max)


def findings(subject: Path, subject_kind: str, target: str) -> list[Finding]:
    """Everything the target's recorded rules say is wrong with a plugin or a skill."""
    subject = Path(subject)
    rules = _rules()["targets"].get(target)
    if rules is None or subject_kind not in CHECKED_KINDS:
        return []
    out: list[Finding] = []
    manifest = None
    if subject_kind == "plugin":
        bundle = read_bundle(subject, target)
        manifest = bundle.manifest
        out.extend(bundle.unreadable)
        out.extend(_manifest_findings(subject, bundle, target))
        out.extend(_declared_part_findings(subject, bundle, target))
        out.extend(_mcp_findings(subject, target))
        for doc in bundle.docs:
            out.extend(_doc_findings(doc, rules, target))
            out.extend(_module_findings(subject, doc, rules))
    for part in parts_of(subject, subject_kind, target, manifest):
        if part.kind in (SKILL, COMMAND, AGENT):
            name = part.path.relative_to(subject).as_posix() if subject.is_dir() else subject.name
            out.extend(_part_findings(part, name, target, rules["skill_listing_max_chars"]))
    if subject_kind == "skill" and not file_inside(subject, "SKILL.md"):
        out.append(problem("SKILL.md", why_not(subject, "SKILL.md"), "add it"))
    if subject.is_dir():
        said = {f.path for f in out}
        out.extend(f for f in _link_findings(subject) if f.path not in said)
    return out


def conformance_row(
    subject: Path, subject_kind: str, target: str, *, binding: tuple[object, ...] = ()
) -> Row:
    """The conformance row; `values.schemaVersion` names the recorded rules it was checked by."""
    rules = _rules()
    ruleset = rules["ruleset"]
    if subject_kind not in CHECKED_KINDS or target not in rules["targets"]:
        what = f"subjectKind {subject_kind}" if target in rules["targets"] else f"target {target}"
        return not_measured(
            ATTRIBUTE,
            NOT_AVAILABLE,
            f"no structure rules are recorded for {what}",
            inputs=(ruleset, subject_kind),
            binding=binding,
        )
    found = findings(subject, subject_kind, target)
    broken = any(f.severity == PROBLEM for f in found)
    unbroken = WARNED if found else PASSED
    return Row(
        attribute=ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=FAILED if broken else unbroken,
        input_hash=input_hash(*binding, ATTRIBUTE, ruleset, subject_kind),
        conditions={"eventsListComplete": rules["targets"][target]["events"]["complete"]},
        values={"schemaVersion": ruleset, "findings": [f.to_dict() for f in found]},
        reasoning="; ".join(f"{f.path}: {f.message}" for f in found) or None,
    )
