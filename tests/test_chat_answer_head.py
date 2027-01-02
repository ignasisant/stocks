"""What a model writes above its answer, and the day move it is handed.

Both from the nightly exam of 2026-12-31, on "¿Cuánto se movió ayer mi mayor
posición, en sesión normal y fuera de hora?".
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stocks.chat import clock, engine
from stocks.chat.engine.text import may_head_with_date, strip_date_head
from stocks.views import briefing, home

NARRATED = (
    "Search web for AAPL price Dec 31 2026.Search web query.Search web."
    'Search query: "AAPL stock price December 31 2026".'
    'Search web: "Apple closing price December 31 2026".'
)
ANSWER = "**AAPL** es tu posición más grande (30 % del book)."


def _shown(chunks: list[str]) -> str:
    """The opening as the stream loop holds it, then lets it go."""
    held = ""
    for i, chunk in enumerate(chunks):
        held += chunk
        if may_head_with_date(held):
            continue
        held = strip_date_head(held)
        if held.strip():
            return held + "".join(chunks[i + 1:])
    return strip_date_head(held)


@pytest.mark.parametrize("size", [1, 3, 17, 1000])
def test_the_searches_a_model_narrates_never_reach_the_reader(size):
    text = NARRATED + ANSWER
    assert strip_date_head(text) == ANSWER
    assert _shown([text[i:i + size] for i in range(0, len(text), size)]) == ANSWER


@pytest.mark.parametrize("text", [
    "Search web pages for the 10-K. It is on EDGAR.",
    "Search query volume rose 5.2% at Google. Ads followed.",
    "Search is 57% of Alphabet's revenue.",
    "S&P 500: +1.2%",
])
def test_an_answer_about_search_stays_whole(text):
    assert strip_date_head(text) == text
    for size in (1, 5):
        assert _shown([text[i:i + size] for i in range(0, len(text), size)]) == text


def _quote(**over) -> dict:
    return {"price": 98.0, "pct": -0.02, "regular": 99.0, "basis": "post",
            "as_of": "2026-12-31", **over}


@pytest.fixture
def book(monkeypatch):
    table = pd.DataFrame(
        {"shares": [2.0], "value": [200.0], "cost": [100.0], "pnl": [100.0],
         "pnl_pct": [1.0]}, index=["AAPL"])
    values = pd.DataFrame({"AAPL": [200.0, 198.0]},
                          index=pd.to_datetime(["2026-12-30", "2026-12-31"]))
    monkeypatch.setattr(home.loaders, "positions_table", lambda *a: table)
    monkeypatch.setattr(home.loaders, "basket_values", lambda *a: values)
    monkeypatch.setattr(home, "market_live", lambda ticker: False)
    monkeypatch.setattr(home, "value_weights",
                        lambda tbl: pd.Series(1.0, index=tbl.index))
    monkeypatch.setattr(briefing, "book_sectors", lambda tbl: pd.Series(dtype=float))

    def line(quote: dict, today: date, tmp_path) -> str:
        monkeypatch.setattr(home.loaders, "quotes", lambda tickers: {"AAPL": quote})
        monkeypatch.setattr(clock, "today", lambda: today)
        watchlist = tmp_path / "watchlist.yaml"
        watchlist.write_text("tickers: []\n")
        out = engine.book_snapshot(home.enriched("db", 0.0, "USD"), watchlist)
        return next(row for row in out.splitlines() if row.startswith("- AAPL"))
    return line


def test_an_after_hours_move_comes_with_its_two_halves(book, tmp_path):
    row = book(_quote(), date(2026, 12, 31), tmp_path)
    assert ("session 2026-12-31 incl. after-hours -2.0% "
            "(regular session -1.0%, after-hours alone -1.0%)") in row


def test_a_premarket_move_comes_with_the_session_before_it(book, tmp_path):
    quote = _quote(price=101.0, pct=0.0202, basis="pre", prior=-0.01,
                   as_of="2027-01-04")
    row = book(quote, date(2027, 1, 4), tmp_path)
    assert ("premarket 2027-01-04 +2.0% (regular session before it -1.0%)") in row


def test_a_quote_without_the_regular_price_keeps_the_plain_line(book, tmp_path):
    row = book(_quote(regular=None), date(2026, 12, 31), tmp_path)
    assert row.endswith("session 2026-12-31 incl. after-hours -2.0%")
