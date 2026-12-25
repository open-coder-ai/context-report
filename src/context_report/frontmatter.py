"""Read the `---` YAML block at the top of a Markdown file."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import yaml

_FRONTMATTER = re.compile(
    r"\A\ufeff?---[ \t]*\r?\n(?:(.*?)\r?\n)??---[ \t]*(?:\r?\n(.*))?\Z", re.DOTALL
)
_SIMPLE_FIELD = re.compile(r"^([A-Za-z_][\w-]*):(.*)$", re.MULTILINE)
#: Longer than any real block; reading YAML takes long.
_MAX_LENGTH = 20_000
#: Deeper brackets than any real block has; a fixed limit, so every Python version agrees.
_MAX_DEPTH = 100
#: More than any block holds, unless it repeats itself through YAML's aliases, which can stand for
#: billions: each value counts one, and each letter of a text one.
_MOST_HELD = 100_000
#: What PyYAML lets through on hostile input: a bad date or number, an unknown tag's constructor,
#: nesting deeper than the interpreter's stack.
_YAML_FAILURES = (
    yaml.YAMLError,
    ValueError,
    LookupError,
    AttributeError,
    TypeError,
    ArithmeticError,
    RecursionError,
)


class FrontmatterError(ValueError):
    """The block is absent, is not YAML, or is not a mapping."""


#: More digits than any number in a real block; Python can't even write one of thousands.
_MOST_DIGITS = 100


class UnreadableError(FrontmatterError):
    """There is a block, and its client can't read it."""


class TooMuchError(FrontmatterError):
    """The block's aliases make it too much to read. `kept` are the fields that are not."""

    def __init__(self, kept: dict[str, Any]) -> None:
        super().__init__("malformed frontmatter: its aliases make it too much to read")
        self.kept = kept


class _Loader(yaml.SafeLoader):
    """SafeLoader without YAML 1.1 surprises: `no`/`yes`/`on`/`off`/`y`/`n` stay text, and mapping
    keys stay the text written (so a key `no` or `null` is not False or None)."""

    def construct_mapping(self, node, deep=False):  # noqa: FBT002
        node.value = [
            (
                (yaml.ScalarNode("tag:yaml.org,2002:str", k.value), v)
                if isinstance(k, yaml.ScalarNode)
                else (k, v)
            )
            for k, v in node.value
        ]
        return super().construct_mapping(node, deep)

    def construct_yaml_int(self, node):
        value = super().construct_yaml_int(node)
        if abs(value) >= 10**_MOST_DIGITS:
            raise ValueError("a number too long to read")
        return value


_Loader.add_constructor("tag:yaml.org,2002:int", _Loader.construct_yaml_int)
_Loader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in rs if tag != "tag:yaml.org,2002:bool"]
    for ch, rs in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def _depth(block: str) -> int:
    depth = deepest = 0
    for mark in re.finditer(r"[\[\]{}]", block):
        depth = depth + 1 if mark.group() in "[{" else max(0, depth - 1)
        deepest = max(deepest, depth)
    return deepest


def _measure(value: Any, seen: dict[int, tuple[int, int]]) -> tuple[int, int]:
    """(size, height) of a value with every alias written out. Each part is measured once, and one
    that holds itself, or too much, is as large as anything can be."""
    if isinstance(value, (str, bytes)):
        return 1 + len(value), 0
    if not isinstance(value, (dict, list, tuple, set)):
        return 1, 0
    if id(value) in seen:
        return seen[id(value)]
    seen[id(value)] = too_much = (_MOST_HELD + 1, _MAX_DEPTH + 1)
    inner = [*value.keys(), *value.values()] if isinstance(value, dict) else value
    size, height = 1, 0
    for part in inner:
        more, below = _measure(part, seen)
        size, height = size + more, max(height, below + 1)
        if size > _MOST_HELD or height > _MAX_DEPTH:
            return too_much
    seen[id(value)] = size, height
    return size, height


def _within(meta: dict[str, Any]) -> dict[str, Any]:
    """The fields that, with every alias written out, fit in what one block may hold together."""
    kept, room, seen = {}, _MOST_HELD, {}
    for name, value in meta.items():
        size, _ = _measure(value, seen)
        if size <= room:
            kept[name], room = value, room - size
    return kept


@lru_cache(maxsize=1024)
def _mapping(block: str) -> tuple[dict[str, Any], bool]:
    """The block's fields that are not too much, and whether that is all of them. Remembered, as
    several parts of a check read the same file: not to be changed by who gets it."""
    try:
        meta = yaml.load(block, Loader=_Loader)  # noqa: S506 (SafeLoader subclass)
    except _YAML_FAILURES as exc:
        mark = getattr(exc, "problem_mark", None)
        # +2: the mark counts from 0, and the block starts under its `---` line.
        where = f"line {mark.line + 2}: " if mark else ""
        detail = getattr(exc, "problem", None) or type(exc).__name__
        raise FrontmatterError(f"malformed frontmatter: {where}{detail}") from exc
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise FrontmatterError("frontmatter must be a YAML mapping")
    kept = _within(meta)
    return kept, len(kept) == len(meta)


def split(text: str) -> tuple[dict[str, Any], str]:
    """The block between the first two `---` lines as a mapping, and the text after it."""
    match = _FRONTMATTER.match(text)
    if not match:
        raise FrontmatterError("missing '---' frontmatter block")
    block = match.group(1) or ""
    if len(block) > _MAX_LENGTH:
        raise FrontmatterError("malformed frontmatter: longer than 20,000 characters")
    if _depth(block) > _MAX_DEPTH:
        raise FrontmatterError("malformed frontmatter: brackets too deep to read")
    meta, whole = _mapping(block)
    if not whole:
        raise TooMuchError(meta)
    return meta, match.group(2) or ""


