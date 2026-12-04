#!/usr/bin/env python
"""Draw the brand kit from the bull mark. Run after the mark or the tokens change.

    uv run scripts/make_brand_kit.py                       # the whole kit
    uv run scripts/make_brand_kit.py cover "Título" [--shot cap.png]  # a video's cover

Source: `src/stocks/web/assets/mybrainstock-icon.svg` (dark grounds) and
`mybrainstock-icon-light.svg` (light grounds), rasterised by
`stocks.web.brand_mark`, the same code the server's link previews use.

What the site serves, in `src/stocks/web/assets/`:
- `og.png` 1200x630, the landing's share card (Open Graph, X, LinkedIn,
  WhatsApp and Slack all show 1.91:1 uncropped). No sentence in one language:
  one image serves every page, so the copy is tokens that read the same.
- `favicon.svg` (the tab icon, mark on a dark plate), `favicon.ico` (16, 32, 48),
  `apple-touch-icon.png` 180, and the manifest's
  192, 512 and maskable 512.

What the social profiles and videos use, in `docs/brand/`:
- `avatar-1080.png`: the mark inside the circle every network crops to.
- `logo-dark.png`, `logo-light.png`: mark + wordmark on transparency.
- `cover-16x9.png`, `cover-9x16.png`: video cover, title over a product shot.
- `banner-x.png` 1500x500, `banner-linkedin.png` 1128x191,
  `banner-youtube.png` 2560x1440 (text inside its 1546x423 safe area).

All committed: they change only with the brand, and drawing them at boot
would put Pillow and the fonts on every container's start. The faces are the
ones the pages load (`src/stocks/web/fonts/`, OFL), so no network is needed.
"""

from __future__ import annotations

import io
import sys
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from stocks.web.brand_mark import mark  # noqa: E402

ASSETS = ROOT / "src" / "stocks" / "web" / "assets"
FONTS = ROOT / "src" / "stocks" / "web" / "fonts"
KIT = ROOT / "docs" / "brand"

# stocks.web.ds tokens.
BG = (24, 22, 28)  # surface page
CARD = (40, 38, 45)  # surface card
BORDER = (59, 57, 66)
TEXT = (249, 249, 250)
MUTED = (160, 157, 170)  # text muted
PURPLE = (127, 63, 232)  # brand purple 600 (CTA)
PURPLE_LIGHT = (169, 142, 247)  # accent, purple 500
GREEN = (219, 255, 210)  # up text on dark
LIGHT_TEXT = (27, 25, 32)  # text primary, light theme

NAME = "MyBrainStock"
URL = "mybrainstock.com"
# docs/BRAND.md's bio, the one line every profile carries.
TAGLINE = "Tu cartera, leída por una IA."


@cache
def _font(kind: str, size: int, weight: int) -> ImageFont.FreeTypeFont:
    name = {"display": "Epilogue.ttf", "body": "InstrumentSans.ttf"}[kind]
    font = ImageFont.truetype(io.BytesIO((FONTS / name).read_bytes()), size)
    # Epilogue has one axis (weight); Instrument Sans has width, then weight.
    font.set_variation_by_axes([weight] if kind == "display" else [100, weight])
    return font


def _ground(
    w: int, h: int, glow: tuple[int, int] | None = None, reach: int = 26
) -> Image.Image:
    """Page colour with the landing's purple bloom at `glow`.

    Concentric translucent ellipses rather than a blur: the falloff is explicit
    and the result identical on every run.
    """
    img = Image.new("RGBA", (w, h), (*BG, 255))
    if glow:
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        cx, cy = glow
        step = max(w, h) / 46
        for i in range(reach, 0, -1):
            r = i * step
            d.ellipse(
                (cx - r, cy - r, cx + r, cy + r),
                fill=(*PURPLE, int(3 + (reach - i) * 0.9)),
            )
        img.alpha_composite(overlay)
    return img


def _place(img: Image.Image, size: int, x: int, y: int, *, light: bool = False) -> None:
    img.alpha_composite(mark(size, light=light), (x, y))


