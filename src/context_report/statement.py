"""Assemble rows into an in-toto Statement/v1, bind it to an artifact digest, validate it."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from context_report.produce.paths import GIT, files_below, links, links_leaving, why_not
from context_report.rows import PREDICATE_TYPE, STATEMENT_TYPE, Row
from context_report.schema_errors import format_errors

SUBJECT_KINDS = ("plugin", "instruction-file", "skill", "hook", "mcp-server", "subagent")


@dataclass(frozen=True)
class Target:
    """The agent the statement is about."""

    name: str
    client_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name}
        if self.client_version:
            d["annotations"] = {"clientVersion": self.client_version}
        return d


@dataclass(frozen=True)
class Producer:
    """Who ran the checks; the analogue of SLSA's builder.id."""

    id: str
    version: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"id": self.id}
        if self.version:
            d["version"] = dict(self.version)
        return d


def _refuse_links_leaving(root: Path) -> None:
    """Refuse a tree holding a link that resolves outside it.

    A linked directory is not walked by the digest but is read through by the producers, and a
    linked file is hashed by its target: either way a row could come from bytes the digest does
    not cover. Links that stay inside the tree point at bytes the digest already counts.
    """
    for name in links_leaving(root):
        raise ValueError(
            f"{name} cannot be covered by the digest: it {why_not(root, name)}. Replace the link "
            "with the file itself"
        )


def _is_git_data(relative: Path) -> bool:
    """The repository's own `.git`. One deeper in the tree is ordinary files, and is counted."""
    return relative.parts[:1] == (GIT,)


def _link_lines(root: Path) -> list[tuple[str, str]]:
    """(name, line) for each link in the tree: what it is called and what it points at.

    A linked folder is not walked, so without this a link to one more skill would change nothing.
    """
    lines = []
    for link in links(root):
        name, target = link.as_posix(), os.readlink(root / link).replace(os.sep, "/")
        if "\n" in target:
            raise ValueError(f"{name} is a link whose target holds a line break")
        lines.append((name, f"{name}\0-> {target}\n"))
    return lines


def digest_path(path: str | Path, *, with_links: bool = True) -> str:
    """sha256 of a file; for a directory, sha256 over `relpath\\0sha256(content)\\n` lines.

    Each link inside also gives `relpath\\0-> target\\n`; `with_links` False leaves those out,
    which is the digest of context-report 0.6.0 and earlier. The lines are sorted by the bytes of
    the path, as `LC_ALL=C sort` does, so that anyone with a shell can compute it. File
    permissions are not covered: archives and Windows do not keep them.
    """
    p = Path(path)
    if p.is_file():
        return hashlib.sha256(p.read_bytes()).hexdigest()
    if not p.is_dir():
        raise FileNotFoundError(path)
    _refuse_links_leaving(p)
    lines = []
    files = (x for x in files_below(p) if os.path.isfile(x) and not _is_git_data(x.relative_to(p)))
    named = {f.relative_to(p).as_posix(): f for f in files}
    for name, file in named.items():
        lines.append((name, f"{name}\0{hashlib.sha256(file.read_bytes()).hexdigest()}\n"))
    if with_links:
        lines.extend(_link_lines(p))
    lines.sort(key=lambda line: (os.fsencode(line[0]), os.fsencode(line[1])))
    return hashlib.sha256(os.fsencode("".join(line for _, line in lines))).hexdigest()


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def statement(  # noqa: PLR0913 -- keyword-only; the predicate's fields are the API
    *,
    subject_name: str,
    subject_sha256: str,
    subject_kind: str,
    target: Target,
    producer: Producer,
    rows: list[Row],
    subject_uri: str | None = None,
    started_on: str | None = None,
    finished_on: str | None = None,
    invocation_id: str | None = None,
    configuration: list[dict[str, Any]] | None = None,
    resolved_dependencies: list[dict[str, Any]] | None = None,
    byproducts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One statement per (subject digest, target agent)."""
    if subject_kind not in SUBJECT_KINDS:
        raise ValueError(f"subjectKind must be one of {SUBJECT_KINDS}, not {subject_kind!r}")
    if not rows:
        raise ValueError("a statement needs at least one row")
    subject: dict[str, Any] = {"name": subject_name, "digest": {"sha256": subject_sha256}}
    if subject_uri:
        subject["uri"] = subject_uri
    predicate: dict[str, Any] = {
        "subjectKind": subject_kind,
        "target": target.to_dict(),
        "producer": producer.to_dict(),
        "attributes": [r.to_dict() for r in rows],
    }
    metadata = {
        k: v
        for k, v in {
            "invocationId": invocation_id,
            "startedOn": started_on,
            "finishedOn": finished_on,
        }.items()
        if v
    }
    if metadata:
        predicate["metadata"] = metadata
    if configuration:
        predicate["configuration"] = configuration
    if resolved_dependencies:
        predicate["resolvedDependencies"] = resolved_dependencies
    if byproducts:
        predicate["byproducts"] = byproducts
    return {
        "_type": STATEMENT_TYPE,
        "subject": [subject],
        "predicateType": PREDICATE_TYPE,
        "predicate": predicate,
    }


def schema() -> dict[str, Any]:
    """The v0.1 schema shipped inside the package (kept byte-identical to spec/ by a test)."""
    blob = files("context_report.data").joinpath("attestation-v0.1.schema.json").read_text("utf-8")
    return json.loads(blob)


def validate(stmt: dict[str, Any]) -> list[str]:
    """Schema errors for a statement as `path: message` strings, empty when it conforms.

    Never raises on a bad instance. See `schema_errors.format_error` for the path convention,
    including the `(root)` marker used for a top-level error.
    """
    return [
        *format_errors(Draft202012Validator(schema()).iter_errors(stmt)),
        *(f"predicate/attributes: more than one `{a}` row" for a in _repeated(stmt)),
    ]


def _repeated(stmt: Any) -> list[str]:
    """Attributes with two rows: a reader would take one and never see that the other disagrees."""
    predicate = stmt.get("predicate") if isinstance(stmt, dict) else None
    rows = predicate.get("attributes") if isinstance(predicate, dict) else None
    names = (
        [r.get("attribute") for r in rows or () if isinstance(r, dict)]
        if isinstance(rows, list)
        else []
    )
    return [n for n, times in Counter(n for n in names if isinstance(n, str)).items() if times > 1]
