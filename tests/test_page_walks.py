"""The page spotlight walks (`frontend/app/src/shell/pageTours.ts`) are
declared in the frontend and owed through the server, so three things have to
agree and only a test that reads both sides can say so: the pages each side
knows, the copy every step draws, and the anchors the pages carry."""

import json
import re
from pathlib import Path

import pytest

from stocks import i18n
from stocks.web import onboarding

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "frontend" / "app" / "src"
REGISTRY = (APP / "shell" / "pageTours.ts").read_text(encoding="utf-8")
LOCALES = ROOT / "src" / "stocks" / "web" / "locales"


def _walks() -> dict[str, list[tuple[str, str]]]:
    """page -> [(step id, anchor)], read off the registry's source."""
    body = REGISTRY.split("export const PAGE_TOURS", 1)[1]
    body = body.split("export const walkSelector")[0]
    walks: dict[str, list[tuple[str, str]]] = {}
    for key, block in re.findall(r'^  "?([\w:]+)"?: \{(.*?)^  \},', body, re.S | re.M):
        walks[key] = re.findall(r'id: "([\w-]+)".*?anchor: "([\w-]+)"', block)
    return walks


def _catalog(lang: str) -> dict[str, str]:
    return json.loads((LOCALES / lang / "tour.json").read_text(encoding="utf-8"))


def test_the_registry_was_read():
    assert _walks()["plan"], "the pageTours.ts layout changed: fix the reader above"


def test_the_server_knows_the_pages_the_frontend_walks():
    assert set(_walks()) == set(onboarding.PAGE_TOURS)


@pytest.mark.parametrize("lang", sorted(i18n.LANGUAGES))
def test_every_step_has_short_copy(lang):
    cat = _catalog(lang)
    assert cat.get("tour.walk_button"), f"{lang}: tour.walk_button missing"
    for page, steps in _walks().items():
        stem = page.replace(":", "_")
        for step, _ in steps:
            head, body = f"tour.walk_{stem}_{step}_h", f"tour.walk_{stem}_{step}_b"
            assert cat.get(head), f"{lang}: {head} missing"
            assert cat.get(body), f"{lang}: {body} missing"
            assert len(cat[head]) <= 40, f"{lang}: {head} is {len(cat[head])} chars"
            assert len(cat[body]) <= 150, f"{lang}: {body} is {len(cat[body])} chars"


def test_the_catalog_keeps_no_copy_for_a_step_that_is_gone():
    wanted = {
        f"tour.walk_{page.replace(':', '_')}_{step}_{half}"
        for page, steps in _walks().items()
        for step, _ in steps
        for half in "hb"
    } | {"tour.walk_button"}
    stray = sorted(
        key
        for key in _catalog(i18n.DEFAULT_LANG)
        if key.startswith("tour.walk_") and key not in wanted
    )
    assert not stray, f"copy for walk steps that are gone: {stray}"


def test_every_anchor_is_carried_by_a_page():
    code = "\n".join(
        path.read_text(encoding="utf-8")
        for path in APP.rglob("*.tsx")
        if ".test." not in path.name
    )
    for page, steps in _walks().items():
        for _, anchor in steps:
            assert f'data-walk="{anchor}"' in code or f'walk="{anchor}"' in code, (
                f"{page}: nothing carries the anchor {anchor!r}"
            )
