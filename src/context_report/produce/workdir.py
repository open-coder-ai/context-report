"""Where a plugin's hooks are run: a copy of the plugin, with the variables its client would set."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from context_report.produce.discover import Hook, layout, plugin_root_env
from context_report.produce.paths import GIT

# A Python hook that imports a sibling module makes CPython write __pycache__ into the plugin on
# first run, which changes the subject digest mid-measurement (seen on agentforce-adlc). The
# client does not set this, so it is recorded on every row that ran under it.
NO_BYTECODE = {"PYTHONDONTWRITEBYTECODE": "1"}

#: What a CI runner hands to its own steps: files that change later steps, and its tokens. A hook
#: does not see them unless they are given with --env. This keeps an honest hook from tripping over
#: them; it does not hold back one that goes looking.
RUNNER_VARIABLES = (
    "GITHUB_ENV",
    "GITHUB_PATH",
    "GITHUB_OUTPUT",
    "GITHUB_STEP_SUMMARY",
    "GITHUB_STATE",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "ACTIONS_RUNTIME_TOKEN",
    "ACTIONS_RUNTIME_URL",
    "ACTIONS_RESULTS_URL",
    "ACTIONS_CACHE_URL",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "ACTIONS_ID_TOKEN_REQUEST_URL",
)


@contextlib.contextmanager
def _with(env: dict[str, str], without: tuple[str, ...] = ()) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in {*env, *without}}
    for name in without:
        os.environ.pop(name, None)
    os.environ.update(env)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def scoped_environ(env: dict[str, str]) -> contextlib.AbstractContextManager[None]:
    """Set variables for the producers' subprocesses, then restore -- never leak between runs."""
    return _with({**NO_BYTECODE, **env}, RUNNER_VARIABLES)


def hook_environ(hook: Hook) -> contextlib.AbstractContextManager[None]:
    """The variables this one hook declares for itself, on top of those already set."""
    return _with({k: os.path.expandvars(v) for k, v in hook.env.items()})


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


@contextlib.contextmanager
def workdir(plugin: Path, target: str) -> Iterator[Workdir]:
    """A throwaway copy, so a hook that writes beside itself does not change the real plugin."""
    info = layout(target) or {}
    with tempfile.TemporaryDirectory(prefix="context-report-") as tmp:
        copy = Path(tmp) / "plugin"  # not its own name: a space there is not the plugin's fault
        shutil.copytree(plugin, copy, symlinks=True, ignore=_not_copied)
        copy.chmod(copy.stat().st_mode | 0o700)  # the plugin may be read-only, its copy not
        roots = plugin_root_env(target, copy)
        variables, recorded = dict(roots), dict.fromkeys(roots, "<subject>")
        for name in ("data", "project"):
            folder = Path(tmp) / name
            folder.mkdir()
            for var in info.get(f"{name}_vars", ()):
                variables[var], recorded[var] = str(folder), f"<{name}>"
        yield Workdir(copy, variables, recorded)
