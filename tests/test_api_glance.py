"""The dashboard's opening reads: the briefing, the movers, the 52-week edges.

Writing a briefing belongs to `chat/daily/` and staying at a 52-week high is
arithmetic. What is tested here is what these three routes decide:

* the GET reports the card and never writes one — writing is `POST /daily`,
  tested in `test_api_home.py`;
* freshness is not just the calendar: a language switch and a session that has
  since closed both stale a card whose date has not moved;
* a book whose prices do not cover a window reads null, not a flat 0%;
* being *at* an extreme and being 0% away from one are different facts, and the
  second one is not how the first is reported;
* the edges come highs first, then lows, each run nearest its edge first.

Nothing here touches the network: every loader is replaced.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders
from stocks.api.app import app as fastapi_app
from stocks.api.routes import glance
from stocks.loaders.keys import LedgerState
from stocks.views import book_moves, briefing, home
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _cold_caches():
    memos = (
        loaders.stored_action,
        loaders.held_closes,
        loaders.history,
        loaders.basket_values,
        loaders.watchlist_closes,
        loaders.ledger_state,
        loaders.quotes,
        glance.movers_answer,
    )
    for fn in memos:
        fn.cache_clear()
    yield
    for fn in memos:
        fn.cache_clear()


@pytest.fixture(autouse=True)
def _regular_session(monkeypatch):
    """Day figures read close-to-close unless a test shuts the market itself.

    Off-session the route reaches for a quote burst, so without this the day
    window would answer differently before and after 22:00 CET — and would go
    to the network to do it, which this module promises it never does.

    No name is trading on the real clock either: inside New York hours
    `live_frame` asks the quote board for every name live now, so a test
    left on the wall clock read the board on weekday afternoons only.
    """
    monkeypatch.setattr(book_moves, "us_market_open", lambda: True)
    monkeypatch.setattr(book_moves, "market_live", lambda ticker: False)


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    # Both starred: the 52-week scan reads held names plus favourites, and
    # these tests hold nothing.
    paths.watchlist.write_text(
        "watchlist:\n  - ticker: AAPL\n    favorite: true\n"
        "  - ticker: MSFT\n    favorite: true\n"
    )
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    patch_loaders(monkeypatch, "file_mtime", lambda path: 1.0)
    return paths


def today_card(**over) -> dict:
    """A card stamped for whichever action day is current right now."""
    day = briefing.now_day()[1]
    return {
        "day": day.isoformat(),
        "headline": "Two names carry the week",
        "bullets": ["NVDA is 8% of the book", "The dollar gave back 1.2%"],
        "focus": ["NVDA"],
        "as_of": (day - timedelta(days=1)).isoformat(),
        "lang": "en",
        "source": "llm",
        "shape": "mixed",
    } | over


# ------------------------------------------------------------------- the card


def test_the_card_is_reported_never_written(client, account, monkeypatch):
    """A GET never spends an account's model allowance; `POST /daily` does."""
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: {})
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    payload = client.get("/v1/daily", params=WHO, headers=AUTH).json()
    assert payload["headline"] is None
    assert payload["fresh"] is False
    assert payload["action_day"]  # still says which day's card is wanted


def test_a_current_card_reads_fresh(client, account, monkeypatch):
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: today_card())
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    payload = client.get("/v1/daily", params=WHO, headers=AUTH).json()
    assert payload["fresh"] is True
    assert payload["focus"] == ["NVDA"]
    assert payload["source"] == "llm"


def test_a_card_from_before_the_today_sections_is_rewritten_once(
        client, account, monkeypatch):
    """No shape: written before Today had sections, which would leave the
    page without them until tomorrow."""
    patch_loaders(monkeypatch, "stored_action",
                        lambda path, mtime: today_card(shape=""))
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    payload = client.get("/v1/daily", params=WHO, headers=AUTH).json()
    assert payload["fresh"] is False


def _brief(account, text: str) -> str:
    """Save `text` as the account's brief; its signature."""
    from stocks.chat import daily_routines, learnings

    item, _ = learnings.add(account.learnings, text, kind="routine")
    return daily_routines.signature([item])


