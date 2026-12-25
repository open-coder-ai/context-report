"""The files of an artifact an agent puts in its context, and when: always, or only on use."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

from context_report.frontmatter import (
    FrontmatterError,
    TooMuchError,
    claude_split,
    may_have_field,
    split,
    split_loosely,
)
from context_report.produce.layout import facts, is_open_format, layout
from context_report.produce.paths import (
    file_inside,
    files_below,
    holds_something,
    inside,
    links_leaving,
    too_large,
)

SKILL, COMMAND, AGENT, RULE, REFERENCE, TEXT = (
    "skill",
    "command",
    "agent",
    "rule",
    "reference",
    "text",
)
#: What an agent puts in a list, by name, for the model to choose from.
LISTED = (SKILL, COMMAND, AGENT)
_YES = ("true", "yes", "on", "1")
_MARKDOWN = (".md", ".mdc", ".markdown")
#: Frontmatter fields the agent lists so the model can choose a part it has not opened.
_LISTED_FIELDS = ("name", "description", "when_to_use")


MCP_TOOLS = "MCP tool descriptions, which only the running server can list"
#: The most files beside a plugin's skills that are counted, and how much they may hold together.
MAX_BESIDE = 2_000
MAX_BESIDE_BYTES = 10_000_000
MAX_SEARCHED_BYTES = 10_000_000  #: how much of the skills' texts is searched for names of files
MAX_NAMED = 20_000  #: how many names in the skills' texts are looked up
_DEEPEST = 30  #: how many folders below a skill's own are looked into
_SHOWN = 200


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
    if inside(root, os.path.relpath(folder, root)) is None:
        return []  # known before anything out there is listed
    if os.path.isfile(folder):
        found = [folder]
    elif kind == SKILL:  # one folder per skill; a SKILL.md deeper down is that skill's own material
        own = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
        found = [folder / "SKILL.md", *(folder / n / "SKILL.md" for n in own)]
    else:
        found = [p for p in files_below(folder) if p.suffix in _MARKDOWN]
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
            declared = [p for p in declared if not os.path.isdir(p)]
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


@dataclass(frozen=True)
class Beside:
    """The Markdown in the folders of a subject's skills that no agent loads by itself."""

    parts: list[Part]
    #: What is there and was not read.
    left_out: list[str]
    #: After how much the search for named files stopped, None when it came to its end.
    stopped: str | None = None


#: What a repository keeps at its top for people: no material of a skill, unless that names it.
_FOR_PEOPLE = re.compile(
    r"(?:readme|changelog|changes|history|license|licence|notice|contributing|code_of_conduct"
    r"|security|support|governance|authors|maintainers)(?:[.-].*)?",
    re.IGNORECASE,
)


def _markdown_below(root: Path, folder: Path, seen: set[Path], unread: list[str]) -> Iterator[Path]:
    """Every Markdown file in this folder of `root`, without hidden folders and installed packages.

    A link is followed only inside `root`, and no folder is walked twice: `seen` holds those done.
    A folder that can't be read is added to `unread`.
    """
    left = [(folder, 0)]
    while left:
        here, depth = left.pop()
        real = inside(root, os.path.relpath(here, root))
        if real is None or real in seen:
            continue
        seen.add(real)
        try:
            names = sorted(os.listdir(here))
        except OSError:
            unread.append(os.path.relpath(here, root))
            continue
        yield from (here / n for n in names if Path(n).suffix in _MARKDOWN)
        for n in reversed(names):
            if n.startswith(".") or n == "node_modules":
                continue
            if not os.path.isdir(here / n):  # never raises, unlike the same of `Path`
                continue
            if depth == _DEEPEST:
                unread.append(os.path.relpath(here / n, root))
            else:
                left.append((here / n, depth + 1))


#: What a word of a skill's text may be when it names a file: split where no path goes on.
_WORDS = re.compile(r"[^\s`'\"()<>\[\],;|*]+")
#: Files a skill has run or shown, not read by the model as text.
_NOT_READ = re.compile(
    r"\.(?:py|sh|bash|zsh|[mc]?js|tsx?|jsx|rb|pl|php|go|rs|java|ps1|bat|cmd|exe|png|jpe?g|gif|svg|ico"
    r"|webp|pdf|zip|gz|tar|woff2?|ttf|mp4|lock)",
    re.IGNORECASE,
)


