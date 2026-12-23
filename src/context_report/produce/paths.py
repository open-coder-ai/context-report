"""Paths named by an untrusted plugin: resolved without raising, and never followed out of it."""

from __future__ import annotations

import os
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


def there_in_any_case(root: Path, name: str) -> bool:
    """`file_inside` as Windows sees it, where `Run.ps1` and `run.ps1` are one file."""
    found = Path()
    for part in Path(name).parts:
        folder = inside(root, found)
        if folder is None or not folder.is_dir():
            return False
        same = (e.name for e in folder.iterdir() if e.name.lower() == part.lower())
        found /= part if (folder / part).exists() else next(same, part)
    return file_inside(root, found) is not None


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


def links_leaving(root: Path) -> list[str]:
    """Every link in the tree, `.git` apart, that leads to somewhere nothing may be read."""
    names = (e.relative_to(root) for e in Path(root).rglob("*") if e.is_symlink())
    return sorted(n.as_posix() for n in names if n.parts[:1] != (GIT,) and inside(root, n) is None)
