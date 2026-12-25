"""Is the plugin or skill put together the way its target agent reads it? Reads files, runs none."""

from __future__ import annotations

import difflib
import json
import posixpath
import re
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from context_report.frontmatter import (
    FrontmatterError,
    TooMuchError,
    UnreadableError,
    claude_split,
    split,
)
from context_report.produce import matcher, static
from context_report.produce.discover import (
    Bundle,
    Hook,
    HooksDoc,
    event_entries,
    handlers_in,
    hooks_in,
    load_json,
    manifests_in,
    no_dot_slash,
    read_bundle,
    unread_hooks,
)
from context_report.produce.findings import PROBLEM, Finding, problem, warning
from context_report.produce.layout import facts, is_open_format, layout, ruleset
from context_report.produce.parts import (
    AGENT,
    COMMAND,
    SKILL,
    Part,
    field_text,
    hooks_inside,
    parts_of,
    read_fields,
)
from context_report.produce.paths import (
    TOO_LARGE,
    file_inside,
    files_in_lower_case,
    holds_something,
    inside,
    links_leaving,
    too_large,
    why_not,
)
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
_PLUGIN_FOLDERS = ("skills", "commands", "agents", "hooks")


#: A quarter: vendors change their formats more often than that.
OLD_RULES_DAYS = 90


def rules_age(today: date | None = None) -> int:
    """How many days ago the recorded rules were read from the vendors' documentation."""
    read_on = date.fromisoformat(ruleset().rsplit("@", 1)[1].split(".")[0])
    return ((today or datetime.now(timezone.utc).date()) - read_on).days


def _names_it(declared: Any, folder: Path) -> bool:
    """Whether the manifest sends the agent into this folder, which it then reads."""
    paths = declared if isinstance(declared, list) else [declared]
    where = folder.as_posix()
    return any(
        isinstance(p, str) and f"{posixpath.normpath(p)}/".startswith(f"{where}/") for p in paths
    )


def _for_gemini(root: Path, doc: HooksDoc) -> bool:
    """Whether this is Gemini CLI's own hooks file: beside its manifest, and every command in it
    starts from the variable only Gemini sets. Its event names are right for that agent."""
    commands = [
        handler.get("command") for _, entry in event_entries(doc) for handler in handlers_in(entry)
    ]
    return (
        file_inside(root, "gemini-extension.json")
        and bool(commands)
        and all(isinstance(c, str) and "${extensionPath}" in c for c in commands)
    )


def _manifest_findings(root: Path, bundle: Bundle, target: str, *, listed: bool) -> list[Finding]:
    path = bundle.manifest_path
    if path is None:
        info = layout(target) or {}
        if listed or not info.get("manifest_required"):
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
            if not _names_it(bundle.manifest.get(d), folder / d)
            and (own := inside(root, folder / d)) is not None
            and own.is_dir()
            and holds_something(own)
        )
    return out


def _also_read_by(source: str, event: str, target: str) -> str:
    """How to keep a hooks file that another agent reads too, and rightly has this event for.

    Renaming the event would repair one agent and break the other.
    """
    info = layout(target) or {}
    others = [
        t
        for t, rules in facts("rules").items()
        if t != target
        and event in rules["events"]["names"]
        and (layout(t) or {}).get("hooks_file") == source
    ]
    if not others or info.get("manifest_hooks") != "replace":
        return ""
    return (
        f" If this file is also for {' or '.join(others)}, leave it as it is, and name one written "
        f"for {target} under `hooks` in {info['manifests'][0]}"
    )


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
            f"did you mean `{by_lower[close[0]]}`?" + _also_read_by(source, event, target),
        )
    return warning(
        source,
        f"`{event}` is not an event this tool knows for {target}; its hooks may never run",
        f"did you mean `{by_lower[close[0]]}`?" if close else "check the agent's list of events",
    )


