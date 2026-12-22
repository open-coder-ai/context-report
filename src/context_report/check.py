"""`context-report check`: what is wrong with a plugin, skill or instruction file, and the fix.

It reads files and runs nothing, unless `--run` is given.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from context_report import annotate
from context_report.produce import discover, payloads, static
from context_report.produce.conformance import findings as structure_findings
from context_report.produce.cost import context_tokens_row
from context_report.produce.findings import PROBLEM, Finding, problem, warning
from context_report.produce.parts import parts_of, uncounted
from context_report.produce.paths import inside
from context_report.produce.reachability import reachability_row, start_folders
from context_report.produce.run import NO_BYTECODE, parse_env, scoped_environ
from context_report.rows import ERROR, FAILED
from context_report.terminal import emit, printable

_FOLDER = {
    "root": "the plugin's folder",
    "nested": "a folder inside the plugin",
    "parent": "the folder above the plugin",
    "outside": "an unrelated folder",
}
#: A manifest that only one target reads, so finding it says who the plugin is for.
_OWN_MANIFEST = {
    ".claude-plugin/plugin.json": "claude_code",
    ".codex-plugin/plugin.json": "codex_cli",
    ".cursor-plugin/plugin.json": "cursor",
    "plugin.json": "copilot",
    ".plugin/plugin.json": "copilot",
    ".github/plugin/plugin.json": "copilot",
}
_MARKETPLACE = ".claude-plugin/marketplace.json"
_DEFAULT_TARGET = "claude_code"


@dataclasses.dataclass(frozen=True)
class Checked:
    """One artifact checked for one agent."""

    name: str
    kind: str
    target: str
    findings: list[Finding]
    #: hook id -> starts, broken or unknown, and why.
    hooks: dict[str, dict[str, str]]
    #: always-on and on-invoke token estimates; None when the artifact has no text to count.
    tokens: dict[str, Any] | None
    #: the folder each finding's `path` starts from.
    folder: str = "."

    @property
    def ok(self) -> bool:
        return not any(f.severity == PROBLEM for f in self.findings)


def kind_of(path: Path) -> str:
    """What this path is, from its own files; a ValueError says how to name it instead."""
    if path.is_file():
        if path.suffix.lower() in (".md", ".mdc"):
            return "instruction-file"
        raise ValueError(f"{path}: not a plugin, skill or Markdown file; name its --kind")
    if any((path / m).is_file() for m in _OWN_MANIFEST):
        return "plugin"
    if (path / "SKILL.md").is_file():
        return "skill"
    known = ("hooks/hooks.json", "skills", "commands", "agents", "com.github.copilot")
    if any((path / k).exists() for k in known):
        return "plugin"
    raise ValueError(
        f"{path}: found no plugin manifest, SKILL.md, hooks/ or skills/ here; name its --kind, or "
        "point at the plugin's own folder"
    )


def targets_of(path: Path) -> list[str]:
    """The agents whose own manifest this plugin carries, or Claude Code when it has none."""
    found = [t for m, t in _OWN_MANIFEST.items() if (path / m).is_file()]
    return list(dict.fromkeys(found)) or [_DEFAULT_TARGET]


def marketplace_plugins(root: Path) -> tuple[list[Path], list[Finding]] | None:
    """The plugins a marketplace keeps in this same repository; None if this is not one."""
    listing = root / _MARKETPLACE
    if not listing.is_file():
        return None
    doc, bad = discover.load_json(root, _MARKETPLACE)
    if bad:
        return [], [bad]
    entries = doc.get("plugins") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        found = problem(
            _MARKETPLACE,
            "can't be read as a marketplace: it has no `plugins` list",
            'write it as {"name": "...", "plugins": [{"name": "...", "source": "./..."}]}',
        )
        return [], [found]
    metadata = doc.get("metadata")
    base = metadata.get("pluginRoot") if isinstance(metadata, dict) else None
    plugins: list[Path] = []
    problems: list[Finding] = []
    for i, entry in enumerate(entries):
        path, fault = _local_plugin(root, entry, base if isinstance(base, str) else None)
        if path and path not in plugins:
            plugins.append(path)
        if fault:
            name = entry.get("name") if isinstance(entry, dict) else None
            label = f"plugin {name!r}" if isinstance(name, str) else f"plugin entry {i + 1}"
            problems.append(problem(_MARKETPLACE, f"{label} {fault}", "correct its `source`"))
    return plugins, problems


def _local_plugin(root: Path, entry: Any, base: str | None) -> tuple[Path | None, str | None]:
    """The folder a marketplace entry names in this repository, or what is wrong with it.

    Neither, for a plugin kept in another repository. `base` is the marketplace's
    `metadata.pluginRoot`, which lets an entry give a bare folder name.
    """
    source = entry.get("source") if isinstance(entry, dict) else None
    if isinstance(source, dict):
        return None, None
    if not isinstance(source, str) or not source:
        return None, "has no `source`"
    names = [source] if source.startswith(".") else []
    names += [f"{base}/{source}"] if base else []
    if not names:
        return None, f"points at {source}, which does not start with ./"
    for name in names:
        path = inside(root, name)
        if path is not None and path.is_dir():
            return path, None
    return None, f"points at {source}, which is not a folder in this repository"


def _not_copied(folder: str, names: list[str]) -> list[str]:
    """`.git`, and what is neither a file, a folder nor a link: a pipe or a socket."""
    kept = {n for n in names if (p := Path(folder, n)).is_symlink() or p.is_file() or p.is_dir()}
    return [n for n in names if n == ".git" or n not in kept]


@contextmanager
def _copy_of(plugin: Path) -> Iterator[Path]:
    """A throwaway copy, so a hook that writes beside itself does not change the real plugin."""
    with tempfile.TemporaryDirectory(prefix="context-report-check-") as tmp:
        copy = Path(tmp) / "plugin"  # not its own name: a space there is not the plugin's fault
        shutil.copytree(plugin, copy, symlinks=True, ignore=_not_copied)
        yield copy


def _run_one(
    hook: discover.Hook, plugin: Path, target: str
) -> tuple[dict[str, str], Finding | None]:
    """Start one hook from every folder its agent may start it in."""
    shape = payloads.shape(target)
    if shape and hook.event == shape["event_name"]:
        payload, _ = payloads.pre_tool_payload(target, "true", cwd=str(plugin))
    else:
        payload = payloads.event_payload(target, hook.event, cwd=str(plugin))
    folders = start_folders(target, hook.event)
    row = reachability_row(hook.command, plugin, payload=payload, folders=folders, argv=hook.argv)
    label = f"{hook.event} hook {hook.index + 1}"
    if row.result == ERROR:
        why = "it did not finish in 10 seconds or could not be run"
        found = warning(hook.source, f"{label}: {why}", "run it by hand to see what it waits for")
        return {"status": static.UNKNOWN, "detail": why}, found
    if row.result != FAILED:
        return {"status": static.STARTS, "detail": f"ran from {len(folders)} folder(s)"}, None
    unreachable = row.values["unreachable_from"]
    said = next((row.values["stderr_first_line"][c] for c in unreachable), "")
    where = "any folder" if len(unreachable) == len(folders) else _FOLDER[unreachable[0]]
    detail = f"it does not start from {where}" + (f" ({said})" if said else "")
    var = (discover.layout(target) or {}).get("root_var", "PLUGIN_ROOT")
    fix = f"name its script through ${{{var}}} and check that the script is in the plugin"
    return {"status": static.BROKEN, "detail": detail}, problem(
        hook.source, f"{label} can't start: {detail}", fix
    )


def _check_hooks(
    plugin: Path, target: str, *, run: bool, env: dict[str, str]
) -> tuple[dict[str, dict[str, str]], list[Finding]]:
    hooks = discover.discover_hooks(plugin, target)
    statuses: dict[str, dict[str, str]] = {}
    found: list[Finding] = []
    for h in hooks:
        read = static.resolve(h, plugin, target)
        statuses[h.hook_id] = {"status": read.status, "detail": read.detail}
        if read.finding:
            found.append(read.finding)
    unbroken = [h for h in hooks if statuses[h.hook_id]["status"] != static.BROKEN]
    if run and unbroken:
        with _copy_of(plugin) as copy:
            variables = {**NO_BYTECODE, **discover.plugin_root_env(target, copy), **env}
            with scoped_environ(variables):
                for h in unbroken:
                    statuses[h.hook_id], finding = _run_one(h, copy, target)
                    if finding:
                        found.append(finding)
    return statuses, found


def check(
    path: str | Path,
    *,
    kind: str | None = None,
    target: str | None = None,
    run: bool = False,
    env: dict[str, str] | None = None,
) -> Checked:
    """Check one artifact for one agent. Runs the plugin's own hooks only when `run` is true."""
    path = Path(path)
    if path.name == "SKILL.md" and kind in (None, "skill"):
        kind, path = "skill", path.parent
    kind = kind or kind_of(path)
    target = target or (targets_of(path)[0] if kind == "plugin" else _DEFAULT_TARGET)
    found = structure_findings(path, kind, target)
    hooks: dict[str, dict[str, str]] = {}
    manifest = None
    if kind == "plugin":
        manifest = discover.read_bundle(path, target).manifest
        hooks, hook_findings = _check_hooks(path, target, run=run, env=env or {})
        found.extend(hook_findings)
    row = context_tokens_row(parts_of(path, kind, target, manifest), root=path, target=target)
    if kind == "instruction-file" and not row.measurement:
        found.append(problem(path.name, "can't be read as UTF-8 text", "save it as UTF-8"))
    tokens = None
    if row.measurement:
        tokens = {
            "alwaysOn": int(row.measurement.mean or 0),
            "onInvoke": row.values["onInvoke"],
            "notCounted": uncounted(path, kind, target),
        }
    found.sort(key=lambda f: f.severity != PROBLEM)  # problems first, otherwise in file order
    folder = str(path if path.is_dir() else path.parent)
    return Checked(path.resolve().name, kind, target, found, hooks, tokens, folder)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _hooks_line(hooks: dict[str, dict[str, str]], *, ran: bool) -> str:
    tally = {
        s: sum(h["status"] == s for h in hooks.values())
        for s in (static.STARTS, static.BROKEN, static.UNKNOWN)
    }
    parts = [f"{tally[static.STARTS]} can start", f"{tally[static.BROKEN]} broken"]
    if tally[static.UNKNOWN]:
        hint = "" if ran else " (add --run to start them)"
        parts.append(f"{tally[static.UNKNOWN]} can't be judged by reading{hint}")
    return f"  Hooks    {len(hooks)} found: " + ", ".join(parts)


