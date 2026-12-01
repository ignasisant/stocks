"""The shell in a browser: every page draws, links survive a reload, phones fit.

Run with `uv run pytest -m e2e` — see conftest.py for the server these hit.
"""

from __future__ import annotations

import json
import re
import time
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, expect

from stocks import navigation

pytestmark = pytest.mark.e2e

# The shell's own name for its home is `/home`: `/` is the landing.
PAGES = sorted(navigation.SHELL_PATHS)


@pytest.mark.parametrize("stale_guest", [False, True], ids=["anonymous", "old-guest"])
@pytest.mark.parametrize("path", PAGES)
def test_without_an_account_every_page_is_the_landing(
    page: Page, base_url: str, path: str, stale_guest: bool
):
    """The app is for an account only (`web.server.LandingGate`). A browser
    still carrying the demo's old `ts_guest` cookie gets no further than one
    that never had it."""
    if stale_guest:
        page.context.add_cookies([{"name": "ts_guest", "value": "1", "url": base_url}])
    page.goto(f"/{path}")
    expect(page).to_have_url(re.compile(r"^[^?]+://[^/]+/(\?.*)?$"))
    expect(page.get_by_role("navigation", name="Sections", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Continue with Google").first).to_be_visible()


def test_a_shared_answer_waits_out_the_sign_in_and_opens(
    page: Page, base_url: str, server_root, sign_in
):
    """Sent a shared answer while signed out: the landing's CTA carries its id
    (`landing.source_script`) through Google, and the new account's first page
    opens on the answer it was sent."""
    share = "AbCdEfGh123"
    shelf = server_root / "shares"
    shelf.mkdir(exist_ok=True)
    (shelf / f"{share}.json").write_text(
        json.dumps(
            {
                "id": share,
                "owner": "someone-else",
                "question": "Should I trim NVDA?",
                "content": "Shared answer for the sign-in test.",
                "debate": [],
                "web": [],
                "skills": [],
                "activities": [],
                "turns": [],
                "by": "Ana",
                "lang": "en",
                "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
    )
    page.goto(f"/?share={share}&src=share")
    cta = page.get_by_role("link", name="Continue with Google").first
    expect(cta).to_have_attribute("href", re.compile(rf"[?&]share={share}(&|$)"))
    expect(cta).to_have_attribute("href", re.compile(r"[?&]src=share(&|$)"))

    # Where the sign-in round trip sends the new account back to: `next`.
    nxt = page.request.get(cta.get_attribute("href"), max_redirects=0)
    location = parse_qs(urlparse(nxt.headers["location"]).query)["next"][0]
    sign_in(fresh=True)
    page.goto(location)
    drawer = page.get_by_role("dialog", name="Assistant")
    # A brand-new account's first page: the server is still setting it up.
    expect(drawer).to_contain_text("Shared answer for the sign-in test.", timeout=15_000)


def test_a_shared_ticker_link_waits_out_the_sign_in_and_opens(
    page: Page, sign_in
):
    """A ticker link opened signed out is the landing, and the CTA there takes
    the page along (`to`): after Google the reader is on that ticker, not Home."""
    page.goto("/ticker?ticker=MSFT&src=share")
    expect(page).to_have_url(re.compile(r"/\?src=share&to=%2Fticker%3Fticker%3DMSFT$"))
    cta = page.get_by_role("link", name="Continue with Google").first
    expect(cta).to_have_attribute("href", re.compile(r"[?&]to=%2Fticker%3Fticker%3DMSFT"))

    nxt = page.request.get(cta.get_attribute("href"), max_redirects=0)
    location = parse_qs(urlparse(nxt.headers["location"]).query)["next"][0]
    assert urlparse(location).path == "/ticker"
    sign_in(fresh=True)
    page.goto(location)
    expect(page.get_by_role("heading", level=1)).to_have_text("MSFT", timeout=15_000)


@pytest.mark.parametrize("path", PAGES)
def test_every_page_draws_for_a_signed_in_account(page: Page, sign_in, path: str):
    """A page that throws on a 503 instead of drawing its empty state throws
    with Yahoo down; a 401 is a request the account's own page had no business
    making."""
    sign_in()
    refused: list[str] = []
    page.on("response", lambda r: r.status == 401 and refused.append(r.url))
    page.goto(f"/{path}")
    expect(page.get_by_role("navigation", name="Sections", exact=True)).to_be_visible()
    expect(page).to_have_title(re.compile(r" · MyBrainStock$"))
    expect(page.locator("main.ag-main")).not_to_be_empty()
    page.wait_for_load_state("networkidle")
    assert not refused, f"an account was refused: {refused}"


def test_a_deep_link_survives_a_reload(page: Page, sign_in):
    """The server hands every shell path the same document; the page it names
    is drawn in the browser. A reload is where that contract breaks."""
    sign_in()
    page.goto("/portfolio?tab=fees")
    page.reload()
    expect(page).to_have_url(re.compile(r"/portfolio\?tab=fees$"))
    expect(page.locator("a.ag-nav-on")).to_have_attribute("href", "/portfolio")


def test_the_menu_moves_between_pages_without_a_document_load(page: Page, sign_in):
    sign_in()
    page.goto("/home")
    page.evaluate("window.__sameDocument = true")
    page.get_by_role("navigation", name="Sections", exact=True).get_by_role(
        "link", name="Sectors"
    ).click()
    expect(page).to_have_url(re.compile(r"/sector$"))
    assert page.evaluate("window.__sameDocument") is True, "the menu reloaded the page"


def test_search_opens_the_ticker_page(page: Page, sign_in):
    """Resolved offline: the search matches against the reference lists the
    app ships, not against Yahoo."""
    sign_in()
    page.goto("/home")
    # A combobox, not a bare searchbox: the field owns the listbox under it
    # and the arrow keys walk it (shell/Search.tsx).
    box = page.get_by_role("combobox")
    box.fill("AAPL")
    expect(page.get_by_role("listbox")).to_contain_text("Apple")
    box.press("Enter")
    expect(page).to_have_url(re.compile(r"/ticker\?ticker=AAPL$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("AAPL")


@pytest.mark.parametrize("path", ["home", "portfolio", "ticker?ticker=AAPL", "profile"])
def test_a_phone_gets_a_bottom_tab_bar_and_no_sideways_scroll(
    browser, base_url: str, sign_in, path: str
):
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
        page.goto(f"/{path}")
        nav = page.get_by_role("navigation", name="Sections", exact=True)
        expect(nav).to_be_visible()
        box = nav.bounding_box()
        assert box is not None
        assert box["y"] + box["height"] == pytest.approx(844, abs=1), (
            "the menu is not pinned to the bottom of the screen"
        )
        # The DS bar: four destinations (`navigation.BOTTOM_NAV`), the
        # assistant and "More".
        tabs = nav.locator(".ag-nav-item:visible")
        expect(tabs).to_have_count(len(navigation.BOTTOM_NAV) + 2)
        page.wait_for_load_state("networkidle")
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - window.innerWidth"
        )
        assert overflow <= 0, f"the page scrolls {overflow}px sideways on a phone"
    finally:
        context.close()


def test_a_phone_reaches_the_other_pages_through_more(browser, base_url: str, sign_in):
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
        pulse = nav.get_by_role("link", name="Pulse")
        expect(pulse).to_be_hidden()
        nav.get_by_role("button", name="More").click()
        expect(pulse).to_be_visible()
        pulse.click()
        expect(page).to_have_url(re.compile(r"/sentiment$"))
        expect(pulse).to_be_hidden()
    finally:
        context.close()


_WATCH_CSP = """
window.__csp = [];
document.addEventListener("securitypolicyviolation", (e) =>
  window.__csp.push(`${e.violatedDirective} ${e.blockedURI} ${e.sample || ""}`));
"""

# Other hosts answer empty here. The browser judges a request against the
# policy before it leaves, so a refused one still reports; an allowed one (the
# fonts, a Google favicon behind a missing broker logo) no longer waits on a
# network the runner may not reach, which kept `networkidle` from ever coming.
_ELSEWHERE = re.compile(r"^https?://(?!127\.0\.0\.1[:/])")


def _offline(page: Page) -> None:
    page.route(_ELSEWHERE, lambda route: route.fulfill(status=204))


@pytest.mark.parametrize("path", ["", "es/", "legal/privacy", "no-such-page"])
def test_the_public_documents_break_none_of_their_own_policy(page: Page, path: str):
    """The landing, the legal pages and the 404 run under a policy that
    refuses inline styles and scripts: the browser, not a parser, says whether
    what they carry is allowed."""
    _offline(page)
    page.add_init_script(_WATCH_CSP)
    page.goto(f"/{path}")
    page.wait_for_load_state("networkidle")
    assert page.evaluate("window.__csp") == []


@pytest.mark.parametrize("path", PAGES)
def test_every_shell_page_breaks_none_of_its_own_policy(page: Page, sign_in, path: str):
    sign_in()
    _offline(page)
    page.add_init_script(_WATCH_CSP)
    page.goto(f"/{path}")
    page.wait_for_load_state("networkidle")
    assert page.evaluate("window.__csp") == []
