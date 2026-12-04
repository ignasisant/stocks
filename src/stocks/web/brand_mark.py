"""The bull mark as a Pillow image, for the pictures the server and the brand
kit draw (`og_image.py`, `scripts/make_brand_kit.py`).

The SVGs in `assets/` are the source: `mybrainstock-icon.svg` for dark grounds,
`mybrainstock-icon-light.svg` for light ones. Each is two filled paths (accent,
then ink) with `fill-rule="evenodd"`, so a rasteriser needs only path
flattening and an XOR per subpath, not an SVG engine in the container.

Pillow loads on the first call, not on import.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

ASSETS = Path(__file__).with_name("assets")
DARK = ASSETS / "mybrainstock-icon.svg"
LIGHT = ASSETS / "mybrainstock-icon-light.svg"

_STEPS = 8
_TOKEN = re.compile(r"[A-Za-z]|-?\d*\.?\d+(?:e-?\d+)?")
_ARGS = {"M": 2, "L": 2, "Q": 4, "C": 6}


def polygons(path: str) -> list[list[tuple[float, float]]]:
    """Flatten an absolute SVG path into closed polygons.

    M, L, Q, C and Z: what the traced mark uses. Anything else raises rather
    than drawing a wrong bull.
    """
    tokens = _TOKEN.findall(path)
    polys: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    cmd, i = "", 0
    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd == "Z":
                if cur:
                    polys.append(cur)
                cur = []
            elif cmd not in _ARGS:
                raise ValueError(f"mark path command {cmd!r} not supported")
            continue
        n = [float(t) for t in tokens[i : i + _ARGS[cmd]]]
        i += _ARGS[cmd]
        if cmd == "M":
            if cur:
                polys.append(cur)
            cur = [(n[0], n[1])]
        elif cmd == "L":
            cur.append((n[0], n[1]))
        elif cmd == "Q":
            (x0, y0), (cx, cy), (x1, y1) = cur[-1], n[:2], n[2:]
            for k in range(1, _STEPS + 1):
                t = k / _STEPS
                a, b, c = (1 - t) ** 2, 2 * (1 - t) * t, t * t
                cur.append((a * x0 + b * cx + c * x1, a * y0 + b * cy + c * y1))
        else:
            (x0, y0), (ax, ay), (bx, by), (x1, y1) = cur[-1], n[:2], n[2:4], n[4:]
            for k in range(1, _STEPS + 1):
                t = k / _STEPS
                a, b = (1 - t) ** 3, 3 * (1 - t) ** 2 * t
                c, e = 3 * (1 - t) * t * t, t**3
                cur.append(
                    (a * x0 + b * ax + c * bx + e * x1, a * y0 + b * ay + c * by + e * y1)
                )
    if cur:
        polys.append(cur)
    return polys


@cache
def _layers(source: Path) -> tuple[tuple[float, float, float, float], tuple]:
    svg = source.read_text("utf-8")
    found = re.search(r'viewBox="([^"]+)"', svg)
    if not found:
        raise ValueError(f"{source.name}: no viewBox")
    x, y, w, h = (float(v) for v in found[1].split())
    paths = re.findall(r'<path fill="(#[0-9A-Fa-f]{6})"[^>]* d="([^"]+)"', svg)
    if not paths:
        raise ValueError(f"{source.name}: no filled paths")
    return (x, y, w, h), tuple((fill, polygons(d)) for fill, d in paths)


def mark(box: int, *, light: bool = False) -> Image.Image:
    """The mark, `box` px on its long side, on transparency.

    Drawn 4x and scaled down for antialiasing; each subpath is XOR-ed into its
    layer's mask, which is `fill-rule="evenodd"`, so holes stay holes.
    """
    from PIL import Image, ImageChops, ImageDraw

    (vx, vy, vw, vh), layers = _layers(LIGHT if light else DARK)
    k = 4 * box / max(vw, vh)
    w, h = round(vw * k), round(vh * k)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for fill, polys in layers:
        mask = Image.new("1", (w, h), 0)
        for poly in polys:
            sub = Image.new("1", (w, h), 0)
            ImageDraw.Draw(sub).polygon(
                [((x - vx) * k, (y - vy) * k) for x, y in poly], fill=1
            )
            mask = ImageChops.logical_xor(mask, sub)
        rgb = tuple(int(fill[j : j + 2], 16) for j in (1, 3, 5))
        out.paste(Image.new("RGBA", (w, h), (*rgb, 255)), (0, 0), mask.convert("L"))
    return out.resize((max(1, w // 4), max(1, h // 4)), Image.Resampling.LANCZOS)