def _render(c: Checked, *, ran: bool) -> str:
    lines = [f"{printable(c.name)}: {c.kind} for {c.target}", ""]
    for f in c.findings:
        lines.append(f"  {f.severity.upper():8} {printable(f.path)}: {printable(f.message)}")
        if f.detail:
            lines.append(f"  {'':8} {printable(f.detail)}")
        lines.append(f"  {'':8} fix: {printable(f.fix)}")
    if c.findings:
        lines.append("")
    if c.hooks:
        lines.append(_hooks_line(c.hooks, ran=ran))
        lines.extend(
            f"  {'':8} {printable(hook_id)}: {printable(h['detail'])}"
            for hook_id, h in c.hooks.items()
            if h["status"] == static.UNKNOWN
        )
    if c.tokens:
        used = f", {c.tokens['onInvoke']:,} more as its parts are used" * bool(c.tokens["onInvoke"])
        lines.append(f"  Context  about {c.tokens['alwaysOn']:,} tokens in every session{used}")
        lines.extend(f"  {'':8} not counted: {n}" for n in c.tokens["notCounted"])
    problems = sum(f.severity == PROBLEM for f in c.findings)
    warnings = len(c.findings) - problems
    lines.append(f"  Result   {_count(problems, 'problem')}, {_count(warnings, 'warning')}")
    return "\n".join(lines) + "\n"


