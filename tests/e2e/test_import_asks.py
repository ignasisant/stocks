"""A word nobody can read is a question, and its answer is remembered.

No model here: the columns come from the header's own names, which is the same
reading the question and the memory are made of (`portfolio.formats`).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

HEAD = "When,What,Did,Units,Each,Money\n"
FIRST = HEAD + (
    "2025-03-03,NVDA,buy,2,114,USD\n"
    "2025-03-05,AAPL,Canje Zeta,3,,USD\n"
    "2025-03-06,AAPL,Canje Zeta,1,,USD\n"
)
NEXT = HEAD + "2025-04-03,NVDA,buy,1,110,USD\n2025-04-05,MSFT,Canje Zeta,4,,USD\n"


def _drop(page: Page, name: str, text: str):
    page.locator("#im-file").set_input_files(
        files=[{"name": name, "mimeType": "text/csv", "buffer": text.encode()}])


def _shot(page: Page, name: str):
    if where := os.environ.get("E2E_SHOTS"):
        page.screenshot(path=Path(where) / f"{name}.png", full_page=True)


def _to_the_check(page: Page):
    """Past what else is asked: the file names no broker."""
    page.get_by_label("Which broker is this from?").select_option(label="Other broker")
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("button", name="Yes, save")).to_be_enabled(timeout=15_000)


@pytest.mark.parametrize("width", [1280, 375])
def test_a_word_is_asked_answered_and_remembered(page: Page, sign_in, width):
    page.set_viewport_size({"width": width, "height": 812})
    sign_in()
    page.goto("/import")
    _drop(page, "march.csv", FIRST)

    question = page.get_by_role("heading", name="What does “Canje Zeta” mean")
    expect(question).to_be_visible(timeout=20_000)
    expect(page.get_by_text("It is on 2 operations. For example, 3 AAPL")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    _shot(page, f"ask-{width}")

    page.get_by_role("button", name="They came in from outside").click()
    expect(question).to_have_count(0, timeout=15_000)
    # The file has no price for them, and at 0 all they are worth is a gain.
    expect(page.get_by_role("heading", name="shares cost you?")).to_be_visible()
    _shot(page, f"cost-{width}")
    page.get_by_role("button", name="Add the cost").click()
    page.get_by_label("Price").first.fill("100")
    _shot(page, f"edit-{width}")
    page.get_by_role("button", name="Save change").click()
    page.get_by_role("button", name="I don't know").click()
    _to_the_check(page)
    _shot(page, f"check-{width}")
    page.get_by_role("button", name="Yes, save").click()
    page.get_by_role("button", name="Import another").click()

    # The next month's file is read the same way, and says so.
    _drop(page, "april.csv", NEXT)
    expect(page.get_by_role("heading", name="shares cost you?")).to_be_visible(
        timeout=20_000)
    page.get_by_role("button", name="I don't know").click()
    _to_the_check(page)
    expect(page.get_by_text("Known format.")).to_be_visible()
    _shot(page, f"known-{width}")

    # And it can be read as new, which asks again; not knowing goes on.
    page.get_by_role("button", name="Read it again").click()
    expect(question).to_be_visible(timeout=20_000)
    page.get_by_role("button", name="I don't know").click()
    _to_the_check(page)
    expect(page.get_by_text("New format, read by the AI.")).to_be_visible()
