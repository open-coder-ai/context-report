"""The table of the context survey says what its numbers say."""

from __future__ import annotations

import json
import runpy
from pathlib import Path

SURVEY = Path(__file__).parents[1] / "paper" / "measurements" / "context-survey"
MADE = runpy.run_path(str(SURVEY / "summarize.py"))
RESULTS = json.loads((SURVEY / "results.json").read_text("utf-8"))


def test_the_page_has_the_table_and_the_numbers_of_the_results() -> None:
    page = (SURVEY / "README.md").read_text("utf-8")
    assert MADE["table"](RESULTS) in page
    plugins = RESULTS["plugins"]
    text = [p for p in plugins if MADE["has_text"](p)]
    half, most, _ = MADE["of"]([round(p["alwaysOn"] * 150 / p["percent"]) for p in text])
    said = f"Of {len(text)} published plugins with text in them, half add at most {half:,} tokens"
    readme = (SURVEY.parents[2] / "README.md").read_text("utf-8")
    for where in (page, readme):
        flat = " ".join(where.split())
        assert said in flat
        assert f"9 in 10 at most {most:,}." in flat
    servers = sum(p["mcp"] for p in plugins)
    assert f"{servers} of the {len(plugins)} plugins bring one" in page
    assert f"{len(plugins) - len(text)} plugins have no text at all" in page
    assert f"{sum(p['hooks'] > 0 for p in plugins)} plugins have some" in page


def test_how_the_three_numbers_are_found() -> None:
    assert MADE["of"](list(range(10, 0, -1))) == (5, 9, 10)
    assert MADE["of"]([7]) == (7, 7, 7)