def _handler_finding(  # noqa: PLR0911 -- one return per thing that can be wrong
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
    args = handler.get("args", [])
    if target == "claude_code" and kind == "command" and not _is_text_list(args):
        return problem(
            source,
            f"{where} has `args` that is not a list of texts, so the hook is refused",
            'write it as "args": ["--flag", "value"]',
        )
    return None


def _is_text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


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
    found = [_handler_finding(source, where, h, rules, target) for h in handlers]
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


def _doc_findings(
    doc: HooksDoc, rules: dict[str, Any], target: str, *, names: bool = True
) -> list[Finding]:
    """What is wrong with one hooks document. `names` says whether to judge its event names."""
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
        if names:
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


def _declared_items(declared: Any) -> list[Any]:
    """The paths of a manifest field: one, a list, or Claude Code's map of command names."""
    if isinstance(declared, dict):
        sources = [v.get("source") for v in declared.values() if isinstance(v, dict)]
        return [s for s in sources if s is not None]
    return declared if isinstance(declared, list) else [declared]


def _declared_part_findings(root: Path, bundle: Bundle, target: str) -> list[Finding]:
    """The manifest's own `skills`, `commands`, `agents` and `rules` paths must lead somewhere."""
    manifest = bundle.manifest
    if not isinstance(manifest, dict) or is_open_format(manifest):
        return []  # the Agent Plugins format has no such fields: they are ignored
    info = layout(target) or {}
    source = bundle.manifest_path or ""
    out = []
    for field, where in ((f"{kind}s", w) for kind, w in info.get("parts", {}).items()):
        for item in _declared_items(manifest.get(field, [])):
            path = inside(root, item) if isinstance(item, str) else None
            fault = None
            if isinstance(item, dict):
                continue
            if not isinstance(item, str):
                fault = "which is not a path"
            elif (
                path is not None and info["dot_slash"] and item != "." and not item.startswith("./")
            ):
                out.append(no_dot_slash(source, field, item))
            elif path is None or not holds_something(path):
                fault = f"which {why_not(root, item)}"
            elif where.get("declared_files_only") and path.is_dir():
                fault = "which is a folder; only files are accepted here"
            if fault:
                text = f"`{field}` names {json.dumps(item)[:200]}, {fault}, so it is not loaded"
                is_folder = path is not None and path.is_dir() and holds_something(path)
                fix = "list the files themselves" if is_folder else "correct the path"
                out.append(problem(source, text, fix))
    return out


def _server_findings(source: str, servers: Any) -> list[Finding]:
    """Every server in an MCP list needs a program to start or an address to call."""
    return [
        problem(
            source,
            f"the MCP server `{name[:_LONGEST_NAME]}` has no `command` and no `url`, so it is "
            "dropped",
            "add the one it needs",
        )
        for name, server in (servers.items() if isinstance(servers, dict) else ())
        if isinstance(server, dict)
        and not any(isinstance(server.get(f), str) for f in ("command", "url", "httpUrl"))
    ]


def _mcp_findings(root: Path, bundle: Bundle, target: str) -> list[Finding]:
    """The plugin's MCP server lists: the default file, and what the manifest declares."""
    info = layout(target) or {}
    names = [n for n in info.get("mcp_files", []) if file_inside(root, n)][:1]
    manifest = bundle.manifest if isinstance(bundle.manifest, dict) else {}
    out: list[Finding] = []
    declared = manifest.get("mcpServers", [])
    if not isinstance(declared, (str, dict, list)):
        text = f"`mcpServers` holds {json.dumps(declared)[:200]}, which is not a path or an object"
        fix = "name a server file, or write the servers there"
        out.append(problem(bundle.manifest_path or "", text, fix))
    for item in _as_list(declared, whole=dict):
        if isinstance(item, dict):
            out.extend(_server_findings(bundle.manifest_path or "", item))
        elif isinstance(item, str) and item.endswith(".json") and "://" not in item:
            if file_inside(root, item):
                names.append(Path(item).as_posix())
            else:
                text = f"`mcpServers` names {json.dumps(item)[:200]}, which {why_not(root, item)}"
                fix = "correct the path"
                out.append(problem(bundle.manifest_path or "", f"{text}, so it is skipped", fix))
    for name in dict.fromkeys(names):
        body, bad = load_json(root, name)
        if bad:
            out.append(bad)
        elif isinstance(body, dict):  # some files hold the servers with nothing around them
            out.extend(_server_findings(name, body.get("mcpServers", body)))
    return out


def _as_list(value: Any, *, whole: type) -> list[Any]:
    return [value] if isinstance(value, (str, whole)) else value if isinstance(value, list) else []


def _hook_findings(root: Path, hooks: list[Hook], target: str) -> list[Finding]:
    """What can be told of each hook's command by reading it."""
    out = [r.finding for h in hooks if (r := static.resolve(h, root, target)).finding]
    for source in dict.fromkeys(h.source for h in hooks):
        loose = [h for h in hooks if h.source == source and static.splits_on_a_space(h, target)]
        if loose:
            named = f"{loose[0].event} hook {loose[0].index + 1}"
            more = f" and {len(loose) - 1} more" if len(loose) > 1 else ""
            out.append(
                warning(
                    source,
                    f"{named}{more} names the plugin's folder without quotes, so it breaks when "
                    "that folder's path has a space",
                    "put the whole path in double quotes",
                )
            )
    return out


def _matcher_findings(
    docs: tuple[HooksDoc, ...], rules: dict[str, Any], target: str
) -> list[Finding]:
    judge = matcher.Judge(rules["matchers"], target)
    out = []
    for doc in docs:
        counts: dict[str, int] = {}
        for event, entry in event_entries(doc):
            counts[event] = counts.get(event, 0) + 1
            if event in rules["events"]["names"] and "matcher" in entry:
                wrong = judge(entry["matcher"], event)
                where = f"{event} entry {counts[event]}"
                if wrong:
                    text = f"{where}: {wrong.message}"
                    out.append(replace(wrong, path=doc.source, message=text))
    if judge.left_out:
        text = f"{judge.left_out} of the plugin's many long matchers were not checked"
        out.append(warning(docs[-1].source, text, "write a list of names, such as Edit|Write"))
    return out


def _windows_findings(root: Path, docs: tuple[HooksDoc, ...], target: str) -> list[Finding]:
    """Scripts that a hook's own command for Windows names and that are not in the plugin."""
    fields = (layout(target) or {}).get("windows_command_fields", [])
    named = {
        (doc.source, name): event
        for doc in docs
        for event, entry in event_entries(doc)
        for handler in handlers_in(entry)
        for field in fields
        if isinstance(handler.get(field), str)
        for name in static.windows_scripts(handler[field], target)
    }
    there = files_in_lower_case(root) if named else set()
    return [
        warning(
            source,
            f"a {event} hook may not start on Windows: its script {name} is not in the plugin",
            "put the script in the plugin or correct its path",
        )
        for (source, name), event in named.items()
        if posixpath.normpath(name).lower() not in there and not file_inside(root, name)
    ]


def _ignored_findings(docs: tuple[HooksDoc, ...], target: str) -> list[Finding]:
    return [
        problem(
            doc.source,
            f"declares hooks, which {target} ignores in a plugin's agent file, so they never run",
            "declare them in the plugin's hooks file",
        )
        for doc in docs
        if doc.body["hooks"]
    ]


def _unread_findings(root: Path, bundle: Bundle, target: str) -> list[Finding]:
    """Files that look like part of the plugin and that this client never reads."""
    out = []
    how = (layout(target) or {}).get("open_format") or {}
    default = (layout(target) or {}).get("hooks_file", "")
    if bundle.open_format and not how.get("hooks") and file_inside(root, default):
        out.append(
            warning(
                default,
                f"is not loaded: {target} reads only skills and MCP servers from a plugin with a "
                "root plugin.json",
                f"add {layout(target)['manifests'][0]} if the hooks are meant for {target} too",
            )
        )
    skills = inside(root, "skills")  # a link out of the plugin is not listed
    folders = sorted((root / "skills").iterdir()) if skills and skills.is_dir() else []
    for folder in (
        f for f in folders if (own := inside(root, f.relative_to(root))) and own.is_dir()
    ):
        names = {p.name for p in folder.iterdir()}
        wrong = next((n for n in sorted(names) if n.lower() == "skill.md"), None)
        if wrong and "SKILL.md" not in names:
            out.append(
                warning(
                    f"skills/{folder.name}/{wrong}",
                    "is not found where file names are case-sensitive, as on Linux: the skill's "
                    "file is called SKILL.md",
                    "rename it to SKILL.md",
                )
            )
    return out


def never_runs(event: str, target: str) -> bool | None:
    """Whether hooks on this event never run; None when the recorded list may be incomplete."""
    rules = facts("rules").get(target)
    if rules is None or event in rules["events"]["names"]:
        return False
    found = _event_finding("", event, rules, target)
    return True if found and found.severity == PROBLEM else None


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
    part: Part, name: str, meta: dict[str, Any], target: str, *, alone: bool
) -> list[Finding]:
    """What is missing from, or too long in, the text the model chooses this part by.

    `alone` is an agent's file checked by itself: a project's or a user's agent needs a name and a
    description, while a plugin's is taken under its file's name.
    """
    if target == "claude_code" and isinstance(meta.get("description"), (list, dict)):
        text = "`description` is not text, so Claude Code drops it"
        return [problem(name, text, "write it as one line of text")]
    if part.kind == AGENT and target == "claude_code" and isinstance(meta.get("tools"), dict):
        fix = "list the tools: `tools: Read, Grep`"
        return [warning(name, "`tools` is a map, which is not a list of tools", fix)]
    missing = [f for f in ("name", "description") if not field_text(meta, f)]
    if alone and part.kind == AGENT and target == "claude_code" and missing:
        fields = " and ".join(f"`{f}`" for f in missing)
        return [problem(name, f"has no {fields}, so the agent is skipped", f"add {fields}")]
    if "description" in missing:
        # Claude Code lists a skill or command without one by the first line of its text.
        said = (
            ": Claude Code shows the first line of its text instead, which may not say when to "
            "use it"
            if target == "claude_code"
            else ", which is how the model decides to use it"
        )
        fix = "add a `description` that says when to use it"
        return [warning(name, f"has no `description`{said}", fix)]
    listed = len(field_text(meta, "description")) + len(field_text(meta, "when_to_use"))
    listing_max = facts("rules")[target]["skill_listing_max_chars"]
    if part.kind == SKILL and listing_max and listed > listing_max:
        return [
            warning(
                name,
                f"its description is {listed} characters; {target} cuts it at {listing_max}",
                "shorten it, with the most important use first",
            )
        ]
    return []


