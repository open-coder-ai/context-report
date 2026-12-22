"""The files of an artifact an agent puts in its context, and when: always, or only on use."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from context_report.frontmatter import FrontmatterError, split, split_loosely
from context_report.produce.discover import layout
from context_report.produce.paths import file_inside, inside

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


@dataclass(frozen=True)
class Part:
    kind: str
    path: Path


def _inside(root: Path, declared: Any) -> list[Path]:
    """The manifest's path or list of paths, kept only where they stay inside the plugin."""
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
    return [p for p in found if file_inside(root, p.relative_to(root))]


def _plugin_parts(root: Path, target: str, manifest: Any) -> list[Part]:
    """Every skill, command, agent and rule in the folders this target reads them from."""
    fields = manifest if isinstance(manifest, dict) else {}
    out: list[Part] = []
    for kind, where in _folders(target).items():
        declared = _inside(root, fields.get(f"{kind}s"))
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


def _files(folder: Path, pattern: str) -> list[Path]:
    return sorted(p for p in folder.glob(pattern) if file_inside(folder, p.name))


def parts_of(subject: Path, subject_kind: str, target: str, manifest: Any = None) -> list[Part]:
    """Every file of the subject that reaches the agent's context, for a subject of this kind."""
    subject = Path(subject)
    if subject_kind == "plugin":
        return _plugin_parts(subject, target, manifest)
    if subject_kind == "skill":
        others = [p for p in _files(subject, "*.md") if p.name != "SKILL.md"]
        main = [Part(SKILL, p) for p in _files(subject, "SKILL.md")]
        return [*main, *(Part(REFERENCE, p) for p in others)]
    if subject_kind == "subagent":
        return [Part(AGENT, subject)]
    if subject_kind == "instruction-file":
        return [Part(TEXT, subject)]
    if subject_kind == "mcp-server":
        return [Part(TEXT, p) for p in _files(subject, "*.json")]
    if subject_kind == "hook":
        return []
    raise ValueError(f"unknown subject kind {subject_kind!r}")


def uncounted(subject: Path, subject_kind: str, target: str) -> list[str]:
    """What the count leaves out although it may cost context: said on the row, never silent."""
    if subject_kind != "plugin":
        return []
    out = []
    if any((Path(subject) / name).is_file() for name in (".mcp.json", "mcp.json")):
        out.append("MCP tool descriptions, which only the running server can list")
    read = {f for where in _folders(target).values() for f in where["folders"]}
    out.extend(
        f"{d}/, which {target} is not documented to load"
        for d in ("skills", "commands", "agents", "rules")
        if d not in read and (Path(subject) / d).is_dir()
    )
    return out


def field_text(meta: dict[str, Any], name: str) -> str:
    """A frontmatter field as text; empty for a list or mapping, which is not a description."""
    value = meta.get(name)
    return str(value) if isinstance(value, (str, int, float)) else ""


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
        try:
            meta, body = split(text)
        except FrontmatterError:
            meta, body = {}, text
    if not field_text(meta, "description") and kind != AGENT:
        # Claude Code lists a skill with no description by its first line of text.
        meta = {**meta, "description": next((ln for ln in body.splitlines() if ln.strip()), "")}
    hidden = str(meta.get("disable-model-invocation")).lower() in _YES
    if target == "claude_code" and hidden:
        return "", body
    return "\n".join(filter(None, (field_text(meta, f) for f in _LISTED_FIELDS))), body