def _lockup(img: Image.Image, x: int, y: int, size: int, *, light: bool = False) -> int:
    """Mark + wordmark, `size` = the mark's side; the wordmark is vertically
    centred on it. Returns the lockup's right edge."""
    _place(img, size, x, y, light=light)
    d = ImageDraw.Draw(img)
    font = _font("display", int(size * 0.6), 800)
    tx = x + int(size * 1.12)
    d.text(
        (tx, y + size // 2),
        NAME,
        font=font,
        fill=LIGHT_TEXT if light else TEXT,
        anchor="lm",
    )
    return tx + int(d.textlength(NAME, font=font))


def _chips(d: ImageDraw.ImageDraw, labels: list[str], x: int, y: int) -> None:
    font = _font("body", 26, 600)
    for label in labels:
        w = int(d.textlength(label, font=font))
        d.rounded_rectangle(
            (x, y, x + w + 44, y + 56), radius=28, fill=CARD, outline=BORDER, width=1
        )
        d.text((x + 22, y + 15), label, font=font, fill=MUTED)
        x += w + 44 + 14


def _sparkline(d: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int) -> None:
    """A portfolio curve in a card. Fixed points: the PNG is committed, so it
    must render identically on every run."""
    series = [0.10, 0.18, 0.14, 0.30, 0.26, 0.44, 0.52, 0.47, 0.68, 0.75, 0.92]
    d.rounded_rectangle(
        (x, y, x + w, y + h), radius=24, fill=CARD, outline=BORDER, width=1
    )
    d.text((x + 26, y + 18), "Portfolio, EUR", font=_font("body", 22, 500), fill=MUTED)
    px, py, pw, ph = x + 26, y + 54, w - 52, h - 78
    pts = [
        (px + pw * i / (len(series) - 1), py + ph * (1 - v)) for i, v in enumerate(series)
    ]
    d.line((px, py + ph, px + pw, py + ph), fill=BORDER, width=1)
    d.line(pts, fill=PURPLE_LIGHT, width=5, joint="curve")
    lx, ly = pts[-1]
    d.ellipse((lx - 8, ly - 8, lx + 8, ly + 8), fill=GREEN)


def build_card() -> Image.Image:
    img = _ground(1200, 630, glow=(250, 210))
    _lockup(img, 80, 88, 104)
    d = ImageDraw.Draw(img)
    d.text(
        (82, 250),
        "An AI that has read your portfolio.",
        font=_font("display", 62, 700),
        fill=TEXT,
    )
    body = _font("body", 34, 400)
    d.text(
        (82, 330),
        "Drop your broker statement, then ask: concentration, risk,",
        font=body,
        fill=MUTED,
    )
    d.text(
        (82, 376),
        "what a sale would cost in tax. Answers from your own book.",
        font=body,
        fill=MUTED,
    )
    num = _font("display", 46, 700)
    d.text((82, 452), "+47.7%", font=num, fill=GREEN)
    d.text(
        (82 + int(d.textlength("+47.7%", font=num)) + 18, 464),
        "vs SPY, in EUR",
        font=_font("body", 28, 500),
        fill=MUTED,
    )
    _chips(d, ["AI", "FIFO", "EUR", "Free"], 82, 534)
    _sparkline(d, 730, 446, 390, 144)
    d.rectangle((0, 0, 1200, 5), fill=PURPLE_LIGHT)
    return img.convert("RGB")


def build_icon(size: int = 180, scale: float = 0.74) -> Image.Image:
    """Square icon: the mark centred on the page colour, full bleed.

    No tile of its own: iOS and Android round the corners, and a drawn tile
    inside theirs reads as a frame. `scale` = the mark's side as a share of the
    icon; a maskable one (cropped to a circle) keeps it inside the central 80%.
    """
    img = _ground(size, size)
    m = round(size * scale)
    _place(img, m, (size - m) // 2, (size - m) // 2)
    return img.convert("RGB")


MANIFEST_ICONS = {
    "apple-touch-icon.png": (180, 0.74),
    "icon-192.png": (192, 0.74),
    "icon-512.png": (512, 0.74),
    "icon-maskable-512.png": (512, 0.58),
}


def build_favicon(path: Path) -> None:
    # A tab is 16 px: the mark takes all of it, on the page colour so the
    # white half reads on a light tab strip too.
    sizes = [16, 32, 48]
    frames = [build_icon(s, 0.94) for s in sizes]
    frames[-1].save(
        path, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1]
    )


def build_favicon_svg(path: Path) -> None:
    """The tab icon modern browsers pick over the `.ico`: the dark mark on a
    rounded plate of the page colour, so its white half survives a light tab
    strip. Same paths as the master, so it never drifts from it."""
    svg = (ASSETS / "mybrainstock-icon.svg").read_text("utf-8")
    box = svg.split('viewBox="', 1)[1].split('"', 1)[0]
    x, y, w, h = (float(v) for v in box.split())
    pad = w * 0.06
    plate = (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{x - pad:g} {y - pad:g} {w + 2 * pad:g} {h + 2 * pad:g}">'
        f'<rect x="{x - pad:g}" y="{y - pad:g}" width="{w + 2 * pad:g}" '
        f'height="{h + 2 * pad:g}" rx="{w * 0.22:g}" fill="#18161C"/>'
    )
    body = svg.split(">", 1)[1]
    path.write_text(plate + body, "utf-8")


def build_avatar(size: int = 1080) -> Image.Image:
    # Every network crops the avatar to a circle: the mark's square must fit
    # inside it (side < diameter / sqrt 2), with air.
    img = _ground(size, size, glow=(size // 2, size // 2), reach=20)
    m = round(size * 0.64)
    _place(img, m, (size - m) // 2, (size - m) // 2)
    return img.convert("RGB")


def build_logo(*, light: bool) -> Image.Image:
    size = 240
    probe = Image.new("RGBA", (4000, size), (0, 0, 0, 0))
    right = _lockup(probe, 0, 0, size, light=light)
    pad = size // 6
    img = Image.new("RGBA", (right + 2 * pad, size + 2 * pad), (0, 0, 0, 0))
    _lockup(img, pad, pad, size, light=light)
    return img


def _wrap(
    d: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int
) -> list[str]:
    """Greedy lines, then the narrowest width that keeps their count, so the
    last line is not one orphan word."""

    def greedy(limit: float) -> list[str]:
        lines: list[str] = []
        for word in text.split():
            if lines and d.textlength(f"{lines[-1]} {word}", font=font) <= limit:
                lines[-1] += f" {word}"
            else:
                lines.append(word)
        return lines

    lines = greedy(width)
    lo, hi = 0.0, float(width)
    while hi - lo > 4:
        mid = (lo + hi) / 2
        if len(greedy(mid)) == len(lines):
            hi = mid
        else:
            lo = mid
    return greedy(hi)


# The landing film's product panel (`landing_video.py`'s poster), cropped to
# the dashboard card: a cover always shows the real product, never a bare title.
DEFAULT_SHOT = ASSETS / "mybrainstock-intro-es.jpg"
DEFAULT_CROP = (80, 250, 1200, 670)


def _shot(path: Path, crop: tuple[int, int, int, int] | None, width: int) -> Image.Image:
    img = Image.open(path).convert("RGBA")
    if crop:
        img = img.crop(crop)
    img = img.resize(
        (width, round(img.height * width / img.width)), Image.Resampling.LANCZOS
    )
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius=28, fill=255)
    img.putalpha(mask)
    return img


def build_cover(
    title: str,
    w: int,
    h: int,
    shot: Path = DEFAULT_SHOT,
    crop: tuple[int, int, int, int] | None = DEFAULT_CROP,
) -> Image.Image:
    """A video cover: lockup, the title large, a real product shot, the address.

    Portrait keeps everything inside the middle 1080x1350, what TikTok's and
    Instagram's grids show; landscape is the YouTube and X thumbnail.
    """
    portrait = h > w
    img = _ground(w, h, glow=(int(w * 0.2), int(h * (0.3 if portrait else 0.25))))
    d = ImageDraw.Draw(img)
    left = 96 if portrait else 120
    size = 104 if portrait else 96
    font = _font("display", size, 800)
    pic = _shot(shot, crop, w - 2 * left if portrait else int(w * 0.44))
    pic_x = left if portrait else w - pic.width - 80
    text_w = w - 2 * left if portrait else pic_x - left - 64
    lines = _wrap(d, title, font, text_w)[:4]
    if portrait:
        # lockup, title, shot and address as one block, centred.
        block = 170 + len(lines) * int(size * 1.08) + 72 + pic.height + 56 + 40
        top = (h - block) // 2
    else:
        top = 96
    _lockup(img, left, top, 84 if portrait else 80)
    y = top + (170 if portrait else 190)
    for line in lines:
        d.text((left, y), line, font=font, fill=TEXT)
        y += int(size * 1.08)
    foot = _font("body", 38 if portrait else 34, 600)
    if portrait:
        py = y + 72
        img.alpha_composite(pic, (pic_x, py))
        d.text((left, py + pic.height + 56), URL, font=foot, fill=PURPLE_LIGHT)
    else:
        img.alpha_composite(pic, (pic_x, max(top + 190, (h - pic.height) // 2)))
        d.text((left, h - 120), URL, font=foot, fill=PURPLE_LIGHT)
    d.rectangle((0, 0, w, 8), fill=PURPLE_LIGHT)
    return img.convert("RGB")


def build_banner(w: int, h: int, safe: tuple[int, int] | None = None) -> Image.Image:
    """Lockup and the bio line, centred in the part every device shows."""
    sw, sh = safe or (w, h)
    img = _ground(w, h, glow=(w // 2, h // 2), reach=18)
    d = ImageDraw.Draw(img)
    m = round(sh * 0.34)
    tag = _font("body", round(m * 0.42), 500)
    probe = Image.new("RGBA", (w * 2, m), (0, 0, 0, 0))
    right = _lockup(probe, 0, 0, m)
    block_h = m + round(m * 0.25) + round(m * 0.42)
    x = (w - right) // 2
    y = (h - block_h) // 2
    _lockup(img, x, y, m)
    d.text((w // 2, y + m + round(m * 0.25)), TAGLINE, font=tag, fill=MUTED, anchor="mt")
    return img.convert("RGB")


def _save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG", optimize=True)
    print(f"  wrote {path.relative_to(ROOT)} ({path.stat().st_size // 1024} KB)")


def write_covers(title: str, shot: Path = DEFAULT_SHOT) -> None:
    crop = DEFAULT_CROP if shot == DEFAULT_SHOT else None
    _save(build_cover(title, 1920, 1080, shot, crop), KIT / "cover-16x9.png")
    _save(build_cover(title, 1080, 1920, shot, crop), KIT / "cover-9x16.png")


def main(argv: list[str]) -> int:
    if argv[:1] == ["cover"]:
        args = argv[1:]
        shot = DEFAULT_SHOT
        if "--shot" in args:
            i = args.index("--shot")
            shot = Path(args[i + 1]).resolve()
            del args[i : i + 2]
        if not args:
            print('usage: make_brand_kit.py cover "Título" [--shot captura.png]')
            return 2
        write_covers(" ".join(args), shot)
        return 0
    _save(build_card(), ASSETS / "og.png")
    for name, (size, scale) in MANIFEST_ICONS.items():
        _save(build_icon(size, scale), ASSETS / name)
    build_favicon(ASSETS / "favicon.ico")
    print("  wrote src/stocks/web/assets/favicon.ico")
    build_favicon_svg(ASSETS / "favicon.svg")
    print("  wrote src/stocks/web/assets/favicon.svg")
    _save(build_avatar(), KIT / "avatar-1080.png")
    _save(build_logo(light=False), KIT / "logo-dark.png")
    _save(build_logo(light=True), KIT / "logo-light.png")
    write_covers(TAGLINE)
    _save(build_banner(1500, 500), KIT / "banner-x.png")
    _save(build_banner(1128, 191), KIT / "banner-linkedin.png")
    _save(build_banner(2560, 1440, safe=(1546, 423)), KIT / "banner-youtube.png")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
