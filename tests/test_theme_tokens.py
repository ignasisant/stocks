"""The light theme: every colour has a light value, and the light values read.

`ds.LIGHT` overrides the colour tokens that change when the app is worn light
(Perfil › Preferencias › Apariencia); `ds.LIGHT_SHARED` names the ones that are
the same in both on purpose — solid fills that carry white text, the landing's
own hues. A colour token in neither would keep its dark value on a light page,
which is the bug this file exists for: a new token added to `tokens()` has to
say which theme it belongs to.

Contrast is WCAG 2.x: 4.5:1 for anything read as text, 3:1 for the faintest
hint text, which the dark theme leaves below that and the light one does not.
"""

from __future__ import annotations

import re

import pytest

from stocks.web import ds
from stocks.web.ds import LIGHT, LIGHT_SHARED, ds_vars_text, light_tokens, tokens
from tests.test_chart_palette import _contrast

_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}\b|rgba?\(")

TEXT = 4.5
HINT = 3.0

# Ink on ground, read as text in the app: body copy, links, gains and losses,
# warnings, and the pills that carry a signed figure.
READS = [
    ("text-primary", "surface-page"),
    ("text-primary", "surface-card"),
    ("text-primary", "surface-hover"),
    ("text-secondary", "surface-card"),
    ("text-secondary", "surface-page"),
    ("text-muted", "surface-card"),
    ("text-muted", "surface-page"),
    ("text-muted", "surface-hover"),
    ("brand-accent", "surface-page"),
    ("brand-accent", "surface-card"),
    ("up", "surface-page"),
    ("up", "surface-card"),
    ("down", "surface-page"),
    ("down", "surface-card"),
    ("warn", "surface-page"),
    ("warn", "surface-card"),
    ("warn", "warn-fill"),
    ("info", "surface-card"),
    ("info", "surface-page"),
    ("info", "surface-hover"),
    # the candles double as gain/loss ink on Import and Sentiment
    ("candle-up", "surface-page"),
    ("candle-up", "surface-card"),
    ("candle-down", "surface-page"),
    ("candle-down", "surface-card"),
    ("up", "up-tint"),
    ("down", "down-tint"),
    ("on-brand", "success-fill"),
    ("on-brand", "critical-fill"),
    ("on-brand", "down-fill"),
    ("on-brand", "brand-cta"),
    ("on-brand", "purple-700"),
]


def test_every_colour_token_belongs_to_a_theme():
    colours = {name for name, value in tokens().items() if _COLOUR.search(value)}
    unsorted = sorted(colours - set(LIGHT) - LIGHT_SHARED)
    assert not unsorted, (
        f"{unsorted} have no light value: add each to ds.LIGHT, or to "
        "ds.LIGHT_SHARED if it is the same colour in both themes"
    )


def test_the_light_tables_name_only_published_tokens():
    published = set(tokens())
    assert not set(LIGHT) - published
    assert not LIGHT_SHARED - published
    assert not set(LIGHT) & LIGHT_SHARED, "a token is either overridden or shared"


@pytest.mark.parametrize(("ink", "ground"), READS)
def test_light_text_reads(ink: str, ground: str):
    light = light_tokens()
    assert _contrast(light[ink], light[ground]) >= TEXT


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ground", ["surface-page", "surface-card", "surface-raised"])
def test_a_field_edge_is_seen(theme: str, ground: str):
    """WCAG 1.4.11: the edge is what says "type here", so 3:1 to what is around it."""
    palette = light_tokens() if theme == "light" else tokens()
    if ground not in palette:
        pytest.skip(f"{ground} is not a {theme} token")
    assert _contrast(palette["border-field"], palette[ground]) >= HINT


def _over(ink: str, alpha: float, ground: str) -> str:
    """`color-mix(in srgb, ink alpha, transparent)` laid on an opaque ground."""
    pairs = zip(
        (int(ink[i : i + 2], 16) for i in (1, 3, 5)),
        (int(ground[i : i + 2], 16) for i in (1, 3, 5)),
        strict=True,
    )
    return "#" + "".join(f"{round(alpha * a + (1 - alpha) * b):02X}" for a, b in pairs)


@pytest.mark.parametrize("ink", ["info", "up", "down", "warn"])
def test_light_ink_reads_on_its_own_tint(ink: str):
    """The chip pattern: a hue's 18 % wash behind the same hue as text."""
    light = light_tokens()
    tint = _over(light[ink], 0.18, light["surface-page"])
    assert _contrast(light[ink], tint) >= TEXT


def test_light_hint_text_reads():
    light = light_tokens()
    assert _contrast(light["text-faint"], light["surface-card"]) >= HINT


def test_the_dark_theme_is_what_it_was():
    """The new tokens are names for colours dark already used, not new colours."""
    dark = tokens()
    assert dark["up-tint"] == ds.SUCCESS_FILL
    assert dark["down-tint"] == ds.DOWN_FILL
    assert dark["logo-plate"] == ds.TEXT_PRIMARY


def _block(css: str, selector: str) -> dict[str, str]:
    start = css.index(selector + "{") + len(selector) + 1
    body = css[start : css.index("}", start)]
    pairs = (decl.split(":", 1) for decl in body.split(";") if decl)
    return {name.strip(): value.strip() for name, value in pairs}


def test_the_themed_block_keeps_dark_as_the_default():
    css = ds_vars_text(themed=True)
    dark = _block(css, ":root")
    assert dark.pop("color-scheme") == "dark"
    assert dark == {f"--ag-{k}": v for k, v in tokens().items()}
    # Every other caller still gets the one dark block, unchanged.
    assert (
        ds_vars_text()
        == ":root{" + "".join(f"--ag-{k}:{v};" for k, v in tokens().items()) + "}"
    )


@pytest.mark.parametrize(
    "selector",
    [':root[data-ag-theme="light"]', ':root[data-ag-theme="system"]'],
)
def test_light_and_system_wear_the_light_values(selector: str):
    css = ds_vars_text(themed=True)
    block = _block(css, selector)
    assert block.pop("color-scheme") == "light"
    assert block == {f"--ag-{k}": v for k, v in LIGHT.items()}


def test_system_is_light_only_when_the_device_is():
    css = ds_vars_text(themed=True)
    media = "@media (prefers-color-scheme: light){"
    assert css.index(media) < css.index(':root[data-ag-theme="system"]')
    assert css.count(':root[data-ag-theme="system"]') == 1