def _unread(
    part: Part, name: str, exc: FrontmatterError, target: str, *, alone: bool
) -> list[Finding]:
    """What to say of a `---` block that was not read, or not whole."""
    meta, _ = read_fields(part.path.read_text("utf-8", errors="replace"), target)
    over = []
    if isinstance(exc, TooMuchError):
        fix = "write each value once, without `*` aliases"
        over = [warning(name, "a field of its `---` block holds too much to read", fix)]
    if field_text(meta, "description"):  # this client reads it all the same
        return over + _description_findings(part, name, meta, target, alone=alone)
    return over or [
        warning(
            name,
            "has no `---` block of valid YAML at the top, so its name and description may not "
            "be read",
            "start the file with one; quote text that contains `: `",
            str(exc).splitlines()[0],
        )
    ]


def _part_findings(part: Part, name: str, target: str, *, alone: bool) -> list[Finding]:
    """What a skill, command or agent file's frontmatter gets wrong."""
    claude = target == "claude_code"
    try:
        if too_large(part.path):
            return [problem(name, TOO_LARGE, "shorten it")]
        # Claude Code reads a file that is not UTF-8 all the same.
        text = part.path.read_text("utf-8", errors="replace" if claude else "strict")
    except (OSError, UnicodeDecodeError):
        return [problem(name, "is missing or is not UTF-8 text", "add it as a UTF-8 file")]
    if part.kind == COMMAND and not text.startswith("---"):
        return []  # a command may be plain text
    try:
        meta, _ = (claude_split if claude else split)(text)
    except UnreadableError as exc:
        return [
            problem(
                name,
                "the `---` block at the top can't be parsed, so Claude Code drops every field in "
                "it, the name and description too",
                "make it valid YAML: quote a value that holds `: `, quotes or brackets",
                str(exc).splitlines()[0],
            )
        ]
    except FrontmatterError as exc:
        return _unread(part, name, exc, target, alone=alone)
    return _description_findings(part, name, meta, target, alone=alone)


