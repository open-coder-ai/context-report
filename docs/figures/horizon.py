"""The night-horizon look of the cover and the social card, as on code-manifest's cover and reports.

The charts in this folder use `palette.py` instead: there every colour is a claim, here none is.
Standard library only.
"""

from __future__ import annotations

from palette import esc

INK, MUTED, GOLD, SOFT, NIGHT = "#0d1626", "#475777", "#ffdf99", "#e3ebff", "#020417"
#: tone -> (fill, text) on the night sky, and on the white card
ON_NIGHT = {
    "good": ("#15352a", "#9fe3c4"),
    "warn": ("#3a2d17", "#f1cf9b"),
    "bad": ("#3d1f1d", "#f4b9b2"),
    "plain": ("#1d2944", "#d0dcf2"),
}
ON_CARD = {
    "good": ("#e6f5ee", "#1e654b"),
    "warn": ("#fff1d4", "#714300"),
    "bad": ("#fbeaea", "#923a34"),
    "plain": ("#eef2fa", "#2b4a80"),
}
W = 1280
_STARS = (
    (51, 54), (115, 121), (166, 23), (243, 94), (333, 38), (397, 132), (486, 12), (563, 74),
    (678, 29), (742, 108), (819, 45), (909, 138), (973, 19), (1050, 87), (1139, 32), (1216, 116),
    (26, 210), (614, 176), (717, 232), (1242, 214), (666, 300), (13, 316), (1254, 302),
)  # fmt: skip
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


def _radial(ident: str, at: tuple[float, float], size: tuple[float, float], stops: str) -> str:
    (cx, cy), (rx, ry) = at, size
    place = f"translate({cx:g} {cy:g}) scale({rx:g} {ry:g})"
    return (
        f'    <radialGradient id="{ident}" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="1" '
        f'gradientTransform="{place}">{stops}</radialGradient>\n'
    )


def _stop(offset: float, colour: str, opacity: float = 1) -> str:
    see_through = f' stop-opacity="{opacity:g}"' if opacity < 1 else ""
    return f'<stop offset="{offset:g}" stop-color="{colour}"{see_through}/>'


def page(height: int, title: str, desc: str, body: str) -> str:
    """An accessible root with the sky, the sun and the horizon, and `body` in front of them."""
    mid, ground = W / 2, height - 42
    night = _stop(0, "#2c4a84") + _stop(0.66, "#101c40") + _stop(1, NIGHT)
    sun = _stop(0.04, "#fff9db") + _stop(0.16, "#ffcd83") + _stop(0.4, "#b77150", 0.4)
    sun += _stop(0.78, "#b77150", 0)
    earth = _stop(0, "#fffbe6") + _stop(0.1, "#f4b568") + _stop(0.27, "#638fdc")
    earth += _stop(0.52, "#244276") + _stop(1, "#070f29")
    lower = height * 0.7
    stars = "".join(
        f'<circle cx="{x}" cy="{y * height / 440:g}" r="1" fill="{("#fff", "#b3ccff")[i % 2]}"/>'
        for i, (x, y) in enumerate(_STARS)
        if y * height / 440 < lower
    )
    ellipse = f'<ellipse cx="{mid:g}" rx="{W * 0.85:g}" ry="90"'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" '
        f'viewBox="0 0 {W} {height}" role="img" aria-labelledby="t d">\n'
        f'  <title id="t">{esc(title)}</title>\n  <desc id="d">{esc(desc)}</desc>\n  <defs>\n'
        '    <style>.sans{font-family:Arial,"Helvetica Neue",Helvetica,sans-serif}'
        ".mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}</style>\n"
        + _radial("night", (mid, height), (1050, height * 0.6), night)
        + _radial("sun", (mid, ground), (448, 70), sun)
        + _radial("earth", (mid, ground), (653, 38), earth)
        + '    <filter id="glow" x="-5%" y="-30%" width="110%" height="160%">'
        '<feGaussianBlur stdDeviation="5"/></filter>\n  </defs>\n'
        f'  <rect width="{W}" height="{height}" fill="url(#night)"/>\n'
        f'  <g opacity=".55">{stars}</g>\n'
        f'  <rect width="{W}" height="{height}" fill="url(#sun)"/>\n'
        f'  {ellipse} cy="{ground + 88}" fill="#7ab4ff" filter="url(#glow)" opacity=".9"/>\n'
        f'  {ellipse} cy="{ground + 90}" fill="url(#earth)" stroke="#fff" stroke-width="1.6"/>\n'
        f"{body}</svg>\n"
    )
