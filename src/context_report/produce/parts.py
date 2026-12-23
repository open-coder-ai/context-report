"""The files of an artifact an agent puts in its context, and when: always, or only on use."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from context_report.frontmatter import (
    FrontmatterError,
    may_have_field,
    split,
    split_loosely,
)
from context_report.produce.layout import facts, is_open_format, layout
from context_report.produce.paths import file_inside, holds_something, inside, too_large

SKILL, COMMAND, AGENT, RULE, REFERENCE, TEXT = (
    "skill",
    "command",
    "agent",
    "rule",
    "reference",
    "text",
)
_YES = ("true", "yes", "on", "1")
_MARKDOWN = (".md", ".mdc", ".markdown")
#: Frontmatter fields the agent lists so the model can choose a part it has not opened.
_LISTED_FIELDS = ("name", "description", "when_to_use")


MCP_TOOLS = "MCP tool descriptions, which only the running server can list"
#: The most files beside a plugin's skills that are counted, and how much they may hold together.
MAX_BESIDE = 2_000
MAX_BESIDE_BYTES = 10_000_000


@dataclass(frozen=True)
class Part:
    kind: str
    path: Path


def _inside(root: Path, declared: Any) -> list[Path]:
    """The manifest's path or list of paths, kept only where they stay inside the plugin."""
    if isinstance(declared, dict):  # Claude Code's map of command names
        declared = [v.get("source") for v in declared.values() if isinstance(v, dict)]
    items = [declared] if isinstance(declared, str) else declared
    if not isinstance(items, list):
        return []
    found = {inside(root, i): root / i for i in items if isinstance(i, str)}
    return [path for resolved, path in found.items() if resolved]  # one each, however often named


def _markdown(root: Path, folder: Path, kind: str) -> list[Path]:
    """The kind's files in `folder`; a link that leaves the plugin is not one of its files."""
    if folder.is_file():
        found = [folder]
    elif kind == SKILL:  # one folder per skill; a SKILL.md deeper down is that skill's own material
        found = [folder / "SKILL.md", *folder.glob("*/SKILL.md")]
    else:
        found = [p for p in folder.rglob("*") if p.suffix in _MARKDOWN]
    return [p for p in found if file_inside(root, os.path.relpath(p, root))]


def _plugin_parts(root: Path, target: str, manifest: Any) -> list[Part]:
    """Every skill, command, agent and rule in the folders this target reads them from."""
    is_open = is_open_format(manifest)  # it has no fields for parts, and may hold fewer kinds
    fields = manifest if isinstance(manifest, dict) and not is_open else {}
    only = ((layout(target) or {}).get("open_format") or {}).get("parts") if is_open else None
    out: list[Part] = []
    for kind, where in _folders(target).items():
        if only is not None and kind not in only:
            continue
        declared = _inside(root, fields.get(f"{kind}s"))
        if where.get("declared_files_only"):
            declared = [p for p in declared if not p.is_dir()]
        keep = not declared or where["declared"] == "add"
        folders = [*([root / f for f in where["folders"]] if keep else []), *declared]
        found = [p for f in folders for p in _markdown(root, f, kind)]
        if kind == SKILL and not found and not declared and file_inside(root, "SKILL.md"):
            found = [root / "SKILL.md"]  # a plugin that is one skill
        # dict.fromkeys: a folder both default and declared is read once.
        out.extend(Part(kind, p) for p in sorted(dict.fromkeys(found)))
    return out


def _folders(target: str) -> dict[str, Any]:
    info = layout(target)
    return info["parts"] if info else {SKILL: {"folders": ["skills"], "declared": "add"}}


def _markdown_below(root: Path, folder: Path, seen: set[Path]) -> Iterator[Path]:
    """Every Markdown file in this folder of `root`, without hidden folders and installed packages.

    A link is followed only inside `root`, and no folder is walked twice: `seen` holds those done.
    """
    left = [folder]
    while left:
        here = left.pop()
        real = inside(root, os.path.relpath(here, root))
        if real is None or real in seen or not real.is_dir():
            continue
        seen.add(real)
        try:
            names = sorted(os.listdir(here))
        except OSError:  # a folder nobody may read
            continue
        yield from (here / n for n in names if Path(n).suffix in _MARKDOWN)
        left.extend(
            here / n
            for n in reversed(names)
            if not n.startswith(".") and n != "node_modules" and (here / n).is_dir()
        )