_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U0{3}([0-9a-fA-F]{5}))")


def _node_has(node: yaml.Node | None, name: str, seen: set[int]) -> bool:
    if not isinstance(node, yaml.MappingNode) or id(node) in seen:
        return False
    seen.add(id(node))
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode):
            continue
        merged = value.value if isinstance(value, yaml.SequenceNode) else [value]
        if key.value == name or (
            key.value == "<<" and any(_node_has(m, name, seen) for m in merged)
        ):
            return True
    return False


def may_have_field(text: str, name: str) -> bool:
    """Whether another reader could find this field in a block that `split` did not read in full.

    YAML can write one name in many ways, so its own parser says which fields there are. Only where
    that fails too is the text searched.
    """
    match = _FRONTMATTER.match(text)
    block = (match.group(1) if match else None) or ""
    if len(block) > _MAX_LENGTH or _depth(block) > _MAX_DEPTH:
        return True
    try:
        return _node_has(yaml.compose(block, Loader=yaml.SafeLoader), name, set())
    except _YAML_FAILURES:
        plain = _ESCAPE.sub(lambda m: chr(int(m[1] or m[2] or m[3], 16)), block)
        first = next((ln for ln in plain.splitlines() if ln.strip() and ln.lstrip()[0] != "#"), "")
        outermost = len(first) - len(first.lstrip())  # a field of a field is not the block's own
        start = rf"^[ \t]{{0,{outermost}}}"
        if first.lstrip().startswith("{"):
            start = r"(?:^|[{,])[ \t]*"
        key = rf"(?:\?[ \t]+)?(?:[!&]\S*[ \t]+)*[\"']?{re.escape(name)}[\"']?[ \t]*(?::|$)"
        return bool(re.search(start + key, plain, re.MULTILINE))


class _ClaudeLoader(_Loader):
    """Dates and numbers stay the text written: none is a bad one, as YAML 1.1 would have it."""


_AS_WRITTEN = tuple(f"tag:yaml.org,2002:{t}" for t in ("timestamp", "int", "float"))
_ClaudeLoader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in rs if tag not in _AS_WRITTEN]
    for ch, rs in _Loader.yaml_implicit_resolvers.items()
}

_LINE = re.compile(r"^([A-Za-z_-]+):[ \t]+(.+?)\r?$", re.MULTILINE)
_NEEDS_QUOTES = re.compile(r"[{}\[\]*&#!|>%@`]|: ")
#: A tab where YAML 1.1 refuses one and Claude Code takes it: before a line, or after its key.
_TABS = re.compile(r"^(?:[ \t]*\t|[A-Za-z_-]+:\t[ \t]*)", re.MULTILINE)


def _quoted(line: re.Match[str]) -> str:
    key, value = line[1], line[2]
    wrapped = len(value) > 1 and value[0] == value[-1] and value[0] in "\"'"
    if wrapped or not _NEEDS_QUOTES.search(value):
        return line[0]
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'{key}: "{escaped}"'


@lru_cache(maxsize=1024)
def _as_claude(block: str) -> dict[str, Any] | None:
    """The fields as Claude Code gets them, None when it gets none.

    Seen with `claude plugin validate` 2.1.358 (tests/fixtures/claude-frontmatter.json): a block
    that is not YAML is read once more, with the values that hold YAML's marks put in quotes. When
    that fails too, every field is dropped.
    """
    spaced = _TABS.sub(lambda m: m[0].replace("\t", "  "), block)
    for attempt in (spaced, _LINE.sub(_quoted, spaced)):
        try:
            meta = yaml.load(attempt, Loader=_ClaudeLoader)  # noqa: S506 (SafeLoader subclass)
        except _YAML_FAILURES:
            continue
        return meta if isinstance(meta, dict) else {}
    return None


def claude_split(text: str) -> tuple[dict[str, Any], str]:
    """`split` as Claude Code reads it; UnreadableError for a block it drops."""
    match = _FRONTMATTER.match(text)
    if not match:
        raise FrontmatterError("missing '---' frontmatter block")
    block = match.group(1) or ""
    if len(block) > _MAX_LENGTH or _depth(block) > _MAX_DEPTH:
        return split(text)  # raises, and says which of the two
    meta = _as_claude(block)
    if meta is None:
        try:
            split(text)
        except FrontmatterError as exc:
            raise UnreadableError(str(exc)) from exc
        raise UnreadableError("malformed frontmatter")
    kept = _within(meta)
    if len(kept) != len(meta):
        raise TooMuchError(kept)
    return meta, match.group(2) or ""


def split_loosely(text: str) -> tuple[dict[str, Any], str]:
    """`split`, but when the block is not valid YAML its simple `key: value` lines still count.

    Cursor's own rules say `globs: *.ts`, which YAML reads as a broken alias.
    """
    try:
        return split(text)
    except TooMuchError as exc:
        match = _FRONTMATTER.match(text)
        return exc.kept, (match and match.group(2)) or ""
    except FrontmatterError:
        match = _FRONTMATTER.match(text)
        if not match or not match.group(1):
            return {}, text
        words = {"true": True, "false": False}
        fields = ((k, v.strip()) for k, v in _SIMPLE_FIELD.findall(match.group(1)))
        meta = {k: words.get(v, v) for k, v in fields}
        return meta, match.group(2) or ""