def _named_in(text: str) -> list[tuple[str, bool]]:
    """What looks like a file in this text, each once, and whether it is told where that is.

    `notes.md` alone may be any file, the user's own too. A path with a folder in it, a link and a
    path behind a variable say where to look.
    """
    found: dict[str, bool] = {}
    seen: set[str] = set()
    for match in _WORDS.finditer(text):
        word, linked = match.group(), text[max(0, match.start() - 2) : match.start()] == "]("
        if len(word) > _SHOWN or "." not in word or "://" in word or (word in seen and not linked):
            continue
        seen.add(word)
        path = word.split("#")[0].rstrip(".:!?").lstrip("@")
        if path.startswith("$"):  # the variable that names the plugin's or the skill's folder
            path = "./" + path.partition("/")[2]
        suffix = os.path.splitext(path)[1]
        if len(suffix) > 1 and not _NOT_READ.fullmatch(suffix):
            found[path] = found.get(path, False) or linked or "/" in path
        if len(found) == MAX_BESIDE:
            break
    return list(found.items())


@lru_cache(maxsize=1)
def _for_the_agent() -> frozenset[str]:
    """The files an agent reads to set a plugin up. A skill that names one means the user's."""
    names: set[str] = set()
    for info in facts("layout").values():
        names |= {info["hooks_file"], *info["legacy_hooks_files"], *info["manifests"]}
        names |= {*info["mcp_files"], *info["marketplaces"]}
    return frozenset(os.path.normpath(n) for n in names if n)


class _Reading:
    """The files beside the skills as they are found, within what may be read of them."""

    def __init__(self, root: Path, parts: list[Part]) -> None:
        self.root = root
        self.parts: list[Part] = []
        self._known = {p.path.resolve() for p in parts}
        self._room = MAX_BESIDE_BYTES
        self._more = 0
        self._large: list[str] = []
        self.unread: list[str] = []

    def add(self, path: Path) -> None:
        whole = file_inside(self.root, os.path.relpath(path, self.root))
        if whole is None or whole in self._known:
            return
        self._known.add(whole)
        size = whole.stat().st_size
        if len(self.parts) == MAX_BESIDE:
            self._more += 1
        elif size > self._room:
            self._large.append(os.path.relpath(path, self.root))
        else:
            self._room -= size
            self.parts.append(Part(REFERENCE, path))

    def left_out(self) -> list[str]:
        out = []
        if self._more:
            first = f"after the first {len(self.parts):,}"
            out.append(f"{self._more:,} more files beside the skills, {first}")
        if self._large:
            out.append(f"{named(self._large)} beside the skills: too much to read here")
        if self.unread:
            count = len(self.unread)
            out.append(f"what is in {count} of the skills' folders, which can't be read here")
        return out


def out_of_reach(root: Path, target: str, manifest: Any) -> list[str]:
    """The links where this agent looks for skills and commands that lead out of the plugin.

    The agent may read there what is not in the plugin, and what nobody can count.
    """
    fields = manifest if isinstance(manifest, dict) else {}
    where = {"SKILL.md"}
    for kind, folders in _folders(target).items():
        if kind in (SKILL, COMMAND):
            declared = fields.get(f"{kind}s")
            named = [declared] if isinstance(declared, str) else declared
            named = named if isinstance(named, list) else []
            where |= {*folders["folders"], *(n for n in named if isinstance(n, str))}
    tops = [PurePosixPath(os.path.normpath(w)) for w in where]
    links = [PurePosixPath(n) for n in links_leaving(root)]
    return [
        n.as_posix() for n in links if any(n.is_relative_to(t) or t.is_relative_to(n) for t in tops)
    ]


def beside(root: Path, parts: list[Part]) -> Beside:
    """What a skill's text may tell the agent to open, and which then costs what it holds.

    That is the Markdown in the skill's own folder, and any text of the plugin the skill names.
    """
    root = Path(root)
    skills = sorted(p.path for p in parts if p.kind == SKILL)
    reading = _Reading(root, parts)
    seen: set[Path] = set()
    for skill in skills:
        own = _named_in(_text_of(skill)) if skill.parent == root else []
        told = {os.path.normpath(n) for n, sure in own if sure}
        for path in _markdown_below(root, skill.parent, seen, reading.unread):
            for_people = path.parent == root and _FOR_PEOPLE.fullmatch(path.name)
            if not for_people or path.name in told:
                reading.add(path)
    stopped = _look_up(reading, skills)
    left_out = reading.left_out()
    if stopped:
        left_out.append(f"files the skills name: stopped here, after {stopped}")
    return Beside(reading.parts, left_out, stopped)