def test_the_card_reports_its_sections(client, account, monkeypatch):
    """Portfolio rows and chart, each line's section, the brief answered."""
    sig = _brief(account, "how is NVDA doing")
    line = {"symbol": "@BOOK", "currency": "EUR", "dates": ["2026-09-01", "2026-09-29"],
            "values": [100.0, 101.2], "label": "Your portfolio", "index": True}
    card = today_card(
        items=[
            {"key": "alert_hit:AAPL", "kind": "alert_hit", "line": "AAPL crossed 260",
             "tickers": ["AAPL"]},
            {"key": "earnings:NVDA", "kind": "earnings", "line": "NVDA reports Friday",
             "tickers": ["NVDA"]},
        ],
        book={"index": "S&P 500", "currency": "EUR", "chart": [line],
              "rows": [{"window": "day", "pct": 0.8, "amount": 120.0,
                        "index_pct": 0.3}]},
        sections=[{"title": "NVDA", "asks": [1],
                   "lines": [{"key": "brief:0:0", "kind": "", "line": "NVDA at 182.50",
                              "tickers": ["NVDA"]}],
                   "chart": {"window": "1m", "rebased": False, "series": [line]}}],
        brief="written",
        brief_sig=sig,
    )
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: card)
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    payload = client.get("/v1/daily", params=WHO, headers=AUTH).json()
    assert [i["section"] for i in payload["items"]] == ["alerts", "watch"]
    assert payload["book"]["rows"][0]["index_pct"] == 0.3
    assert payload["book"]["chart"][0]["values"] == [100.0, 101.2]
    assert payload["fresh"] is True and payload["brief"] == "written"
    section = payload["sections"][0]
    assert (section["title"], section["asks"]) == ("NVDA", [1])
    assert section["lines"][0]["line"] == "NVDA at 182.50"
    assert section["chart"]["series"][0]["symbol"] == "@BOOK"


def test_a_brief_saved_since_stales_the_card(client, account, monkeypatch):
    """Written for another brief, or for none: the reader asked for a
    different card than the one on file."""
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: today_card())
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    assert client.get("/v1/daily", params=WHO, headers=AUTH).json()["fresh"] is True
    _brief(account, "my insiders")
    assert client.get("/v1/daily", params=WHO, headers=AUTH).json()["fresh"] is False


def test_a_card_from_before_sections_reads_without_them(client, account, monkeypatch):
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: today_card())
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    payload = client.get("/v1/daily", params=WHO, headers=AUTH).json()
    assert payload["book"] is None
    assert payload["sections"] == [] and payload["brief"] == ""


def test_a_language_switch_stales_a_card_whose_date_has_not_moved(
    client, account, monkeypatch
):
    """The card is prose: a reader who just switched to Spanish should not be
    left with yesterday's English briefing until tomorrow."""
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: today_card())
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: {})
    patch_loaders(monkeypatch, "held_printed_closes", lambda db, mtime: {})
    payload = client.get(
        "/v1/daily", params=WHO | {"lang": "es"}, headers=AUTH
    ).json()
    assert payload["fresh"] is False
    assert payload["lang"] == "en"  # what is stored, said plainly


def test_a_session_under_way_does_not_rewrite_the_evening_card(
    client, account, monkeypatch
):
    """The card turns over after the US close, with the day. A European open
    or a live US bar is half a day's figures: the card written from the last
    close still stands under it."""
    day = briefing.now_day()[1]
    patch_loaders(monkeypatch, "stored_action", lambda path, mtime: today_card())
    patch_loaders(
        monkeypatch, "held_closes",
        lambda db, mtime: {
            "AAPL": pd.Series([1.0], index=pd.to_datetime([day.isoformat()]))
        },
    )
    payload = client.get("/v1/daily", params=WHO, headers=AUTH).json()
    assert payload["fresh"] is True


# ----------------------------------------------------------------- the movers


def basket() -> pd.DataFrame:
    """Two positions valued daily at today's shares — what `/movers` measures.

    Values, not closes: the route reads a fixed basket so that money arriving
    inside a window cannot be reported as a gain.
    """
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(40)])
    return pd.DataFrame(
        {
            "AAPL": pd.Series([100.0] * 39 + [110.0], index=index),  # +10% on the day
            "MSFT": pd.Series([200.0] * 39 + [180.0], index=index),  # -10% on the day
        }
    )


