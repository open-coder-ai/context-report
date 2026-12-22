"""Paths named by an untrusted plugin: resolved without raising, and never followed out of it."""

from __future__ import annotations

from pathlib import Path


def inside(root: Path, name: str | Path) -> Path | None:
    """`name` under `root` with every link followed, or None if that is not a place inside it.

    None covers a path that leaves `root`, a link loop, a NUL and a name too long for the system.
    """
    try:
        base = Path(root).resolve()
        path = (Path(root) / name).resolve()
        path.exists()  # raises for a name the system cannot hold
    except (OSError, ValueError, RuntimeError):
        return None
    looping = path.is_symlink()  # following every link still ended at one
    return path if path.is_relative_to(base) and not looping else None


def file_inside(root: Path, name: str | Path) -> Path | None:
    """The same, for a file that is there."""
    path = inside(root, name)
    return path if path is not None and path.is_file() else None


def links_leaving(root: Path) -> list[str]:
    """Every link in the tree that points outside it or nowhere the system can follow."""
    return sorted(
        entry.relative_to(root).as_posix()
        for entry in Path(root).rglob("*")
        if entry.is_symlink() and inside(root, entry.relative_to(root)) is None
    )
