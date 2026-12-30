"""The app's own number keys (ui/NumPad.tsx) on a phone: on a page, in a sheet
and in the shell of a new account, which each have to put them up themselves.

A field there asks the phone for no keyboard, so without the pad nothing can be
typed in it. On a computer none of it shows: the field is typed into as ever.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

GOALS = "/plan?tab=goals"


@pytest.fixture
def phone(browser, base_url: str):
    """Open a phone's page, in the language asked for."""
    contexts = []

    def _open(locale: str = "en-US"):
        contexts.append(
            browser.new_context(
                base_url=base_url,
                viewport={"width": 390, "height": 760},
                has_touch=True,
                is_mobile=True,
                locale=locale,
            )
        )
        return contexts[-1]

    yield _open
    for context in contexts:
        context.close()


def _keys(page: Page, text: str) -> None:
    for key in text:
        page.locator(".ag-pad").get_by_role("button", name=key, exact=True).tap()


def _saved(root: Path, *wanted: str) -> None:
    """Wait for the prefs on disk to hold every one of `wanted`."""
    deadline = time.monotonic() + 10
    while True:
        text = json.dumps(json.loads((root / "prefs.json").read_text()))
        if all(w in text for w in wanted):
            return
        assert time.monotonic() < deadline, f"never saved {wanted}: {text}"
        time.sleep(0.1)


def test_a_phone_types_the_plan_on_the_apps_own_keys(phone, sign_in):
    context = phone()
    root = sign_in(into=context)
    page = context.new_page()
    page.goto(GOALS)
    fields = page.locator("#plan-mix input[data-pad-field]")
    pad, go = page.locator(".ag-pad"), page.locator(".ag-pad-go")

    fields.first.tap()
    expect(pad).to_be_visible()
    expect(page.locator(".ag-nav")).to_be_hidden()
    for figure in ("60", "20", "10", "10"):
        _keys(page, figure)
        expect(go).to_have_text("Next")
        go.tap()

    fields.last.tap()
    expect(go).to_have_text("Done")
    page.wait_for_function(
        "() => document.activeElement.getBoundingClientRect().bottom"
        " <= document.querySelector('.ag-pad').getBoundingClientRect().top"
    )
    go.tap()
    expect(pad).to_have_count(0)
    expect(page.locator(".ag-nav")).to_be_visible()
    _saved(root, '"stocks": 60', '"equity_funds": 20', '"bonds": 10', '"cash": 10')

    # The blank left of a right-aligned figure still erases from its end.
    fields.first.tap(position={"x": 6, "y": 20})
    expect(fields.first).to_have_value("60")
    pad.get_by_role("button", name="Delete", exact=True).tap()
    expect(fields.first).to_have_value("6")


def test_delete_stops_on_release_and_typing_stays_at_the_caret(phone, sign_in):
    context = phone()
    sign_in(into=context)
    page = context.new_page()
    page.goto(GOALS)
    field = page.locator("#plan-mix input[data-pad-field]").first
    field.tap()
    _keys(page, "1234")
    field.evaluate("f => f.setSelectionRange(1, 1)")
    _keys(page, "99")
    expect(field).to_have_value("199234")

    field.evaluate("f => f.setSelectionRange(f.value.length, f.value.length)")
    page.locator(".ag-pad").get_by_role("button", name="Delete", exact=True).hover()
    page.mouse.down()
    expect(field).to_have_value("")
    page.mouse.up()
    _keys(page, "56")
    page.wait_for_timeout(300)  # long enough for a hold that never let go
    expect(field).to_have_value("56")


def test_a_comma_typed_on_the_pad_is_saved(phone, sign_in):
    context = phone("es-ES")
    root = sign_in({"language": "es", "tax_residence": "US"}, into=context)
    page = context.new_page()
    page.goto("/profile")
    field = page.locator(".pr-input[data-pad-field]").first
    field.tap()
    for key in "1234,5":
        page.locator(".ag-pad-key", has_text=key).tap()
    expect(field).to_have_value("1234,5")
    page.locator(".ag-pad-go").tap()
    _saved(root, '"tax_other_income": 1234.5')


def test_a_trade_in_a_sheet_is_typed_and_reviewed(phone, sign_in):
    context = phone()
    sign_in(into=context)
    page = context.new_page()
    page.goto("/ticker?ticker=MSFT")
    page.get_by_role("button", name="More actions").tap()
    page.get_by_role("menuitem", name="Add a trade").tap()
    go = page.locator(".ag-pad-go")
    typed = {"Quantity": "12", "Price per unit": "405", "Fee": "3"}
    page.get_by_label("Quantity", exact=True).tap()
    # Inside the sheet: on the page it would be behind it.
    expect(page.locator("[data-pad-host] .ag-pad")).to_be_visible()
    for name, figure in typed.items():
        expect(page.get_by_label(name, exact=True)).to_be_focused()
        _keys(page, figure)
        expect(page.get_by_label(name, exact=True)).to_have_value(figure)
        if name != "Fee":
            go.tap()
    expect(go).to_have_text("Review")
    go.tap()
    expect(page.get_by_role("button", name="Add to my book")).to_be_visible()


def test_a_new_account_has_the_keys_before_it_has_a_book(phone, sign_in):
    """The first screen is a shell of its own (`Bare`)."""
    context = phone()
    sign_in({"start": "gate"}, into=context)
    page = context.new_page()
    page.goto("/home")
    page.get_by_role("button", name="Type my positions").tap()
    shares = page.locator("input[data-pad-field]").first
    shares.tap()
    for key in "12.5":
        page.locator(".ag-pad-key", has_text=key).tap()
    expect(shares).to_have_value("12.5")
    expect(page.locator(".ag-pad-go")).to_have_text("Next")


def test_a_computer_types_into_the_field(page: Page, sign_in):
    sign_in()
    page.goto(GOALS)
    field = page.locator("#plan-mix input[data-pad-field]").first
    field.fill("60")
    expect(page.locator(".ag-pad")).to_have_count(0)
    expect(field).to_have_attribute("inputmode", "decimal")
