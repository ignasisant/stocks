"""The assistant's drawer, end to end: open it, ask, read the streamed answer.

The model is scripted (`serve.CHAT_ANSWER`), so what is under test is the
transport a unit test cannot reach — the SSE stream through GZip and the
middleware stack, and the client assembling it into a turn.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.serve import CHAT_ANSWER

pytestmark = pytest.mark.e2e


def test_a_question_gets_its_streamed_answer(page: Page, sign_in):
    sign_in()
    page.goto("/home")
    page.get_by_role("button", name="Assistant", exact=True).click()
    drawer = page.get_by_role("dialog", name="Assistant")
    expect(drawer).to_be_visible()

    box = drawer.get_by_role("textbox")
    box.fill("¿Cómo va mi cartera?")
    box.press("Enter")

    expect(drawer).to_contain_text("¿Cómo va mi cartera?")
    # The first turn of a cold server builds the chat engine (prompt, memory,
    # knowledge index) before the fake provider answers; on a CI runner that
    # has run past the default 5 s (run 38386262098: "Thinking" still on
    # screen). The answer itself is instant, so the wait is on the engine.
    expect(drawer).to_contain_text(CHAT_ANSWER, timeout=20_000)


def test_a_tap_on_send_sends_with_the_keyboard_up(browser, base_url: str, sign_in):
    """On a phone the field losing focus brings the tab bar back and moves the
    composer, so a Send that took the focus had its own tap land on nothing."""
    context = browser.new_context(
        base_url=base_url,
        viewport={"width": 390, "height": 844},
        is_mobile=True,
        has_touch=True,
        locale="en-US",
    )
    try:
        sign_in(into=context)
        page = context.new_page()
        page.goto("/home")
        nav = page.get_by_role("navigation", name="Sections", exact=True)
        nav.get_by_role("button", name="Assistant").click()
        drawer = page.get_by_role("dialog", name="Assistant")
        drawer.get_by_role("textbox").fill("¿Cómo va mi cartera?")
        # The tab bar is gone and the composer sits where it was: only then is
        # there a jump to survive.
        expect(nav).to_be_hidden()
        drawer.get_by_role("button", name="Send", exact=True).tap()
        expect(drawer).to_contain_text(CHAT_ANSWER, timeout=20_000)
        # And the keyboard goes: the answer needs the room.
        expect(drawer.get_by_role("textbox")).not_to_be_focused()
    finally:
        context.close()


def test_a_waiting_answer_is_announced_in_words(page: Page, sign_in):
    """The catalog can land after the visit's answer: a toast keeps the text it
    was raised with, so one raised before it read `chat.landed_open`."""
    root = sign_in()
    at = datetime.now(UTC).isoformat(timespec="seconds")
    thread = {
        "id": "c_new",
        "title": "Siemens today",
        "title_auto": False,
        "created": at,
        "updated": at,
        "unread": at,
        "messages": [
            {"role": "user", "content": "And Siemens?"},
            {"role": "assistant", "content": "Up 2% today.", "id": "a1"},
        ],
    }
    state = {"version": 2, "active": None, "conversations": [thread]}
    (root / "chat.json").write_text(json.dumps(state))

    held: list[Route] = []
    page.route("**/api/v1/i18n**", held.append)
    with page.expect_response("**/api/v1/visit"):
        page.goto("/home")
    toast = page.locator("[data-sonner-toast]")
    page.wait_for_timeout(500)
    expect(toast).to_have_count(0)
    assert held, "the catalog was not asked for: nothing was held back"
    # Lets go of what it held, too.
    page.unroute("**/api/v1/i18n**")
    expect(toast).to_contain_text("Siemens today")
    expect(toast).not_to_contain_text("chat.")