def _look_up(reading: _Reading, skills: list[Path]) -> str | None:
    """Add the files these skills name. One budget for all of them; says after how much it ended."""
    asked: dict[str, bool] = {}  # path -> whether it is a file for the model
    room = MAX_SEARCHED_BYTES
    for skill in skills:
        room -= os.path.getsize(skill)
        if room < 0:
            return f"{MAX_SEARCHED_BYTES // 1_000_000} MB of text"
        for name, sure in _named_in(skill.read_text("utf-8", errors="replace")):
            # beside the skill first; from the top of the plugin only what is told to be there
            for folder in (skill.parent, reading.root) if sure else (skill.parent,):
                path = os.path.normpath(folder / name)
                if path not in asked:
                    if len(asked) == MAX_NAMED:
                        return f"{MAX_NAMED:,} names"
                    asked[path] = os.path.isfile(path) and _is_material(
                        reading.root, path, sure=sure
                    )
                if asked[path]:
                    reading.add(Path(path))
                    break
    return None


def _is_material(root: Path, path: str, *, sure: bool) -> bool:
    """Whether a file a skill names is for the model, and not the plugin's own paperwork."""
    name = os.path.relpath(path, root)
    return name not in _for_the_agent() and (sure or not _FOR_PEOPLE.fullmatch(name))


def named(paths: list[str]) -> str:
    """The first few of these files, and how many more there are."""
    shown = ", ".join(Path(p).as_posix()[:_SHOWN] for p in paths[:3])
    return shown + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")  # noqa: PLR2004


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
        # A rule file says in its own front matter whether it is in every session.
        return [Part(RULE if subject.suffix.lower() == ".mdc" else TEXT, subject)]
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


def mcp_list(root: Path, target: str, manifest: Any) -> str | None:
    """The file in which the agent finds MCP servers: its default one, or the manifest itself."""
    names = (layout(target) or {}).get("mcp_files", (".mcp.json",))
    declared = manifest.get("mcpServers") if isinstance(manifest, dict) else None
    default = next((n for n in names if file_inside(root, n)), None)
    manifests = (layout(target) or {}).get("manifests", ())
    given = next((m for m in manifests if file_inside(root, m)), "the manifest")
    return default or (given if declared else None)


def uncounted(subject: Path, subject_kind: str, target: str, manifest: Any = None) -> list[str]:
    """What the count leaves out although it may cost context: said on the row, never silent."""
    if subject_kind != "plugin":
        return []
    out = []
    if target == "claude_code" and os.path.isfile(Path(subject) / "CLAUDE.md"):
        out.append("CLAUDE.md, which Claude Code does not load from a plugin")
    if mcp_list(Path(subject), target, manifest):
        out.append(MCP_TOOLS)
    read = {f for where in _folders(target).values() for f in where["folders"]}
    out.extend(
        f"{d}/, which {target} is not documented to load"
        for d in ("skills", "commands", "agents", "rules")
        if d not in read
        and (own := inside(Path(subject), d)) is not None  # what a link leads to is not its own
        and own.is_dir()
        and holds_something(own)
    )
    if target == "claude_code":
        given = manifest.get("monitors") if isinstance(manifest, dict) else None
        if given or file_inside(Path(subject), "monitors/monitors.json"):
            out.append("what the plugin's monitors print, which reaches the session")
        out.extend(
            f"{name}, which this plugin forces on, so it is in every session"
            for name in _forced_styles(Path(subject))
        )
        if away := _within_the_marketplace(
            Path(subject), out_of_reach(Path(subject), target, manifest)
        ):
            out.append(f"what {named(away)} leads to, outside the plugin; Claude Code may read it")
    return out


def _within_the_marketplace(plugin: Path, away: list[str]) -> list[str]:
    """Of the links out of the plugin, those that stay in the marketplace that holds it, as one to
    a sibling plugin's skill does: an installed plugin gets what they lead to."""
    own = plugin.resolve()
    listing = ".claude-plugin/marketplace.json"
    root = next((d for d in [own, *own.parents][:5] if os.path.isfile(d / listing)), None)
    if root is None:
        return []
    return [n for n in away if inside(root, os.path.relpath((own / n).resolve(), root))]