@dataclass(frozen=True)
class Beside:
    """The Markdown in the folders of a subject's skills that no agent loads by itself."""

    parts: list[Part]
    #: What is left out when there is more than is read here.
    left_out: list[str]


def beside(root: Path, parts: list[Part]) -> Beside:
    """What a skill's text may tell the agent to open, and which then costs what it holds."""
    root = Path(root)
    known = {p.path.resolve() for p in parts}
    seen: set[Path] = set()
    out: list[Part] = []
    room = MAX_BESIDE_BYTES
    for folder in sorted({p.path.parent for p in parts if p.kind == SKILL}):
        for path in _markdown_below(root, folder, seen):
            whole = file_inside(root, os.path.relpath(path, root))
            if whole is None or whole in known:
                continue
            room -= whole.stat().st_size
            if len(out) == MAX_BESIDE or room < 0:
                return Beside(out, [f"other files beside the skills: more than {len(out):,}"])
            known.add(whole)
            out.append(Part(REFERENCE, path))
    return Beside(out, [])


def _files(folder: Path, pattern: str) -> list[Path]:
    return sorted(p for p in folder.glob(pattern) if file_inside(folder, p.name))


def parts_of(subject: Path, subject_kind: str, target: str, manifest: Any = None) -> list[Part]:
    """Every file of the subject that reaches the agent's context, for a subject of this kind."""
    subject = Path(subject)
    if subject_kind == "plugin":
        return _plugin_parts(subject, target, manifest)
    if subject_kind == "skill":
        return [Part(SKILL, p) for p in _files(subject, "SKILL.md")]
    if subject_kind == "subagent":
        return [Part(AGENT, subject)]
    if subject_kind == "instruction-file":
        return [Part(TEXT, subject)]
    if subject_kind == "mcp-server":
        return [Part(TEXT, p) for p in _files(subject, "*.json")]
    if subject_kind == "hook":
        return []
    raise ValueError(f"unknown subject kind {subject_kind!r}")


#: More values than any block of 20,000 characters holds, unless it repeats one through YAML's
#: aliases, which can stand for billions.
_MAX_VALUES = 20_000


