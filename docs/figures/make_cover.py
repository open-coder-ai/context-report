"""The README's cover. The example on it is what `check --run` says of `example_plugin.py`.

Run from this directory: `python make_cover.py`, with `context-report` installed.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import horizon as h
from example_plugin import write

from context_report import check

HEADLINE = ("Does your plugin", "really run?")
SAYS = (
    "Linters say a plugin looks right. context-report",
    "starts its hooks and tells you if they run.",
)
HOOK_MARKS = (("Ran", "good", 72), ("Failed", "bad", 92), ("Broken", "bad", 98))
UNKNOWN = ("Can't tell", "unsure", 118)
AGENTS = "For Claude Code, Codex, Copilot and Cursor plugins"


def _example() -> tuple[str, str, str]:
    """(what is wrong, how to fix it, the file) of the hook that starts and then crashes."""
    with tempfile.TemporaryDirectory() as folder:
        found = check(write(Path(folder)), target="claude_code", run=True).findings
    crash = next(f for f in found if "ModuleNotFoundError" in f.message)
    return crash.message.replace("`", ""), crash.path, "Stop hook 1"


def main() -> None:
    message, file, hook = _example()
    label, _, reason = message.partition(": it started, then ended with ")
    assert label == f"{hook} failed", message
    code, _, error = reason.partition(": ModuleNotFoundError: ")
    x = 64
    body = h.mark(x, 44, 38) + h.text(
        114, 70, "context-report", 23, "#fff", bold=True, spacing=-0.5
    )
    body += h.text(x, 122, AGENTS, 15, h.GOLD, mono=True)
    for i, line in enumerate(HEADLINE):
        fill = h.GOLD if i else "#fff"
        body += h.text(x, 180 + 58 * i, line, 54, fill, bold=True, spacing=-1.6)
    for i, line in enumerate(SAYS):
        body += h.text(x, 273 + 24 * i, line, 18, h.SOFT)
    at = x
    for word, tone, width in (*HOOK_MARKS, UNKNOWN):
        body += h.pill(at, 322, width, word, h.ON_NIGHT[tone])
        at += width + 12

    left, inner, pane = 764, 790, 400
    body += h.box(left, 44, 452, 336, "#fff", 19)
    body += h.pill(inner, 66, 84, "Failed", h.ON_CARD["bad"])
    body += h.text(inner, 131, hook, 26, h.INK, bold=True, spacing=-0.5)
    tops = {"READING IT": ("good", 148, ["The script is there and can be run."])}
    tops["RUNNING IT"] = ("bad", 230, [f"It ended with {code}:", error])
    for title, (tone, top, lines) in tops.items():
        fill, ink = h.ON_CARD[tone]
        body += h.box(inner, top, pane, 44 + 24 * len(lines), fill, 14)
        body += h.text(inner + 18, top + 26, title, 13, ink, bold=True, spacing=1)
        for i, line in enumerate(lines):
            body += h.text(inner + 18, top + 51 + 23 * i, line, 16, h.INK)
    body += h.text(inner, 357, "Found in", 15, h.MUTED)
    fill, ink = h.ON_CARD["plain"]
    body += h.box(inner + 68, 340, 152, 25, fill, 6)
    body += h.text(inner + 144, 357.5, file, 14, ink, mono=True, middle=True)

    desc = (
        f"Cover for context-report. Headline: {' '.join(HEADLINE)} {' '.join(SAYS)} "
        "Four labels for a hook: Ran, Failed, Broken and Can't tell. "
        f"An example: reading {hook} finds its script; running it shows that it ended with {code}: "
        f"{error}."
    )
    svg = h.page(440, f"context-report: {' '.join(HEADLINE)}", desc, body)
    Path(__file__).with_name("cover.svg").write_text(svg, encoding="utf-8")
    print("wrote cover.svg")


if __name__ == "__main__":
    main()