def _forced_styles(root: Path) -> list[str]:
    """The output styles of the default folder that say `force-for-plugin: true`."""
    folder = inside(root, "output-styles")
    if folder is None or not folder.is_dir():
        return []
    return [
        f"output-styles/{p.name}"
        for p in sorted(folder.glob("*.md"))
        if file_inside(root, f"output-styles/{p.name}")
        and field_text(read_fields(_text_of(p), "claude_code")[0], "force-for-plugin").lower()
        in _YES
    ]


def field_text(meta: dict[str, Any], name: str) -> str:
    """A frontmatter field as text; empty for a list or mapping, which is not a description."""
    value = meta.get(name)
    return str(value) if isinstance(value, (str, int, float)) else ""


def read_fields(text: str, target: str) -> tuple[dict[str, Any], str]:
    """A part's frontmatter as this client reads it, or no fields when it reads none.

    Claude Code drops every field of a block it can't read; see `claude_split`.
    """
    try:
        if target == "claude_code":
            return claude_split(text)
        return split(text)
    except TooMuchError as exc:
        return exc.kept, split_loosely(text)[1]
    except FrontmatterError:
        return {}, text


@dataclass(frozen=True)
class Listing:
    """How the parts of an artifact are listed: as the agent does, or as this tool did until 0.5."""

    #: The plugin they belong to, whose name the agent puts before each; None outside of one.
    plugin: str | None = None
    #: False counts the name and the description alone, for a row that was made that way.
    as_written: bool = True


def plugin_name(manifest: Any) -> str | None:
    """The name the manifest gives. A folder's name would make the count depend on the checkout."""
    name = manifest.get("name") if isinstance(manifest, dict) else None
    return name[:_SHOWN] if isinstance(name, str) and name else None


def split_text(
    kind: str, text: str, target: str, path: str = "", listing: Listing | None = None
) -> tuple[str, str]:
    """(in the context from the start, loaded only when the part is used).

    `path` is the part's own in the plugin: an agent lists one that gives no name by that of its
    folder, or of its file.
    """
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
    return _listed(kind, meta, target, path, listing or Listing()), body


def list_form(target: str) -> dict[str, Any]:
    """What is known of the way this agent writes its list of skills and agents."""
    return facts("context").get(target, {}).get("list") or {}


def _listed(kind: str, meta: dict[str, Any], target: str, path: str, listing: Listing) -> str:
    form = list_form(target) if listing.as_written and kind in LISTED else {}
    line = form.get("line")
    name, *described = (field_text(meta, f) for f in _LISTED_FIELDS)
    unnamed_too = line or (target == "claude_code" and kind in (SKILL, COMMAND))
    if not name and path and unnamed_too:
        name = Path(path).parent.name if kind == SKILL else Path(path).stem
    most = facts("rules").get(target, {}).get("skill_listing_max_chars")
    said = form.get("joined_by", "\n").join(filter(None, described))
    said = said[: None if kind == AGENT else most]
    if "most" in form and len(said) > form["most"]:
        said = said[: form["most"] - len(form["cut"])] + form["cut"]
    if not line:
        return "\n".join(filter(None, (name, said)))
    full = f"{listing.plugin}:{name}" if listing.plugin else name
    out = line.format(name=full, description=said)
    if kind == AGENT and form["tools"]:
        tools = meta.get("tools")
        named = ", ".join(map(str, tools)) if isinstance(tools, list) else field_text(meta, "tools")
        out += form["tools"].format(tools=named or form["all_tools"])
    return out


def is_always_whole(kind: str, start: str) -> bool:
    """Whether all of this part's text stands in every session: instructions, and some rules."""
    if kind != RULE:
        return kind == TEXT
    meta, _ = split_loosely(start)
    return meta.get("alwaysApply") is True or not meta


def runs_apart(kind: str, text: str, target: str) -> bool:
    """Whether using this part starts an agent with a context of its own."""
    if kind == AGENT:
        return True
    if target != "claude_code" or kind not in (SKILL, COMMAND):
        return False
    return field_text(read_fields(text, target)[0], "context").strip().lower() == "fork"
