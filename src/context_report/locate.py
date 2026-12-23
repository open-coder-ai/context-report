"""What a path holds: which kind of artifact, for which agents, and which plugins it lists."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from context_report.produce import discover
from context_report.produce.findings import Finding, problem
from context_report.produce.paths import inside

DEFAULT_TARGET = "claude_code"
#: A manifest that only one target reads, so finding it says who the plugin is for.
_OWN_MANIFEST = {
    ".claude-plugin/plugin.json": "claude_code",
    ".codex-plugin/plugin.json": "codex_cli",
    ".cursor-plugin/plugin.json": "cursor",
    ".plugin/plugin.json": "copilot",
    ".github/plugin/plugin.json": "copilot",
}


def kind_of(path: Path) -> str:
    """What this path is, from its own files; a ValueError says how to name it instead."""
    if path.is_file():
        if path.suffix.lower() in (".md", ".mdc"):
            return "instruction-file"
        raise ValueError(f"{path}: not a plugin, skill or Markdown file; name its --kind")
    if discover.manifests_in(path):
        return "plugin"
    if os.path.isfile(path / "SKILL.md"):
        return "skill"
    known = ("hooks/hooks.json", "skills", "commands", "agents", "com.github.copilot")
    if any(os.path.exists(path / k) for k in known):
        return "plugin"
    raise ValueError(
        f"{path}: found no plugin manifest, SKILL.md, hooks/ or skills/ here; name its --kind, or "
        "point at the plugin's own folder"
    )


def _root_manifest_targets(path: Path) -> list[str]:
    """Who a root `plugin.json` is for: every client that reads the open format, or Copilot, whose
    own manifest has the same name."""
    if not os.path.isfile(path / discover.OPEN_MANIFEST):
        return []
    body, _ = discover.load_json(path, discover.OPEN_MANIFEST)
    formats = {t: (discover.layout(t) or {}).get("open_format") for t in discover.targets()}
    if discover.is_open_format(body):
        return [t for t, how in formats.items() if how]
    named = [
        t for t, how in formats.items() if how and discover.client_settings(body, how["extension"])
    ]
    return named or ["copilot"]


def manifest_targets(path: Path) -> list[str]:
    """The agents whose manifest this plugin carries."""
    own = [t for m, t in _OWN_MANIFEST.items() if os.path.isfile(path / m)]
    return list(dict.fromkeys([*own, *_root_manifest_targets(path)]))


def targets_of(path: Path) -> list[str]:
    """The agents whose own manifest this plugin carries, or Claude Code when it has none."""
    return manifest_targets(path) or [DEFAULT_TARGET]


@dataclass
class Marketplace:
    """The plugins kept in this same repository, by folder, and what is wrong with the listings."""

    #: folder -> the agents whose marketplace file names it.
    plugins: dict[Path, list[str]] = field(default_factory=dict)
    problems: list[Finding] = field(default_factory=list)


def _entries(doc: Any, listing: str) -> tuple[list[Any], Finding | None]:
    entries = doc.get("plugins") if isinstance(doc, dict) else None
    if isinstance(entries, list):
        return entries, None
    return [], problem(
        listing,
        "can't be read as a marketplace: it has no `plugins` list",
        'write it as {"name": "...", "plugins": [{"name": "...", "source": "./..."}]}',
    )


def marketplace_of(root: Path) -> Marketplace | None:
    """Every marketplace file in this repository, whichever agents they are for; None if none."""
    found = Marketplace()
    seen: set[Path] = set()
    for target in discover.targets():
        info = discover.layout(target) or {}
        for listing in info["marketplaces"]:
            if not os.path.isfile(root / listing):
                continue
            if (root / listing) not in seen:
                seen.add(root / listing)
                _read_listing(root, listing, target, found, bare=info["bare_sources"])
            break  # a client reads the first of its files that is there
    return found if seen else None


def _read_listing(root: Path, listing: str, target: str, out: Marketplace, *, bare: bool) -> None:
    doc, bad = discover.load_json(root, listing)
    entries, unusable = ([], bad) if bad else _entries(doc, listing)
    if unusable:
        out.problems.append(unusable)
    metadata = doc.get("metadata") if isinstance(doc, dict) else None
    base = metadata.get("pluginRoot") if isinstance(metadata, dict) else None
    for i, entry in enumerate(entries):
        path, fault = _local_plugin(root, entry, base if isinstance(base, str) else None, bare=bare)
        if path:
            targets = out.plugins.setdefault(path, [])
            if target not in targets:
                targets.append(target)
        if fault:
            name = entry.get("name") if isinstance(entry, dict) else None
            label = f"plugin {name!r}" if isinstance(name, str) else f"plugin entry {i + 1}"
            out.problems.append(problem(listing, f"{label} {fault}", "correct its `source`"))


def _local_plugin(
    root: Path, entry: Any, base: str | None, *, bare: bool
) -> tuple[Path | None, str | None]:
    """The folder a marketplace entry names in this repository, or what is wrong with it.

    Neither, for a plugin kept in another repository. `base` is the marketplace's
    `metadata.pluginRoot`, which lets an entry give a bare folder name; with `bare` its client
    takes one anyway.
    """
    source = entry.get("source") if isinstance(entry, dict) else None
    if isinstance(source, dict):
        elsewhere = any(k in source for k in ("url", "repo", "package"))
        if elsewhere or source.get("source", "local") != "local":
            return None, None
        source = source.get("path")
    if not isinstance(source, str) or not source:
        return None, "has no `source`"
    if "://" in source:
        return None, None
    names = [source] if bare or source.startswith(".") else []
    names += [f"{base}/{source}"] if base else []
    if not names:
        return None, f"points at {source}, which does not start with ./"
    for name in names:
        path = inside(root, name)
        if path is not None and path.is_dir():
            return path, None
    return None, f"points at {source}, which is not a folder in this repository"
