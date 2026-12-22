"""Where a plugin's hooks are run: a copy of the plugin, with the variables its client would set."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from context_report.produce.discover import layout, plugin_root_env
from context_report.produce.paths import GIT


@dataclass(frozen=True)
class Workdir:
    """A copy of the plugin, and the folders its client gives it for data and for the project."""

    plugin: Path
    #: The client's own variables, pointing into this copy.
    variables: dict[str, str]
    #: The same variables as a report may hold them: this machine's folders are nobody's business.
    recorded: dict[str, str]


def _not_copied(folder: str, names: list[str]) -> list[str]:
    """`.git`, and what is neither a file, a folder nor a link: a pipe or a socket."""
    kept = {n for n in names if (p := Path(folder, n)).is_symlink() or p.is_file() or p.is_dir()}
    return [n for n in names if n == GIT or n not in kept]


@contextmanager
def workdir(plugin: Path, target: str) -> Iterator[Workdir]:
    """A throwaway copy, so a hook that writes beside itself does not change the real plugin."""
    info = layout(target) or {}
    with tempfile.TemporaryDirectory(prefix="context-report-") as tmp:
        copy = Path(tmp) / "plugin"  # not its own name: a space there is not the plugin's fault
        shutil.copytree(plugin, copy, symlinks=True, ignore=_not_copied)
        roots = plugin_root_env(target, copy)
        variables, recorded = dict(roots), dict.fromkeys(roots, "<subject>")
        for name in ("data", "project"):
            folder = Path(tmp) / name
            folder.mkdir()
            for var in info.get(f"{name}_vars", ()):
                variables[var], recorded[var] = str(folder), f"<{name}>"
        yield Workdir(copy, variables, recorded)