def entry_findings(root: Path, doc: HooksDoc, target: str) -> list[Finding]:
    """What is wrong with hooks written outside the plugin, in its marketplace entry."""
    rules = facts("rules").get(target)
    if rules is None:
        return []
    hooks = hooks_in(Bundle(None, None, (doc,), ()))
    return [
        *_doc_findings(doc, rules, target),
        *_matcher_findings((doc,), rules, target),
        *_hook_findings(root, hooks, target),
    ]


def findings(
    subject: Path, subject_kind: str, target: str, *, listed: bool = False
) -> list[Finding]:
    """Everything the target's recorded rules say is wrong with a plugin or a skill.

    `listed` is a plugin named by a marketplace, whose entry may stand in for a manifest.
    """
    subject = Path(subject)
    rules = facts("rules").get(target)
    if rules is None or subject_kind not in CHECKED_KINDS:
        return []
    out: list[Finding] = []
    manifest = None
    if subject_kind == "plugin":
        bundle = read_bundle(subject, target)
        manifest = bundle.manifest
        out.extend(bundle.unreadable)
        out.extend(_manifest_findings(subject, bundle, target, listed=listed))
        out.extend(_declared_part_findings(subject, bundle, target))
        out.extend(_mcp_findings(subject, bundle, target))
        for doc in bundle.docs:
            own = not _for_gemini(subject, doc)
            out.extend(_doc_findings(doc, rules, target, names=own))
            out.extend(_module_findings(subject, doc, rules))
        out.extend(unread_hooks(name) for name in bundle.unread_parts)
        out.extend(_matcher_findings(bundle.docs, rules, target))
        out.extend(_ignored_findings(bundle.ignored, target))
        out.extend(_windows_findings(subject, bundle.docs, target))
        out.extend(_hook_findings(subject, hooks_in(bundle), target))
        out.extend(_unread_findings(subject, bundle, target))
    else:
        inside_parts = hooks_inside(subject, subject_kind, target)
        out.extend(unread_hooks(name) for name in inside_parts.unread)
        found = [h for part in inside_parts.found.values() for h in part]
        docs = tuple(HooksDoc(name, {"hooks": hooks}) for name, hooks in found)
        for doc in docs:
            out.extend(_doc_findings(doc, rules, target))
        out.extend(_matcher_findings(docs, rules, target))
    for part in parts_of(subject, subject_kind, target, manifest):
        if part.kind in (SKILL, COMMAND, AGENT):
            name = part.path.relative_to(subject).as_posix() if subject.is_dir() else subject.name
            # An agent's file in a plugin's own folder is that plugin's.
            alone = subject_kind == "subagent" and not manifests_in(subject.resolve().parents[1])
            out.extend(_part_findings(part, name, target, alone=alone))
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
    rules = facts("rules")
    named = ruleset()
    if subject_kind not in CHECKED_KINDS or target not in rules:
        what = f"subjectKind {subject_kind}" if target in rules else f"target {target}"
        return not_measured(
            ATTRIBUTE,
            NOT_AVAILABLE,
            f"no structure rules are recorded for {what}",
            inputs=(named, subject_kind),
            binding=binding,
        )
    found = findings(subject, subject_kind, target)
    broken = any(f.severity == PROBLEM for f in found)
    unbroken = WARNED if found else PASSED
    return Row(
        attribute=ATTRIBUTE,
        basis=RE_DERIVABLE,
        result=FAILED if broken else unbroken,
        input_hash=input_hash(*binding, ATTRIBUTE, named, subject_kind),
        conditions={"eventsListComplete": rules[target]["events"]["complete"]},
        values={"schemaVersion": named, "findings": [f.to_dict() for f in found]},
        reasoning="; ".join(f"{f.path}: {f.message}" for f in found) or None,
    )