def test_the_best_and_worst_names_are_split(client, account, monkeypatch):
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": basket())
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    assert [m["ticker"] for m in payload["gainers"]] == ["AAPL"]
    assert payload["gainers"][0]["pct"] == pytest.approx(0.10)
    assert [m["ticker"] for m in payload["losers"]] == ["MSFT"]
    assert payload["losers"][0]["pct"] == pytest.approx(-0.10)


def test_a_poll_inside_the_minute_is_answered_from_memory(
    client, account, monkeypatch
):
    """Home polls `/movers` once a minute and the quote board's rows live a
    minute, so every poll used to rebuild the answer and ask Yahoo inline. The
    answer is kept whole; a write (new mtime) rebuilds it."""
    built = []

    def frame(db, mtime, base="EUR"):
        built.append(mtime)
        return basket()

    patch_loaders(monkeypatch, "basket_values", frame)
    first = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    again = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    assert again == first
    assert built == [1.0]
    patch_loaders(monkeypatch, "db_mtime", lambda db: 2.0)  # an import landed
    client.get("/v1/movers", params=WHO, headers=AUTH)
    assert built == [1.0, 2.0]


def test_each_side_keeps_its_strongest_names_strongest_first(
    client, account, monkeypatch
):
    """More losers than the card shows: the cut keeps the worst ones, worst
    first — the card flips them to read best to worst, and it can only do that
    if the worst loss is in what it was sent. A flat name is on neither side."""
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(40)])
    drops = {f"L{n}": -n / 100 for n in range(1, glance.SHOWN + 3)}
    frame = pd.DataFrame(
        {
            name: pd.Series([100.0] * 39 + [100.0 * (1 + pct)], index=index)
            for name, pct in (drops | {"UP": 0.05, "FLAT": 0.0}).items()
        }
    )
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": frame)
    payload = client.get(
        "/v1/movers", params=WHO | {"window": "week"}, headers=AUTH
    ).json()
    assert [m["ticker"] for m in payload["gainers"]] == ["UP"]
    losers = [m["ticker"] for m in payload["losers"]]
    worst = sorted(drops, key=drops.get)[: glance.SHOWN]
    assert losers == worst  # L9 … L3: the two mildest are the ones cut
    assert "FLAT" not in losers


def test_all_lifts_the_cut_on_both_sides(client, account, monkeypatch):
    """The card's "show all": every name that moved, still strongest first."""
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(40)])
    moves = {f"L{n}": -n / 100 for n in range(1, glance.SHOWN + 3)}
    moves |= {f"G{n}": n / 100 for n in range(1, glance.SHOWN + 2)} | {"FLAT": 0.0}
    frame = pd.DataFrame(
        {
            name: pd.Series([100.0] * 39 + [100.0 * (1 + pct)], index=index)
            for name, pct in moves.items()
        }
    )
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": frame)
    payload = client.get(
        "/v1/movers", params=WHO | {"window": "week", "all": "true"}, headers=AUTH
    ).json()
    gainers = [m["ticker"] for m in payload["gainers"]]
    losers = [m["ticker"] for m in payload["losers"]]
    assert gainers == sorted((t for t in moves if moves[t] > 0), key=moves.get)[::-1]
    assert losers == sorted((t for t in moves if moves[t] < 0), key=moves.get)
    assert len(gainers) > glance.SHOWN and len(losers) > glance.SHOWN


def test_a_window_nobody_defined_is_refused(client, account, monkeypatch):
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": basket())
    response = client.get(
        "/v1/movers", params=WHO | {"window": "decade"}, headers=AUTH
    )
    assert response.status_code == 422


def test_a_book_with_no_prices_reads_empty_rather_than_flat(
    client, account, monkeypatch
):
    patch_loaders(
        monkeypatch, "basket_values", lambda db, mtime, base="EUR": pd.DataFrame()
    )
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    assert payload["gainers"] == [] and payload["losers"] == []
    assert payload["basket"] is None  # not 0.0, which would read as a flat book