def _as_json(value: Any, room: list[int], depth: int = 0) -> Any:
    """A YAML value as the JSON it stands for. Raises ValueError for one that is far too large."""
    room[0] -= 1
    if room[0] < 0 or depth > 100:  # noqa: PLR2004 -- the depth `load_json` allows too
        raise ValueError("holds too much to read")
    if isinstance(value, dict):
        return {str(k): _as_json(v, room, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_as_json(v, room, depth + 1) for v in value]
    return value if value is None or isinstance(value, (str, int, float, bool)) else str(value)


@dataclass(frozen=True)
class InsideParts:
    """What skill and agent files hold under `hooks`, by kind: (file, value)."""

    found: dict[str, list[tuple[str, Any]]]
    #: Files that may declare hooks, but whose block could not be read.
    unread: list[str]


def _own_hooks(path: Path) -> tuple[Any, bool]:
    """What this file holds under `hooks`, or None; and whether it may hold hooks not read here."""
    if too_large(path):
        return None, True
    text = _text_of(path)
    try:
        meta, _ = split(text)
    except FrontmatterError:
        return None, may_have_field(text, "hooks")
    if "hooks" not in meta:
        return None, "<<" in meta and may_have_field(text, "hooks")
    try:
        return _as_json(meta["hooks"], [_MAX_VALUES]), False
    except ValueError:
        return None, True


def hooks_inside(
    subject: Path, subject_kind: str, target: str, manifest: Any = None
) -> InsideParts:
    """The hooks written in the front matter of every skill and agent file.

    Only Claude Code is documented to read them, and in a plugin only those of a skill.
    """
    inside_parts = InsideParts({}, [])
    if target != "claude_code":
        return inside_parts
    for part in parts_of(subject, subject_kind, target, manifest):
        if part.kind not in (SKILL, AGENT):
            continue
        name = part.path.relative_to(subject).as_posix() if subject.is_dir() else subject.name
        try:
            hooks, unread = _own_hooks(part.path)
        except OSError:  # reported with the part itself
            continue
        if unread and not (part.kind == AGENT and subject_kind == "plugin"):
            inside_parts.unread.append(name)
        if hooks is not None:
            inside_parts.found.setdefault(part.kind, []).append((name, hooks))
    return inside_parts


def _text_of(path: Path) -> str:
    return "" if too_large(path) else path.read_text("utf-8", errors="replace")


def _has_mcp_servers(root: Path, target: str, manifest: Any) -> bool:
    """Whether the agent finds an MCP server list: its default file, or one the manifest gives."""
    names = (layout(target) or {}).get("mcp_files", (".mcp.json",))
    declared = manifest.get("mcpServers") if isinstance(manifest, dict) else None
    return bool(declared) or any(file_inside(root, n) for n in names)


def uncounted(subject: Path, subject_kind: str, target: str, manifest: Any = None) -> list[str]:
    """What the count leaves out although it may cost context: said on the row, never silent."""
    if subject_kind != "plugin":
        return []
    out = []
    if target == "claude_code" and (Path(subject) / "CLAUDE.md").is_file():
        out.append("CLAUDE.md, which Claude Code does not load from a plugin")
    if _has_mcp_servers(Path(subject), target, manifest):
        out.append(MCP_TOOLS)
    read = {f for where in _folders(target).values() for f in where["folders"]}
    out.extend(
        f"{d}/, which {target} is not documented to load"
        for d in ("skills", "commands", "agents", "rules")
        if d not in read and (Path(subject) / d).is_dir() and holds_something(Path(subject) / d)
    )
    return out


def field_text(meta: dict[str, Any], name: str) -> str:
    """A frontmatter field as text; empty for a list or mapping, which is not a description."""
    value = meta.get(name)
    return str(value) if isinstance(value, (str, int, float)) else ""


def read_fields(text: str, target: str) -> tuple[dict[str, Any], str]:
    """A part's frontmatter as this client reads it, or no fields when it reads none.

    Claude Code takes the plain `key: value` lines of a block that is not valid YAML; whether the
    others do is not documented.
    """
    if target == "claude_code":
        return split_loosely(text)
    try:
        return split(text)
    except FrontmatterError:
        return {}, text


def split_text(kind: str, text: str, target: str) -> tuple[str, str]:
    """(in the context from the start, loaded only when the part is used)."""
    if kind == TEXT:
        return text, ""
    if kind == REFERENCE:
        return "", text
    if kind == RULE:
        meta, body = split_loosely(text)
        if meta.get("alwaysApply") is True or not meta:
            return body, ""
    else:
        meta, body = read_fields(text, target)
    if not field_text(meta, "description") and kind != AGENT:
        # Claude Code lists a skill with no description by its first line of text.
        meta = {**meta, "description": next((ln for ln in body.splitlines() if ln.strip()), "")}
    hidden = field_text(meta, "disable-model-invocation").lower() in _YES
    if target == "claude_code" and hidden:
        return "", body
    name, *described = (field_text(meta, f) for f in _LISTED_FIELDS)
    most = facts("rules").get(target, {}).get("skill_listing_max_chars")
    listed = "\n".join(filter(None, described))[: None if kind == AGENT else most]
    return "\n".join(filter(None, (name, listed))), body


def runs_apart(kind: str, text: str, target: str) -> bool:
    """Whether using this part starts an agent with a context of its own."""
    if kind == AGENT:
        return True
    if target != "claude_code" or kind not in (SKILL, COMMAND):
        return False
    return field_text(read_fields(text, target)[0], "context").strip().lower() == "fork"
