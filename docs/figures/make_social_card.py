"""The picture GitHub and chat apps show for a link to this repository: name, one line, one number.

Run from this directory: `python make_social_card.py`. It writes `social-card.svg`; the PNG that is
uploaded in the repository's settings is that file opened in a browser at 1280 by 640.
"""

from __future__ import annotations

import json
from pathlib import Path

import horizon as h

SAMPLE = Path(__file__).resolve().parents[2] / "paper" / "measurements" / "catalog-sample"
ORDER = SAMPLE.parents[1] / "figures" / "data" / "catalog_plugin_order.json"
HEADLINE = ("Does your plugin", "really run?")
LINE = "Finds what is broken in an agent plugin, and tells you the fix."


def _number() -> str:
    """How many of the paper's public plugins have hooks that never run, from their reports."""
    failed = 0
    plugins = json.loads(ORDER.read_text(encoding="utf-8"))
    for p in plugins:
        report = SAMPLE / p["marketplace"] / f"{p['plugin']}.json"
        rows = json.loads(report.read_text(encoding="utf-8"))["predicate"]["attributes"]
        failed += any(r["attribute"] == "reachability" and r["result"] == "FAILED" for r in rows)
    return f"{failed} of {len(plugins)} public plugins we measured had hooks that never run"


def main() -> None:
    number = _number()
    x = 96
    body = h.mark(x, 92, 64) + h.text(180, 137, "context-report", 40, "#fff", bold=True, spacing=-1)
    for i, line in enumerate(HEADLINE):
        body += h.text(x, 268 + 92 * i, line, 88, h.GOLD if i else "#fff", bold=True, spacing=-2.6)
    body += h.text(x, 432, LINE, 30, h.SOFT)
    body += h.text(x, 490, number, 26, h.GOLD, mono=True)
    svg = h.page(640, "context-report", f"context-report. {' '.join(HEADLINE)} {number}.", body)
    Path(__file__).with_name("social-card.svg").write_text(svg, encoding="utf-8")
    print("wrote social-card.svg:", number)


if __name__ == "__main__":
    main()