def test_money_paid_in_during_the_window_is_not_a_gain(client, account, monkeypatch):
    """The bug this basket exists for.

    The book's own value history carries contributions, so an import that put
    38k into a 12k book on a Monday read as "+316% this week" with the market
    flat. The week is the book's own money (`money_change`): the value's move
    less what was put in, over the money at stake (`_at_stake`): 240 € made,
    on the 12k there plus the 38.5k put in.
    """
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(10)])
    # One name, up 2% across the week. The book it sits in quadrupled, because
    # money arrived on the last day — a gain on the value alone would report
    # that, and this must not.
    frame = pd.DataFrame({"AAPL": pd.Series([100.0] * 9 + [102.0], index=index)})
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": frame)
    patch_loaders(
        monkeypatch, "history",
        lambda db, mtime, base="EUR": (
            pd.DataFrame(
                {
                    "value": [12_000.0] * 9 + [12_240.0 + 38_500.0],
                    "injected": [6_500.0] * 9 + [45_000.0],
                },
                index=index,
            ),
            None,
            [],
        ),
    )
    payload = client.get(
        "/v1/movers", params=WHO | {"window": "week"}, headers=AUTH
    ).json()
    assert payload["amount"] == pytest.approx(240.0)
    assert payload["basket"] == pytest.approx(240.0 / (12_000.0 + 38_500.0))


def test_the_move_comes_back_as_money_as_well_as_a_percentage(
    client, account, monkeypatch
):
    """A tile that leads with the percentage and chips the same percentage is
    printing one fact twice. The money is what moved; the fraction is what it
    was worth relatively, and the card wants both."""
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": basket())
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    # 300 -> 290 across the two positions.
    assert payload["amount"] == pytest.approx(-10.0)
    assert payload["basket"] == pytest.approx(-10.0 / 300.0)
    assert payload["base"] == "EUR"


def test_a_position_the_basket_cannot_price_is_declared(client, account, monkeypatch):
    """Two names held, one measurable. The percentage is honest about the rows
    it came from only if the ones it left out are countable."""
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": basket())
    patch_loaders(
        monkeypatch, "ledger_state",
        lambda db, mtime, base="EUR", matching="fifo": LedgerState(
            [],
            [SimpleNamespace(ticker=t) for t in ("AAPL", "MSFT", "ORGN")],
            [],
        ),
    )
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    assert payload["positions"] == 3
    assert payload["unpriced"] == 1  # ORGN has no column in the basket


def test_a_shut_market_reads_the_quote_and_not_the_flat_bar(
    client, account, monkeypatch
):
    """The "+0.00% today" a reader gets before the open.

    Outside a session the newest daily bar repeats the last close, so
    close-to-close says the book did not move. The quotes say what it did —
    the live pre/after-hours move, or the last completed session — and the
    answer is dated so nobody reads it as today's.
    """
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(3)])
    flat = pd.DataFrame(
        {
            "AAPL": pd.Series([100.0] * 3, index=index),
            "MSFT": pd.Series([200.0] * 3, index=index),
        }
    )
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": flat)
    monkeypatch.setattr(book_moves, "us_market_open", lambda: False)
    monkeypatch.setattr(book_moves, "market_live", lambda ticker: False)
    patch_loaders(
        monkeypatch, "quotes",
        lambda tickers: {
            "AAPL": {"pct": 0.05, "as_of": "2024-03-01"},
            "MSFT": {"pct": -0.01, "as_of": "2024-03-01"},
        },
    )
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    assert payload["basket"] != 0.0
    # Each name's opening value backed out of its own move: 100/1.05 + 200/0.99.
    opening = 100 / 1.05 + 200 / 0.99
    assert payload["amount"] == pytest.approx(300 - opening)
    assert payload["basket"] == pytest.approx((300 - opening) / opening)
    assert payload["as_of"] == "2024-03-01"
    assert [m["ticker"] for m in payload["gainers"]] == ["AAPL"]


