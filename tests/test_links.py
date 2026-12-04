"""Deep links from notifications back into the app (stocks.notify.links)."""

from __future__ import annotations

import pytest

from stocks import config
from stocks.notify import links


@pytest.fixture
def origin(monkeypatch):
    monkeypatch.setenv("APP_PUBLIC_URL", "https://mybrainstock.example/")
    return "https://mybrainstock.example"


def test_the_origin_strips_the_trailing_slash(origin):
    assert config.public_origin() == "https://mybrainstock.example"


def test_everything_is_none_without_a_configured_origin(monkeypatch):
    """A deploy that has not said where it lives must not emit links to a
    hostname nobody can reach — the messages render exactly as before."""
    monkeypatch.setenv("APP_PUBLIC_URL", "")
    monkeypatch.setattr("stocks.config.secret", lambda *a, **k: "")
    assert config.public_origin() is None
    assert links.page_url(links.PORTFOLIO) is None
    assert links.ticker_url("NVDA") is None


def test_page_url_builds_paths_and_query(origin):
    assert links.page_url(links.PORTFOLIO) == "https://mybrainstock.example/portfolio"
    assert links.page_url(links.HOME) == "https://mybrainstock.example/"
    assert (
        links.page_url(links.PORTFOLIO, tab="tax")
        == "https://mybrainstock.example/portfolio?tab=tax"
    )


def test_ticker_url_uppercases_and_uses_the_param_the_app_reads(origin):
    # The ticker page reads `?ticker=`, not `?symbol=`.
    assert links.ticker_url("nvda") == "https://mybrainstock.example/ticker?ticker=NVDA"


def test_ticker_url_escapes_a_symbol_that_needs_it(origin):
    assert links.ticker_url("BRK.B").endswith("ticker=BRK.B")
    assert "%26" in links.ticker_url("A&B")


def test_an_explicit_base_wins_over_the_environment(monkeypatch):
    monkeypatch.setenv("APP_PUBLIC_URL", "https://ignored.example")
    assert links.page_url(links.PORTFOLIO, "https://given.example") == (
        "https://given.example/portfolio"
    )


def test_linked_pages_are_pages_that_exist():
    """A link is only as good as the page the shell answers at its path, so a
    page renamed in the navigation table must rename the link too."""
    from stocks import navigation

    for path in (links.PORTFOLIO, links.REVIEW, links.IMPORT, links.EARNINGS,
                 links.TICKER):
        assert path in navigation.SHELL_PATHS, path
        assert navigation.by_path(path) is not None, path
    assert links.TICKER == "ticker"
    # Home is the shell's root, which is the empty path rather than a page.
    assert links.HOME == ""
