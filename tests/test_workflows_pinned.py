"""Every `uses:`, in the workflows and in action.yml, is pinned to a full commit SHA."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"
USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
SHA_RE = re.compile(r"^[^@]+@[0-9a-f]{40}$")


def _workflow_files() -> list[Path]:
    action = WORKFLOWS_DIR.parent.parent / "action.yml"
    return [action, *sorted(WORKFLOWS_DIR.glob("*.yml")), *sorted(WORKFLOWS_DIR.glob("*.yaml"))]


def test_workflows_directory_is_not_empty() -> None:
    assert _workflow_files(), f"no workflow files found under {WORKFLOWS_DIR}"


def test_every_uses_is_sha_pinned() -> None:
    offenders = []
    for path in _workflow_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = USES_RE.match(line)
            if not match:
                continue
            ref = match.group(1)
            if ref == "./":  # this repository's own action, at the commit being tested
                continue
            if not SHA_RE.match(ref):
                offenders.append(f"{path.relative_to(WORKFLOWS_DIR.parent.parent)}:{lineno}: {ref}")
    assert not offenders, "unpinned action reference(s):\n" + "\n".join(offenders)


def test_the_ci_packages_are_pinned_for_each_python() -> None:
    """Dependabot resolves for the oldest Python alone, which puts a pillow with known
    vulnerabilities on every newer one. Regenerate the file as its first lines say."""
    pins = (WORKFLOWS_DIR.parents[1] / "requirements" / "ci.txt").read_text(encoding="utf-8")
    versions = re.findall(r"^pillow==(\S+) ; python_full_version (<|>=) '3\.11'", pins, re.M)
    assert [sign for _, sign in versions] == ["<", ">="], versions
    assert versions[0][0] != versions[1][0]
