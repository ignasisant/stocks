"""Jargon a page prints bare is defined where it is printed (UX-05).

The index table heads two columns "TIR" / "TWR" (IRR / TWR) with no help
button; its caption is the only gloss a reader gets, so it says what each one
counts, in the words the Home tile already uses for them.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

LOCALES = Path(__file__).parents[1] / "src" / "stocks" / "web" / "locales"


def _catalog(lang: str, name: str) -> dict[str, str]:
    return json.loads((LOCALES / lang / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("lang", ["en", "es", "it"])
@pytest.mark.parametrize(
    "caption", ["portfolio.idx_per_year", "portfolio.idx_over_period"],
)
def test_the_index_table_says_what_its_return_columns_count(lang, caption):
    portfolio = _catalog(lang, "portfolio.json")
    home = _catalog(lang, "home.json")
    text = portfolio[caption]
    # "IRR · counts when you added money": the gloss after the dot.
    irr_gloss = home["home.irr_note"].split("·", 1)[1].strip()
    assert irr_gloss in text, (lang, caption, text)
    twr = portfolio["portfolio.idx_twr"]
    # The TWR column is glossed too, not only named beside the IRR.
    assert len(text.split(twr, 1)[1].split()) >= 2, (lang, caption, text)
