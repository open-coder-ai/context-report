"""On Windows the tool starts no hook, so a test that gets to starting one is skipped there."""

from __future__ import annotations

import os

import pytest

from context_report.produce import start


@pytest.fixture(autouse=True)
def _no_hooks_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name == "nt":
        monkeypatch.setattr(
            start, "NotOnWindowsError", lambda: pytest.skip("starts a hook, not supported here")
        )
