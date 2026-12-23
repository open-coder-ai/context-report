"""Discover a plugin bundle's own hooks, instead of asking the user to name a hook command."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from context_report.produce.findings import Finding, problem, warning
from context_report.produce.layout import facts, is_open_format, layout, table, targets
from context_report.produce.parts import AGENT, SKILL, hooks_inside
from context_report.produce.paths import TOO_LARGE, file_inside, inside, too_large, why_not

__all__ = ["is_open_format", "layout", "targets"]  # from `layout`, for callers of this module

OPEN_MANIFEST = "plugin.json"
#: More than any plugin has, all its files together. Judging each takes time, whoever wrote them.
MAX_HOOKS = 5_000


@dataclass(frozen=True)
class Hook:
    """One hook command declared in a plugin's hooks file, under one event."""

    event: str
    index: int
    command: str
    #: The hooks file (or manifest) that declares it, relative to the plugin.
    source: str = field(default="", compare=False)
    #: The program and its arguments when the client starts them directly, with no shell between;
    #: None when `command` is a shell command. `command` then only shows what runs.
    argv: tuple[str, ...] | None = field(default=None, compare=False)
    #: Its entry as written, for the settings only one client has.
    handler: dict[str, Any] = field(default_factory=dict, compare=False)
    #: Variables it asks its client to set for it.
    env: dict[str, str] = field(default_factory=dict, compare=False)
    #: Its entry's `matcher`, as written.
    matcher: Any = field(default=None, compare=False)
    #: Declared inside a skill, so it lives only while that skill is in use.
    inside_part: bool = field(default=False, compare=False)

    @property
    def hook_id(self) -> str:
        return f"{self.event}:{self.index}"