def test_a_premarket_row_reads_the_last_session_plus_the_premarket(
    client, account, monkeypatch
):
    """Before the open a name's day is a few premarket prints, so its row
    compounds yesterday's session with the premarket on top and says it is a
    premarket figure. The book's own day stays the move since the last close."""
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(3)])
    flat = pd.DataFrame(
        {
            "AAPL": pd.Series([100.0] * 3, index=index),
            "MSFT": pd.Series([200.0] * 3, index=index),
        }
    )
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": flat)
    monkeypatch.setattr(book_moves, "us_market_open", lambda: False)
    monkeypatch.setattr(book_moves, "market_live", lambda ticker: False)
    patch_loaders(
        monkeypatch, "quotes",
        lambda tickers: {
            # Up 2% yesterday, up 1% more before the bell.
            "AAPL": {"pct": 0.01, "prior": 0.02, "session": "pre"},
            # Closed (a foreign listing): the last session alone, as before.
            "MSFT": {"pct": -0.01, "session": None},
        },
    )
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    (aapl,) = payload["gainers"]
    assert aapl["pct"] == pytest.approx(1.02 * 1.01 - 1)
    assert aapl["premarket"] is True
    (msft,) = payload["losers"]
    assert msft["pct"] == pytest.approx(-0.01)
    assert msft["premarket"] is False
    opening = 100 / 1.01 + 200 / 0.99
    assert payload["basket"] == pytest.approx((300 - opening) / opening)


def test_a_premarket_row_also_carries_the_premarket_alone(
    client, account, monkeypatch
):
    """The card's "pre only" reading needs the morning by itself, and which of
    the other names are moving right now: a name in its own session keeps its
    figure there, one whose market is shut has nothing to show."""
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(3)])
    flat = pd.DataFrame(
        {
            "AAPL": pd.Series([100.0] * 3, index=index),
            "NOPRIOR": pd.Series([100.0] * 3, index=index),
            "MSFT": pd.Series([200.0] * 3, index=index),
            "SAN.MC": pd.Series([50.0, 50.0, 51.0], index=index),
        }
    )
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": flat)
    monkeypatch.setattr(book_moves, "us_market_open", lambda: False)
    open_now = lambda ticker: ticker == "SAN.MC"  # noqa: E731
    monkeypatch.setattr(book_moves, "market_live", open_now)
    monkeypatch.setattr(glance, "market_live", open_now)
    patch_loaders(
        monkeypatch, "quotes",
        lambda tickers: {
            "AAPL": {"pct": 0.01, "prior": 0.02, "session": "pre"},
            # A premarket print with no session before it to compound.
            "NOPRIOR": {"pct": 0.03, "prior": None, "session": "pre"},
            # No premarket print: yesterday's session, nothing of this morning.
            "MSFT": {"pct": -0.01, "session": None},
        },
    )
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    rows = {m["ticker"]: m for m in payload["gainers"] + payload["losers"]}
    assert rows["AAPL"]["pre_pct"] == pytest.approx(0.01)
    assert rows["AAPL"]["pct"] == pytest.approx(1.02 * 1.01 - 1)
    assert rows["NOPRIOR"]["pre_pct"] == pytest.approx(0.03)
    assert rows["NOPRIOR"]["premarket"] is False
    assert rows["MSFT"]["pre_pct"] is None
    assert rows["MSFT"]["in_session"] is False
    assert rows["SAN.MC"]["pre_pct"] is None
    assert rows["SAN.MC"]["in_session"] is True
    week = client.get("/v1/movers", params=WHO | {"window": "week"}, headers=AUTH)
    assert all(
        m["pre_pct"] is None and m["in_session"] is None
        for m in week.json()["gainers"] + week.json()["losers"]
    )


def test_a_live_session_leaves_the_bars_alone(client, account, monkeypatch):
    """Inside the session the bars already track the live price, so reaching
    for a quote would cost a request to be told what the frame says."""
    called = []
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": basket())
    patch_loaders(monkeypatch, "quotes", lambda tickers: called.append(tickers) or {})
    payload = client.get("/v1/movers", params=WHO, headers=AUTH).json()
    assert called == []
    assert payload["gainers"][0]["pct"] == pytest.approx(0.10)


def test_a_longer_window_never_reads_a_quote(client, account, monkeypatch):
    """A week is close-to-close by construction — there is no live figure for
    it, and last night's quote is not one."""
    called = []
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": basket())
    monkeypatch.setattr(book_moves, "us_market_open", lambda: False)
    patch_loaders(monkeypatch, "quotes", lambda tickers: called.append(tickers) or {})
    client.get("/v1/movers", params=WHO | {"window": "week"}, headers=AUTH)
    assert called == []


