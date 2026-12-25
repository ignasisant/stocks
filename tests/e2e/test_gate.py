"""A new account's first screen: bring a portfolio in, or say you have none.

`onboarding.start` decides who meets it and is tested in test_onboarding.py;
here is what the shell does with the answer — nothing around the import until
there is a book, and a smaller app for somebody who does not invest yet.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

HEAD = "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n"
SHORT = HEAD + (
    "2025-01-13T15:30:00.000Z,AAPL,BUY - MARKET,5,$234.40,$1172,USD,1.03\n"
    "2025-02-10T15:30:00.000Z,NVDA,BUY - MARKET,8,$133.57,$1068.56,USD,1.03\n"
    "2025-06-16T15:30:00.000Z,NVDA,SELL - MARKET,20,$144.69,$2893.80,USD,1.15\n"
)
GATE = {"start": "gate"}


def _title(page: Page, text: str):
    return page.get_by_role("heading", level=1, name=text)


def _drop(page: Page, body: str = SHORT) -> None:
    page.locator("#im-file").set_input_files(
        files=[{"name": "s.csv", "mimeType": "text/csv", "buffer": body.encode()}]
    )


def _click(page: Page, name: str) -> None:
    page.get_by_role("button", name=name).click()


def test_nothing_but_the_import_until_there_is_a_book(page: Page, sign_in):
    sign_in(GATE)
    noted: list[str] = []
    page.on("request", lambda r: noted.append(r.post_data_json["action"])
            if r.url.endswith("/import/event") else None)
    for path in ("/home", "/portfolio", "/watchlist"):
        # Counted, once a visit, and so is opening the form.
        with page.expect_request("**/import/event"):
            page.goto(path)
        expect(_title(page, "Bring your portfolio")).to_be_visible()
        expect(page.locator(".ag-nav")).to_have_count(0)
    with page.expect_request("**/import/event"):
        page.get_by_role("button", name="Type my positions").click()
    expect(_title(page, "Bring your portfolio")).to_have_count(0)
    assert noted == ["gate"] * 3 + ["type_open"]
    # Never a trap: the account, its sign-out and its deletion stay in reach.
    page.get_by_role("link", name="Account").click()
    expect(page).to_have_url(re.compile("/profile"))
    expect(_title(page, "Bring your portfolio")).to_have_count(0)
    # Nor does it stand over what somebody was sent a link to.
    page.goto("/ticker?ticker=AAPL")
    expect(_title(page, "Bring your portfolio")).to_have_count(0)


def test_a_doubt_a_correction_and_the_app_opens(page: Page, sign_in):
    sign_in(GATE)
    page.goto("/home")
    _drop(page)
    expect(_title(page, "Is a purchase of")).to_be_visible(timeout=20_000)
    _click(page, "I don't know right now")
    expect(_title(page, "Is this your portfolio?")).to_be_visible()
    expect(page.get_by_text("Left out: NVDA")).to_be_visible()

    _click(page, "Something's off")
    _click(page, "A value is wrong")
    page.locator(".ims-row").first.click()
    page.locator(".ims-row").first.click()
    page.get_by_label("Price", exact=True).fill("99.5")
    _click(page, "Save change")
    expect(page.get_by_text("99.50 on average")).to_be_visible()

    # Saved, and still here to be read: the commit refreshes the session, and
    # the app must not open over the screen that says so.
    _click(page, "Yes, save")
    expect(_title(page, "Your portfolio is in")).to_be_visible(timeout=20_000)
    page.wait_for_timeout(1000)
    expect(_title(page, "Your portfolio is in")).to_be_visible()
    _click(page, "See my portfolio")
    expect(page).to_have_url(re.compile("/portfolio"))
    expect(page.locator(".ag-nav")).to_be_visible()


def test_the_undo_puts_the_first_screen_back(page: Page, sign_in):
    sign_in(GATE)
    page.goto("/home")
    _drop(page, HEAD + SHORT.splitlines(True)[1])
    _click(page, "Yes, save")
    _click(page, "Undo the import")
    page.locator(".ims-second").click()
    expect(_title(page, "Bring your portfolio")).to_be_visible(timeout=20_000)
    page.reload()
    expect(_title(page, "Bring your portfolio")).to_be_visible()


def test_discarding_asks_and_goes_back_to_the_file(page: Page, sign_in):
    sign_in(GATE)
    page.goto("/home")
    _drop(page)
    expect(_title(page, "Is a purchase of")).to_be_visible(timeout=20_000)
    _click(page, "Discard")
    _click(page, "Keep reviewing")
    expect(_title(page, "Is a purchase of")).to_be_visible()
    _click(page, "Discard")
    page.locator(".ims-second").click()
    expect(_title(page, "Bring your portfolio")).to_be_visible()


def test_a_reload_keeps_the_answers_given(page: Page, sign_in):
    """Halfway through a review, not back at the first question."""
    sign_in(GATE)
    page.goto("/home")
    _drop(page)
    expect(_title(page, "Is a purchase of")).to_be_visible(timeout=20_000)
    _click(page, "I don't know right now")
    expect(_title(page, "Is this your portfolio?")).to_be_visible()
    page.get_by_role("link", name="Account").click()
    expect(page).to_have_url(re.compile("/profile"))
    page.go_back()
    expect(_title(page, "Is this your portfolio?")).to_be_visible(timeout=20_000)


def test_not_investing_yet_is_a_smaller_app(page: Page, sign_in):
    root: Path = sign_in(GATE)
    page.goto("/home")
    _click(page, "I don't invest yet")
    expect(_title(page, "Learn before you invest")).to_be_visible()
    assert json.loads((root / "prefs.json").read_text())["start"] == "lite"
    nav = page.locator(".ag-nav")
    for name in ("Learn", "Watchlist", "Ticker"):
        expect(nav.get_by_role("link", name=name, exact=True)).to_be_visible()
    expect(nav.get_by_role("link", name="Portfolio", exact=True)).to_have_count(0)
    page.goto("/portfolio")
    expect(_title(page, "Opens with your portfolio")).to_be_visible()
    page.get_by_role("link", name="Already investing? Bring your portfolio").click()
    expect(page.locator("#im-file")).to_be_attached()


def test_looking_first_lands_on_the_watchlist(page: Page, sign_in):
    sign_in(GATE)
    page.goto("/home")
    _click(page, "Let me look around first")
    expect(page).to_have_url(re.compile("/watchlist"))
    expect(page.locator(".ag-nav").get_by_role("link", name="Learn", exact=True)
           ).to_be_visible()
    expect(page.get_by_role("link", name="Already investing? Bring your portfolio")
           ).to_be_visible()


@pytest.mark.parametrize("size", [(390, 844), (1360, 860)])
def test_the_first_screen_fits(page: Page, sign_in, size):
    """The way in is on screen without a scroll, and as wide as it should be."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    sign_in(GATE)
    page.goto("/home")
    pick = page.locator(".im-drop-big")
    expect(pick).to_be_visible()
    box = pick.bounding_box()
    assert box["width"] > 300 and box["y"] + box["height"] < size[1]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def _as(page: Page, method: str, path: str, body: dict | None = None) -> dict:
    """One API call as the account this page is signed in as. Through the
    context and not the page, whose own reloads would cut it short."""
    answer = page.request.fetch("/api/v1" + path, method=method, data=body)
    assert answer.ok, f"{path} {answer.status}"
    return answer.json()