def add_check_parser(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "check",
        help="find what is broken in a plugin, skill or instruction file, and how to fix it",
        description="Find what is broken and how to fix it. Reads files and runs nothing, unless "
        "--run is given. Exits 1 when it finds a problem.",
    )
    p.add_argument("path", nargs="?", default=".", help="the artifact, or a marketplace repository")
    p.add_argument("--kind", choices=("plugin", "skill", "instruction-file", "subagent"))
    p.add_argument(
        "--target",
        action="append",
        choices=discover.targets(),
        help="agent to check for; repeatable (default: every agent the plugin has a manifest for)",
    )
    p.add_argument(
        "--run",
        action="store_true",
        help="also start every hook, in a copy of the plugin. This runs the plugin's own code with "
        "your permissions; it is not a sandbox",
    )
    p.add_argument("--env", action="append", default=[], metavar="VAR=VALUE", help="used by --run")
    p.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    form = p.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", dest="as_json", help="print it as JSON")
    form.add_argument(
        "--github",
        action="store_true",
        help="for a GitHub Actions step: also show each finding on its file and in the run summary",
    )


def _check_all(args: argparse.Namespace) -> tuple[list[Checked], list[Finding]]:
    root = Path(args.path)
    if not root.exists():
        raise FileNotFoundError(f"{args.path} does not exist")
    env = parse_env(args.env)
    listed = None if args.kind else marketplace_plugins(root)
    paths, listing_problems = listed or ([], [])
    if listed is None or any((root / m).is_file() for m in _OWN_MANIFEST):
        paths = [root, *(p for p in paths if p != root.resolve())]
    out = []
    for path in paths:
        whole_skill = path.name == "SKILL.md"
        kind = args.kind or (
            "plugin" if path != root else "skill" if whole_skill else kind_of(path)
        )
        targets = args.target or (targets_of(path) if kind == "plugin" else [_DEFAULT_TARGET])
        out.extend(check(path, kind=kind, target=t, run=args.run, env=env) for t in targets)
    if not out and not listing_problems:
        raise ValueError(f"{args.path} is a marketplace that keeps no plugin in this repository")
    return out, listing_problems


def run_check(args: argparse.Namespace) -> int:
    try:
        checked, listing = _check_all(args)
    except (OSError, ValueError) as exc:
        print(f"error: {printable(str(exc))}", file=sys.stderr)  # noqa: T201
        if args.github:
            annotate.show_error(str(exc))
        return 2
    if args.as_json:
        doc = {
            "marketplace": [f.to_dict() for f in listing],
            "checked": [{**dataclasses.asdict(c), "ok": c.ok} for c in checked],
        }
        print(json.dumps(doc, indent=2))  # noqa: T201
    else:
        parts = [
            f"{f.severity.upper()} {f.path}: {printable(f.message)}\n  fix: {f.fix}\n"
            for f in listing
        ]
        parts.extend(_render(c, ran=args.run) for c in checked)
        text = "\n".join(parts).rstrip("\n")
        if args.github:
            placed = [annotate.Placed(Path(args.path), f) for f in listing]
            placed.extend(annotate.Placed(Path(c.folder), f) for c in checked for f in c.findings)
            annotate.show(text, placed, os.environ)
        else:
            emit(text)
    failed = bool(listing) or any(not c.ok or (args.strict and c.findings) for c in checked)
    return 1 if failed else 0
