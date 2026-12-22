"""Read the `---` YAML block at the top of a Markdown file."""

from __future__ import annotations

import re
from typing import Any

import yaml

_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", re.DOTALL)


class FrontmatterError(ValueError):
    """The block is absent, is not YAML, or is not a mapping."""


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


_Loader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in rs if tag != "tag:yaml.org,2002:bool"]
    for ch, rs in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def split(text: str) -> tuple[dict[str, Any], str]:
    """The block between the first two `---` lines as a mapping, and the text after it."""
    match = _FRONTMATTER.match(text)
    if not match:
        raise FrontmatterError("missing '---' frontmatter block")
    try:
        meta = yaml.load(match.group(1), Loader=_Loader)  # noqa: S506 (SafeLoader subclass)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        # +2: the mark counts from 0, and the block starts under its `---` line.
        where = f"line {mark.line + 2}: " if mark else ""
        detail = getattr(exc, "problem", None) or exc
        raise FrontmatterError(f"malformed frontmatter: {where}{detail}") from exc
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise FrontmatterError("frontmatter must be a YAML mapping")
    return meta, match.group(2)
