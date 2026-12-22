"""The night-horizon look of the cover and the social card, as on code-manifest's cover and reports.

Its colours and sky are `palette.py`'s and `sky.py`'s; what is here is the type, the pills and the
mark. Standard library only.
"""

from __future__ import annotations

import palette as p
from sky import sky

esc = p.esc
INK, GOLD, SOFT = p.GROUND, p.GOLD, p.SOFT
MUTED = "#475777"  # on the white card
#: tone -> (fill, text) on the night sky, and on the white card
ON_NIGHT = {
    "good": (p.GOOD["fill"], p.GOOD["text"]),
    "warn": (p.PARTLY["fill"], p.PARTLY["text"]),
    "bad": (p.BAD["fill"], p.BAD["text"]),
    "unsure": (p.UNSURE["fill"], p.UNSURE["text"]),
}
ON_CARD = {
    "good": ("#e6f5ee", "#1e654b"),
    "bad": ("#fbeaea", "#923a34"),
    "plain": ("#eef2fa", "#2b4a80"),
}
W = 1280
#: The plug of the report page: a plugin, in the two strokes every size can show.
_PLUG = "M10 2v7m12-7v7M5 9h22v5a11 11 0 0 1-22 0Z M16 25v5"


def text(  # noqa: PLR0913 -- one line of type, and everything that can differ about it
    x: float,
    y: float,
    words: str,
    size: float,
    fill: str,
    *,
    bold: bool = False,
    mono: bool = False,
    middle: bool = False,
    spacing: float = 0,
) -> str:
    font = f'class="{"mono" if mono else "sans"}" font-size="{size:g}"'
    font += ' font-weight="700"' * bold + ' text-anchor="middle"' * middle
    font += f' letter-spacing="{spacing:g}"' if spacing else ""
    return f'  <text x="{x:g}" y="{y:g}" {font} fill="{fill}">{esc(words)}</text>\n'


def box(  # noqa: PLR0913, PLR0917 -- where, how big, what colour, how round
    x: float, y: float, w: float, h: float, fill: str, rx: float
) -> str:
    return f'  <rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" fill="{fill}"/>\n'


def pill(x: float, y: float, w: float, words: str, tone: tuple[str, str]) -> str:
    """A label with its word in it, so its colour is never the only thing that tells."""
    fill, ink = tone
    return box(x, y, w, 34, fill, 17) + text(
        x + w / 2, y + 23, words, 16, ink, bold=True, middle=True
    )


def mark(x: float, y: float, size: float) -> str:
    inner = size * 0.6
    at = f"translate({x + (size - inner) / 2:g} {y + (size - inner) / 2:g}) scale({inner / 32:g})"
    return (
        f'  <rect x="{x:g}" y="{y:g}" width="{size:g}" height="{size:g}" rx="{size / 3.8:g}" '
        'fill="#0d1626" stroke="#8a7440" stroke-width="1.2"/>\n'
        f'  <path transform="{at}" d="{_PLUG}" fill="none" stroke="#e6c374" stroke-width="2.8" '
        'stroke-linecap="round" stroke-linejoin="round"/>\n'
    )


def page(height: int, title: str, desc: str, body: str) -> str:
    """An accessible root with the sky of the covers, and `body` in front of it."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" '
        f'viewBox="0 0 {W} {height}" role="img" aria-labelledby="t d">\n'
        f'  <title id="t">{esc(title)}</title>\n  <desc id="d">{esc(desc)}</desc>\n'
        '  <style>.sans{font-family:Arial,"Helvetica Neue",Helvetica,sans-serif}'
        ".mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}</style>\n"
        f"{sky(W, height)}{body}</svg>\n"
    )