# --------------------------------------------------------------- the extremes


def year(last_aapl: float, last_msft: float) -> dict[str, pd.Series]:
    index = pd.to_datetime([date(2024, 1, 1) + timedelta(days=i) for i in range(60)])
    return {
        "AAPL": pd.Series([100.0] * 59 + [last_aapl], index=index),
        "MSFT": pd.Series([200.0] * 59 + [last_msft], index=index),
    }


def test_a_name_at_its_high_is_reported_without_a_distance(
    client, account, monkeypatch
):
    """At or beyond the edge is a different fact from 0% away from it."""
    patch_loaders(monkeypatch, "watchlist_closes", lambda tickers: year(140.0, 200.0))
    payload = client.get("/v1/extremes", params=WHO, headers=AUTH).json()
    by_ticker = {e["ticker"]: e for e in payload["extremes"]}
    assert by_ticker["AAPL"]["edge"] == "high"
    assert by_ticker["AAPL"]["distance"] is None


def test_a_name_just_under_its_high_carries_how_far(client, account, monkeypatch):
    patch_loaders(monkeypatch, "watchlist_closes", lambda tickers: year(99.0, 150.0))
    payload = client.get("/v1/extremes", params=WHO, headers=AUTH).json()
    by_ticker = {e["ticker"]: e for e in payload["extremes"]}
    assert by_ticker["AAPL"]["edge"] == "high"
    assert by_ticker["AAPL"]["distance"] == pytest.approx(-0.01)
    assert by_ticker["MSFT"]["edge"] == "low"


def test_highs_come_before_lows(client, account, monkeypatch):
    """AAPL at its low sorts first by name; the highs lead anyway."""
    patch_loaders(monkeypatch, "watchlist_closes", lambda tickers: year(80.0, 250.0))
    payload = client.get("/v1/extremes", params=WHO, headers=AUTH).json()
    assert [(e["ticker"], e["edge"]) for e in payload["extremes"]] == [
        ("MSFT", "high"),
        ("AAPL", "low"),
    ]


def test_each_run_starts_nearest_its_edge():
    """At the edge, then 0.5% off, then 1.5% off — whatever the names sort to."""
    year = {
        "AAA": [100.0, 98.5],
        "BBB": [100.0, 101.0],
        "CCC": [100.0, 99.5],
    }
    rows = home.scan_extremes(("AAA", "BBB", "CCC"), year)
    assert [ticker for ticker, *_ in rows] == ["BBB", "CCC", "AAA"]


def test_a_name_in_the_middle_of_its_range_is_not_reported(
    client, account, monkeypatch
):
    index = pd.to_datetime([date(2024, 1, 1) + timedelta(days=i) for i in range(60)])
    middle = pd.Series([50.0] + [100.0] * 58 + [75.0], index=index)
    patch_loaders(monkeypatch, "watchlist_closes", lambda tickers: {"AAPL": middle})
    payload = client.get("/v1/extremes", params=WHO, headers=AUTH).json()
    assert payload["extremes"] == []


def test_a_held_name_is_scanned_even_off_the_watchlist(client, account, monkeypatch):
    """`home.py` scans held ∪ favourites — a position nobody starred included."""
    patch_loaders(monkeypatch, "held", lambda db, mtime: ("NVDA",))
    asked = []

    def closes(tickers):
        asked.append(tickers)
        return year(120.0, 150.0) | {"NVDA": year(140.0, 0)["AAPL"]}

    patch_loaders(monkeypatch, "watchlist_closes", closes)
    payload = client.get("/v1/extremes", params=WHO, headers=AUTH).json()
    assert {e["ticker"] for e in payload["extremes"]} >= {"NVDA"}
    assert payload["scanned"] == 3
    assert "NVDA" in asked[0], "one download, the held name riding along"


def test_crypto_and_unstarred_names_are_not_scanned(client, account, monkeypatch):
    account.watchlist.write_text(
        "watchlist:\n  - ticker: AAPL\n  - ticker: BTC-EUR\n    favorite: true\n"
    )
    patch_loaders(
        monkeypatch, "watchlist_closes", lambda tickers: pytest.fail("nothing to scan")
    )
    payload = client.get("/v1/extremes", params=WHO, headers=AUTH).json()
    assert payload == {"extremes": [], "scanned": 0}


