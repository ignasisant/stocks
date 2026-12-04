"""The lines the loading banner teaches with ship in every language, short.

`shell/tips.ts` names its keys in plain arrays rather than through `t("…")`,
so the literal-key check in `test_frontend_i18n_keys.py` does not see them.
The banner is 280px wide: past about three lines a tip outlasts the wait it
is there to fill.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TIPS_TS = REPO / "frontend" / "app" / "src" / "shell" / "tips.ts"
LOCALES = REPO / "src" / "stocks" / "web" / "locales"
MAX_CHARS = 110


def _keys() -> list[str]:
    return sorted(set(re.findall(r'"(tip\.[a-z0-9_]+)"', TIPS_TS.read_text("utf-8"))))


def test_tips_ts_names_some_tips():
    assert len(_keys()) >= 20


@pytest.mark.parametrize("lang", ["en", "es", "it"])
def test_every_tip_ships_and_fits(lang):
    catalog = json.loads((LOCALES / lang / "common.json").read_text("utf-8"))
    missing = [k for k in _keys() if k not in catalog]
    assert not missing, (lang, missing)
    long = {k: len(catalog[k]) for k in _keys() if len(catalog[k]) > MAX_CHARS}
    assert not long, (lang, long)


@pytest.mark.parametrize("lang", ["en", "es", "it"])
def test_no_tip_key_is_left_behind(lang):
    catalog = json.loads((LOCALES / lang / "common.json").read_text("utf-8"))
    orphans = sorted(k for k in catalog if k.startswith("tip.") and k not in _keys())
    assert not orphans, (lang, orphans)