@pytest.fixture
def owner(browser, base_url, sign_in):
    """Somebody else, signed in, who shares their portfolio."""
    context = browser.new_context(base_url=base_url, locale="en-US")
    sign_in(into=context)
    page = context.new_page()
    page.goto("/home")
    yield page
    context.close()


def test_an_invitation_link_opens_over_the_gate(page: Page, sign_in, owner: Page):
    token = _as(owner, "POST", "/sharing/links", {"preset": "percent"})["token"]
    sign_in(GATE)
    page.goto(f"/shared#join={token}")
    expect(page.get_by_text("invites you to see their portfolio")).to_be_visible()
    _click(page, "Accept")
    expect(page).to_have_url(re.compile(r"/shared\?grant="))
    expect(_title(page, "Bring your portfolio")).to_have_count(0)


def test_an_emailed_invitation_is_found_from_the_gate(
    page: Page, sign_in, owner: Page
):
    sign_in(GATE)
    page.goto("/home")
    expect(_title(page, "Bring your portfolio")).to_be_visible()
    # Nobody has shared anything yet, so nothing says so.
    expect(page.get_by_role("link", name="Shared portfolios")).to_have_count(0)
    mine = _as(page, "GET", "/me")["email"]
    _as(owner, "POST", "/sharing/grants", {"email": mine, "preset": "percent"})
    page.goto("/home")
    page.get_by_role("link", name="Shared portfolios").click()
    _click(page, "Accept")
    expect(_title(page, "Bring your portfolio")).to_have_count(0)
    # And the smaller app keeps it in its menu.
    page.goto("/home")
    _click(page, "I don't invest yet")
    expect(page.locator(".ag-nav").get_by_text("Shared portfolios")).to_have_count(1)
