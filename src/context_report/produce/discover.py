"""Discover a plugin bundle's own hooks, instead of asking the user to name a hook command."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

from context_report.produce.findings import Finding, problem


def _table() -> dict[str, Any]:
    blob = files("context_report.data").joinpath("bundle-layout-v0.1.json").read_text("utf-8")
    return json.loads(blob)["targets"]


def targets() -> tuple[str, ...]:
    return tuple(sorted(_table()))


def layout(target: str) -> dict[str, Any] | None:
    """The bundle-layout facts for `target` (hooks file, plugin-root var), or None if unknown."""
    return _table().get(target)


@dataclass(frozen=True)
class Hook:
    """One hook command declared in a plugin's hooks file, under one event."""

    event: str
    index: int
    command: str
    #: The hooks file (or manifest) that declares it, relative to the plugin.
    source: str = field(default="", compare=False)
    #: True when the client starts `command` directly with `args`, with no shell in between.
    exec_form: bool = field(default=False, compare=False)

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


@dataclass(frozen=True)
class Bundle:
    """What the client would read from a plugin: its manifest, its hooks documents, and every file
    among them that could not be read. A file in `unreadable` is never reported as absent."""

    manifest_path: str | None
    manifest: Any
    docs: tuple[HooksDoc, ...]
    unreadable: tuple[Finding, ...]
    command_fields: tuple[str, ...] = ("command",)


def _load_json(root: Path, name: str) -> tuple[Any, Finding | None]:
    try:
        return json.loads((root / name).read_text("utf-8")), None
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else "not UTF-8 text"
        return None, problem(name, f"can't be read: {reason}", "make it a readable UTF-8 file")
    except json.JSONDecodeError as exc:
        where = f"line {exc.lineno} column {exc.colno}"
        return None, problem(
            name,
            f"is not valid JSON ({exc.msg} at {where}), so nothing in it is loaded",
            f"correct the JSON at {where}",
        )


def _declared_docs(
    root: Path, declared: Any, manifest_path: str
) -> tuple[list[str], list[HooksDoc], list[Finding]]:
    """The manifest's `hooks` field: file names inside the plugin, inline documents, problems."""
    names: list[str] = []
    problems: list[Finding] = []
    inline: list[HooksDoc] = []
    for item in declared if isinstance(declared, list) else [declared]:
        if isinstance(item, dict):
            inline.append(HooksDoc(manifest_path, item, inline=True))
        if not isinstance(item, str):
            continue
        resolved = (root / item).resolve()
        # A hooks file outside the plugin is not covered by its digest, and is not installed.
        if not resolved.is_relative_to(root.resolve()):
            problems.append(
                problem(
                    manifest_path,
                    f"names a hooks file outside the plugin ({item}), which is not loaded",
                    "move the file into the plugin and point `hooks` at it",
                )
            )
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


def read_bundle(subject_path: Path, target: str) -> Bundle:
    """Every hooks document `target`'s client would read for this plugin, plus what it could not.

    An unknown target has no recorded layout, so it yields an empty bundle.
    """
    root = Path(subject_path)
    info = layout(target)
    if info is None:
        return Bundle(None, None, (), ())
    unreadable: list[Finding] = []
    inline: list[HooksDoc] = []
    defaults = [info["hooks_file"], *info["legacy_hooks_files"]]
    names: list[str] = [n for n in defaults if (root / n).is_file()][:1]
    manifest = None
    manifest_path = next((m for m in info["manifests"] if (root / m).is_file()), None)
    if manifest_path:
        manifest, bad = _load_json(root, manifest_path)
        if bad:
            unreadable.append(bad)
        declared = manifest.get("hooks") if isinstance(manifest, dict) else None
        if declared is not None:
            declared_names, inline, problems = _declared_docs(root, declared, manifest_path)
            unreadable.extend(problems)
            names = (
                declared_names if info["manifest_hooks"] == "replace" else names + declared_names
            )
    docs: list[HooksDoc] = []
    seen: set[Path] = set()
    for name in names:
        resolved = (root / name).resolve()
        if (
            resolved in seen
            or not resolved.is_relative_to(root.resolve())
            or not resolved.is_file()
        ):
            continue
        seen.add(resolved)
        body, bad = _load_json(root, name)
        if bad:
            unreadable.append(bad)
        else:
            docs.append(HooksDoc(name, body))
    return Bundle(
        manifest_path,
        manifest,
        tuple(docs + inline),
        tuple(unreadable),
        tuple(info["command_fields"]),
    )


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
                exec_form = isinstance(handler.get("args"), list)
                discovered.append(Hook(event, index, command, doc.source, exec_form))
                index_by_event[event] = index + 1
    return discovered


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
