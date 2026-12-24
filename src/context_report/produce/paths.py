"""Paths named by an untrusted plugin: resolved without raising, and never followed out of it."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

GIT = ".git"  #: the repository's own data: not installed with a plugin, not covered by its digest
#: Larger than any text an agent reads. Without a limit one file could fill the memory.
MAX_BYTES = 10_000_000
TOO_LARGE = "is larger than 10 MB, so it was not read"


def _locate(root: Path, name: str | Path) -> tuple[Path | None, str | None]:
    """Where `name` leads with every link followed, or why nothing may be read there."""
    try:
        base = Path(root).resolve()
        path = (Path(root) / name).resolve()
        path.exists()  # raises for a name the system cannot hold
        loop = path.is_symlink()  # following every link still ended at one
    except RuntimeError:  # how Python before 3.13 reports a loop
        return None, "is a link that leads back to itself"
    except (OSError, ValueError):
        return None, "is not a path the system can use"
    if loop:
        return None, "is a link that leads back to itself"
    if not path.is_relative_to(base):
        return None, "is outside the plugin"
    if path.relative_to(base).parts[:1] == (GIT,):
        return None, "is in .git, which is not part of the plugin"
    return path, None


def inside(root: Path, name: str | Path) -> Path | None:
    """`name` under `root` with every link followed, or None if nothing may be read there."""
    return _locate(root, name)[0]


def why_not(root: Path, name: str | Path) -> str:
    """What is wrong with a name `file_inside` refused, as the end of a sentence about it."""
    path, why = _locate(root, name)
    if why:
        return why
    gone = path is None or not holds_something(path)
    return "does not exist" if gone else "is a folder, not a file"


def file_inside(root: Path, name: str | Path) -> Path | None:
    """The same as `inside`, for a file that is there."""
    path = inside(root, name)
    return path if path is not None and path.is_file() else None


def _below(root: Path) -> Iterator[tuple[str, Path]]:
    """Everything in the tree, by the path that opens it and by its name in `root`.

    By `os`, whose questions of a path never raise: a hostile tree may be too deep for any path.
    """
    for folder, folders, names in os.walk(root):
        for name in (*folders, *names):
            whole = os.path.join(folder, name)
            yield whole, Path(os.path.relpath(whole, root))


def files_below(folder: Path) -> Iterator[Path]:
    """Every name in this folder that is no folder, a broken link too; no link is followed.

    `Path.rglob` would do, but before Python 3.13 it raises for a name the system cannot hold.
    """
    return (Path(here) / n for here, _, names in os.walk(folder) for n in names)


def files_in_lower_case(root: Path) -> set[str]:
    """Every file of the plugin as Windows compares names, where `Run.ps1` is also `run.ps1`."""
    names = (n for whole, n in _below(root) if os.path.isfile(whole))
    return {n.as_posix().lower() for n in names if inside(root, n) is not None}


def holds_something(path: Path) -> bool:
    """Whether this is a file, or a folder with a file somewhere in it.

    An empty folder counts as absent: git does not keep one and the digest does not see it, so the
    same report would otherwise hold here and not in a clone.
    """
    if not path.is_dir():
        return path.exists()
    # A link to a folder is listed as a folder, and is something all the same.
    return any(
        names or any(Path(folder, f).is_symlink() for f in folders)
        for folder, folders, names in os.walk(path)
    )


def too_large(path: Path) -> bool:
    return path.stat().st_size > MAX_BYTES


def links(root: Path) -> list[Path]:
    """Every link in the tree, `.git` apart, by its name in `root`."""
    names = (n for whole, n in _below(root) if os.path.islink(whole))
    return [n for n in names if n.parts[:1] != (GIT,)]


def links_leaving(root: Path) -> list[str]:
    """Every link in the tree, `.git` apart, that leads to somewhere nothing may be read."""
    return sorted(n.as_posix() for n in links(root) if inside(root, n) is None)