def _shell_word(arg: str) -> str:
    """Quote an arg so spaces survive but `${CLAUDE_PLUGIN_ROOT}` still expands: double quotes.

    `shlex.quote` uses single quotes, which would hand the shell the literal text
    `${CLAUDE_PLUGIN_ROOT}/hooks/x.sh`; the client substitutes that variable before running, and
    the shell only does so inside double quotes or bare words.
    """
    if re.fullmatch(r"[A-Za-z0-9_./:=@%+,${}-]+", arg):
        return arg
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`")
    return f'"{escaped}"'


def _argv_of(hook: dict[str, Any], fields: tuple[str, ...]) -> tuple[str, ...] | None:
    """The words of a hook the client starts directly: one with `args`, or Copilot's `exec`."""
    args = hook.get("args")
    program = next((f for f in fields if isinstance(hook.get(f), str)), None)
    if program is None or not (isinstance(args, list) or program == "exec"):
        return None
    return (hook[program], *(str(a) for a in args or ()))


def _command_of(hook: dict[str, Any], fields: tuple[str, ...]) -> str | None:
    """The command plus any `args`, joined as the shell would receive them; None if no command."""
    command = next((hook[f] for f in fields if isinstance(hook.get(f), str)), None)
    if command is None:
        return None
    args = hook.get("args")
    if isinstance(args, list) and args:
        return " ".join([command, *(_shell_word(str(a)) for a in args)])
    return command


def handlers_in(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """A hooks.json entry: nested `{"hooks": [{"command": ...}]}` or flat `{"command": ...}`."""
    hooks = entry.get("hooks", [entry])
    return [h for h in hooks if isinstance(h, dict)] if isinstance(hooks, list) else []


@dataclass(frozen=True)
class HooksDoc:
    """One parsed hooks document and the file it came from."""

    source: str
    body: Any
    inline: bool = False


def unread_hooks(name: str) -> Finding:
    return warning(
        name,
        "may declare hooks, but the `---` block at its top can't be read, so they were not checked",
        "make the block valid YAML without `<<`, no longer than 20,000 characters",
    )


def _size(doc: HooksDoc) -> int:
    """How many things in this document would each be judged."""
    hooks = doc.body.get("hooks", doc.body) if isinstance(doc.body, dict) else {}
    if not isinstance(hooks, dict):
        return 0
    entries = [e for listed in hooks.values() if isinstance(listed, list) for e in listed]
    inner = (e.get("hooks") if isinstance(e, dict) else None for e in entries)
    empty = sum(not isinstance(listed, list) or not listed for listed in hooks.values())
    return empty + sum(len(h) if isinstance(h, list) and h else 1 for h in inner)


def _within_the_limit(docs: list[HooksDoc]) -> tuple[list[HooksDoc], list[Finding]]:
    """The documents up to the most hooks a plugin may have, and what was left out."""
    kept: list[HooksDoc] = []
    refused: list[Finding] = []
    room = MAX_HOOKS
    for doc in docs:
        size = _size(doc)
        if size > room:
            text = f"was not read: with it, the plugin has more than {MAX_HOOKS:,} hooks"
            refused.append(problem(doc.source, text, "declare fewer hooks"))
            continue
        room -= size
        kept.append(doc)
    return kept, refused


@dataclass(frozen=True)
class Bundle:
    """What the client would read from a plugin: its manifest, its hooks documents, and every file
    among them that could not be read. A file in `unreadable` is never reported as absent."""

    manifest_path: str | None
    manifest: Any
    docs: tuple[HooksDoc, ...]
    unreadable: tuple[Finding, ...]
    command_fields: tuple[str, ...] = ("command",)
    #: Whether a hook of this client may set variables for itself.
    hook_env: bool = False
    #: Read as an Agent Plugins package, which holds fewer kinds of part than the client's own.
    open_format: bool = False
    #: Hooks this client is documented to ignore for where they are written.
    ignored: tuple[HooksDoc, ...] = ()
    #: Skill files that may declare hooks, but whose front matter could not be read in full.
    unread_parts: tuple[str, ...] = ()


#: Deeper nesting than any real file has. A fixed limit, because the interpreter's own differs
#: between versions, and with it what a row would say.
MAX_DEPTH = 100
_JSON_MARK = re.compile(r'\\.|["\[\]{}]', re.DOTALL)


def _depth(text: str) -> int:
    """How deep the brackets go, those inside strings apart. One pass, whatever the text."""
    depth = deepest = 0
    in_string = False
    for mark in _JSON_MARK.finditer(text):
        c = mark.group()
        if c == '"':
            in_string = not in_string
        elif not in_string and c in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif not in_string and c in "]}":
            depth -= 1
    return deepest


def _no_such_number(word: str) -> Any:
    """Python reads NaN and Infinity; JSON has neither, and the clients refuse the whole file."""
    raise json.JSONDecodeError(f"{word} is not a JSON value", "", 0)


def load_json(root: Path, name: str) -> tuple[Any, Finding | None]:
    path = file_inside(root, name)
    if path is None or too_large(path):
        why = f"can't be read: it {why_not(root, name)}" if path is None else TOO_LARGE
        return None, problem(
            name, why, "put the file itself here" if path is None else "shorten it"
        )
    too_deep = problem(
        name,
        "holds a number too long or lists too deep to read, so nothing in it is loaded",
        "simplify it",
    )
    try:
        text = path.read_text("utf-8")
        if _depth(text) > MAX_DEPTH:
            return None, too_deep
        return json.loads(text, parse_constant=_no_such_number), None
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else "not UTF-8 text"
        return None, problem(name, f"can't be read: {reason}", "make it a readable UTF-8 file")
    except json.JSONDecodeError as exc:
        return None, problem(
            name,
            "is not valid JSON, so nothing in it is loaded",
            "correct the JSON",
            f"line {exc.lineno} column {exc.colno}: {exc.msg}" if exc.doc else exc.msg,
        )
    except ValueError:  # a number of thousands of digits
        return None, too_deep


def no_dot_slash(manifest_path: str, field: str, item: str) -> Finding:
    """A path its client refuses for how it is written, wherever it leads."""
    fix = "write the path from the plugin's own folder, starting with ./"
    if not item.startswith("/"):
        fix = f'write it as "./{item[:200]}"'
    return problem(
        manifest_path,
        f"`{field}` names {json.dumps(item)[:200]}, which does not start with ./, so it is refused",
        fix,
    )


def _declared_docs(
    root: Path, declared: Any, manifest_path: str, *, dot_slash: bool
) -> tuple[list[str], list[HooksDoc], list[Finding]]:
    """The manifest's `hooks` field: file names inside the plugin, inline documents, problems."""
    names: list[str] = []
    problems: list[Finding] = []
    inline: list[HooksDoc] = []
    for item in declared if isinstance(declared, list) else [declared]:
        if isinstance(item, dict):
            inline.append(HooksDoc(manifest_path, item, inline=True))
            continue
        if not isinstance(item, str):
            problems.append(
                problem(
                    manifest_path,
                    f"`hooks` holds {json.dumps(item)}, which is not a path or an object",
                    "name a hooks file, or write the hooks there",
                )
            )
            continue
        resolved = inside(root, item)
        # A hooks file outside the plugin is not covered by its digest, and is not installed.
        if resolved is None:
            problems.append(
                problem(
                    manifest_path,
                    f"names a hooks file that {why_not(root, item)} ({item}), so it is not loaded",
                    "put the file in the plugin and point `hooks` at it",
                )
            )
        elif dot_slash and not item.startswith("./"):
            problems.append(no_dot_slash(manifest_path, "hooks", item))
        elif not resolved.is_file():
            problems.append(
                problem(
                    manifest_path,
                    f"names a hooks file that does not exist ({item})",
                    "add the file or correct the path",
                )
            )
        else:
            names.append(Path(item).as_posix())
    return names, inline, problems


def _present(root: Path, name: str) -> bool:
    """Whether the plugin has this file, even as a link that leads nowhere it may be read from."""
    return os.path.islink(root / name) or file_inside(root, name) is not None


def client_settings(manifest: Any, key: str | None) -> dict[str, Any] | None:
    """What an Agent Plugins manifest says to one client, under `extensions`."""
    extensions = manifest.get("extensions") if isinstance(manifest, dict) and key else None
    settings = extensions.get(key) if isinstance(extensions, dict) else None
    return settings if isinstance(settings, dict) else None


@dataclass(frozen=True)
class _Manifest:
    """The manifest the client reads, and where its `hooks` come from, which may be another."""

    path: str | None = None
    body: Any = None
    hooks: Any = None
    hooks_path: str = ""
    problems: tuple[Finding, ...] = ()
    open_format: bool = False


def _own_manifest(root: Path, names: list[str]) -> _Manifest:
    """The first of the client's own manifests that is there."""
    path = next((m for m in names if _present(root, m)), None)
    if path is None:
        return _Manifest()
    body, bad = load_json(root, path)
    hooks = body.get("hooks") if isinstance(body, dict) else None
    return _Manifest(path, body, hooks, path, (bad,) if bad else ())


def _open_manifest(root: Path, info: dict[str, Any], own: _Manifest) -> _Manifest | None:
    """The root manifest in the Agent Plugins format, if this client reads the plugin by it."""
    how = info["open_format"]
    if not how or not _present(root, OPEN_MANIFEST) or (own.path and not how["first"]):
        return None
    body, _ = load_json(root, OPEN_MANIFEST)
    settings = client_settings(body, how["extension"])
    if not is_open_format(body) and settings is None:
        return None
    if not how["hooks"]:
        return _Manifest(OPEN_MANIFEST, body, [], OPEN_MANIFEST, (), open_format=True)
    if how["extension"] is None:
        return _Manifest(OPEN_MANIFEST, body, None, OPEN_MANIFEST, (), open_format=True)
    if settings is not None:  # it stands in for the client's own manifest; the two are not merged
        hooks, path, problems = settings.get("hooks"), OPEN_MANIFEST, ()
    else:
        hooks, path, problems = own.hooks, own.hooks_path, own.problems
    return _Manifest(OPEN_MANIFEST, body, hooks, path, problems, open_format=True)


def read_bundle(subject_path: Path, target: str) -> Bundle:
    """Every hooks document `target`'s client would read for this plugin, plus what it could not.

    An unknown target has no recorded layout, so it yields an empty bundle.
    """
    root = Path(subject_path)
    info = layout(target)
    if info is None:
        return Bundle(None, None, (), ())
    own = _own_manifest(root, info["manifests"])
    manifest = _open_manifest(root, info, own) or own
    unreadable: list[Finding] = list(manifest.problems)
    inline: list[HooksDoc] = []
    defaults = [info["hooks_file"], *info["legacy_hooks_files"]]
    # A link to a file outside is kept here, so that reading it reports it.
    names: list[str] = [n for n in defaults if _present(root, n)][:1]
    if manifest.hooks is not None:
        declared, inline, problems = _declared_docs(
            root, manifest.hooks, manifest.hooks_path, dot_slash=info["dot_slash"]
        )
        unreadable.extend(problems)
        names = declared if info["manifest_hooks"] == "replace" else names + declared
    docs: list[HooksDoc] = []
    seen: set[Path | None] = set()
    for name in names:
        resolved = file_inside(root, name)
        if resolved is not None and resolved in seen:
            continue
        seen.add(resolved)
        body, bad = load_json(root, name)
        if bad:
            unreadable.append(bad)
        else:
            docs.append(HooksDoc(name, body))
    inside_parts = hooks_inside(root, "plugin", target, manifest.body)
    in_parts = {
        kind: [HooksDoc(name, {"hooks": hooks}) for name, hooks in found]
        for kind, found in inside_parts.found.items()
    }
    docs, refused = _within_the_limit([*docs, *inline, *in_parts.get(SKILL, [])])
    unreadable.extend(refused)
    return Bundle(
        manifest.path,
        manifest.body,
        tuple(docs),
        tuple(unreadable),
        tuple(info["command_fields"]),
        info["hook_env"],
        manifest.open_format,
        tuple(in_parts.get(AGENT, [])),
        tuple(inside_parts.unread),
    )


def manifests_in(root: Path) -> list[str]:
    """Every plugin manifest this folder carries, whichever client it is for."""
    names = dict.fromkeys(m for info in table().values() for m in info["manifests"])
    return [m for m in names if os.path.isfile(Path(root) / m)]


def user_setting(target: str) -> str:
    """How a user's setting begins where this client fills one in, else a text no command holds."""
    name = (layout(target) or {}).get("user_settings")
    return "${" + f"{name}." if name else "\0"


def is_plugin(root: Path, target: str) -> bool:
    """Whether this folder is a plugin, so that calling it anything else would hide its hooks.

    A manifest in a client's own folder says so. A `plugin.json` or `hooks.json` at the top may be
    anyone's, so there it takes hooks that `target` would load.
    """
    if any("/" in m for m in manifests_in(root)):
        return True
    bundle = read_bundle(root, target)
    # A skill's own folder is no plugin for having hooks in its SKILL.md.
    found = [*(f.path for f in bundle.unreadable), *(h.source for h in hooks_in(bundle))]
    return any(source != "SKILL.md" for source in (*found, *bundle.unread_parts))


def lone_hooks(subject: Path, subject_kind: str, target: str) -> list[Hook]:
    """The command hooks a skill or agent file declares, for one checked without its plugin."""
    if subject_kind not in ("skill", "subagent"):
        return []
    found = hooks_inside(Path(subject), subject_kind, target).found
    docs = [HooksDoc(name, {"hooks": hooks}) for part in found.values() for name, hooks in part]
    kept, _ = _within_the_limit(docs)
    return hooks_in(Bundle(None, None, tuple(kept), ()))


def _usable(name: str, value: str) -> bool:
    """A variable the system can hold."""
    return bool(name) and "=" not in name and "\0" not in name + value


def event_entries(doc: HooksDoc) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every (event, entry) pair in a hooks document, in file order."""
    hooks = doc.body.get("hooks", doc.body) if isinstance(doc.body, dict) else {}
    for event, entries in hooks.items() if isinstance(hooks, dict) else ():
        for entry in entries if isinstance(entries, list) else ():
            if isinstance(entry, dict):
                yield event, entry


def hooks_in(bundle: Bundle) -> list[Hook]:
    """Every command hook the bundle declares, in file order, one index space per event."""
    discovered: list[Hook] = []
    index_by_event: dict[str, int] = {}
    for doc in bundle.docs:
        for event, entry in event_entries(doc):
            for handler in handlers_in(entry):
                command = _command_of(handler, bundle.command_fields)
                if command is None:
                    continue
                index = index_by_event.get(event, 0)
                argv = _argv_of(handler, bundle.command_fields)
                env = handler.get("env") if bundle.hook_env else None
                env = env if isinstance(env, dict) else {}
                env = {k: v for k, v in env.items() if isinstance(v, str) and _usable(k, v)}
                matcher, inside = entry.get("matcher"), doc.source.endswith(".md")
                discovered.append(
                    Hook(event, index, command, doc.source, argv, handler, env, matcher, inside)
                )
                index_by_event[event] = index + 1
    return discovered


def not_commands(bundle: Bundle, target: str) -> list[Hook]:
    """The hooks this client runs that are no command: a web address, a prompt, a tool.

    `command` holds their kind. They are not started here, so what they say is never heard.
    """
    rules = facts("rules").get(target)
    if rules is None:
        return []
    kinds = {k for k in rules["handlers"] if k != "command"} - set(rules["skipped_handlers"])
    found = []
    for doc in bundle.docs:
        for event, entry in event_entries(doc):
            for handler in handlers_in(entry):
                kind = handler.get("type")
                if isinstance(kind, str) and kind in kinds:
                    where, inside = entry.get("matcher"), doc.source.endswith(".md")
                    found.append(
                        Hook(event, len(found), kind, doc.source, None, handler, {}, where, inside)
                    )
    return found


def discover_hooks(subject_path: Path, target: str) -> list[Hook]:
    """Every command hook `target`'s client would run for this plugin bundle, in file order.

    Files that could not be read are in `read_bundle(...).unreadable`; a caller that reports "no
    hooks" must look there first.
    """
    return hooks_in(read_bundle(subject_path, target))


def plugin_root_env(target: str, subject_path: Path) -> dict[str, str]:
    """Every plugin-root variable the target sets, pointing at the plugin; `{}` if unknown.

    Always an absolute path, as a client sets it: a relative one would make every hook look broken
    from any other folder.
    """
    info = layout(target)
    if info is None:
        return {}
    return {var: str(Path(subject_path).absolute()) for var in info["root_vars"]}


def starts_in_plugin(target: str, event: str) -> bool:
    """Whether the client starts this event's hooks in the plugin's own folder."""
    info = layout(target) or {}
    return info.get("hook_folder") == "plugin" and event not in info["hook_folder_session_events"]