def test_a_shut_name_the_quote_burst_missed_is_waiting_not_flat(
    client, account, monkeypatch
):
    """A cold quote board before the US open: the burst came back with one
    name of three. The others' newest row is yesterday's close carried onto a
    day they have not traded (crypto and Europe gave the frame a row today),
    so close-to-close read 0 % — on neither side of the tally and dragging
    the book's day toward flat. "1 up · 6 down" on a 47-name book.

    A shut name whose own bar is today's (a Paris listing after its close)
    still has a real move, quote or not; only the carried bar is unknown."""
    days = [date(2024, 3, 1) + timedelta(days=i) for i in range(3)]
    index = pd.to_datetime(days)
    frame = pd.DataFrame(
        {
            "AAPL": pd.Series([100.0] * 3, index=index),
            "MSFT": pd.Series([200.0] * 3, index=index),
            "RMS.PA": pd.Series([50.0, 50.0, 51.0], index=index),
            "BTC-EUR": pd.Series([10.0, 10.0, 9.0], index=index),
        }
    )
    closes = {
        "AAPL": pd.Series([100.0, 100.0], index=index[:2]),
        "MSFT": pd.Series([200.0, 200.0], index=index[:2]),
        "RMS.PA": pd.Series([50.0, 50.0, 51.0], index=index),
        "BTC-EUR": pd.Series([10.0, 10.0, 9.0], index=index),
    }
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": frame)
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: closes)
    monkeypatch.setattr(book_moves, "us_market_open", lambda: False)
    live = lambda ticker: ticker == "BTC-EUR"  # noqa: E731
    monkeypatch.setattr(book_moves, "market_live", live)
    monkeypatch.setattr(glance, "market_live", live)
    patch_loaders(
        monkeypatch, "quotes",
        lambda tickers: {"MSFT": {"pct": -0.01, "session": None}}
        if "MSFT" in tickers else {},
    )
    payload = client.get(
        "/v1/movers", params=WHO | {"all": "true"}, headers=AUTH
    ).json()
    rows = {m["ticker"]: m["pct"] for m in payload["gainers"] + payload["losers"]}
    assert set(rows) == {"MSFT", "RMS.PA", "BTC-EUR"}
    assert rows["RMS.PA"] == pytest.approx(0.02)
    assert payload["waiting"] == 1
    # The book's day is measured over the names it has a move for: AAPL's
    # 100 is in neither side of it rather than in both at 0 %.
    opening = 200 / 0.99 + 50 + 10
    assert payload["amount"] == pytest.approx(200 + 51 + 9 - opening)
    assert payload["basket"] == pytest.approx((260 - opening) / opening)


def test_the_book_moves_recipe_leaves_the_missed_name_out_too(monkeypatch):
    """Home's tile and the daily card read the day off one recipe; the card
    cannot keep the carried 0 % the tile dropped."""
    index = pd.to_datetime([date(2024, 3, 1) + timedelta(days=i) for i in range(3)])
    frame = pd.DataFrame(
        {
            "AAPL": pd.Series([100.0] * 3, index=index),
            "BTC-EUR": pd.Series([10.0, 10.0, 9.0], index=index),
        }
    )
    closes = {
        "AAPL": pd.Series([100.0, 100.0], index=index[:2]),
        "BTC-EUR": pd.Series([10.0, 10.0, 9.0], index=index),
    }
    patch_loaders(monkeypatch, "basket_values", lambda db, mtime, base="EUR": frame)
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: closes)
    patch_loaders(
        monkeypatch, "history", lambda db, mtime, base="EUR": (pd.DataFrame(), None)
    )
    monkeypatch.setattr(book_moves, "us_market_open", lambda: False)
    monkeypatch.setattr(book_moves, "market_live", lambda t: t == "BTC-EUR")
    patch_loaders(monkeypatch, "quotes", lambda tickers: {})
    amount, pct = book_moves.moves("book.db", 1.0, "EUR")["day"]
    assert amount == pytest.approx(-1.0)
    assert pct == pytest.approx(-0.10)
