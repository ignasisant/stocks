"""The comparison card: several listings rebased to one day, in one currency.

`analysis.compare` is the arithmetic — the axis, the carry across another
market's holiday, the conversion before the rebase. The route on top promises
the rest: the indices when nothing is asked, the subject never twice, a name
with no price or no rate left off and named, never drawn in the wrong money.

Nothing here touches the network — every loader is replaced.
"""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.analysis import compare
from stocks.analysis import portfolio as portfolio_mod
from stocks.api.app import app as fastapi_app
from stocks.api.routes import ticker as ticker_route
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def series(days: list[str], values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.DatetimeIndex(days))


# --------------------------------------------------------------- arithmetic


def test_each_line_starts_at_zero_and_reads_as_a_fraction():
    axis = pd.DatetimeIndex(["2026-01-05", "2026-01-06", "2026-01-07"])
    out = compare.lines({"A": series(list(map(str, axis.date)), [10, 11, 15])}, {}, axis)
    assert out["A"] == pytest.approx([0.0, 0.1, 0.5])


def test_another_markets_holiday_is_carried_not_dropped():
    """A US holiday under a European subject: SPY has no bar that day, and
    reads its last close rather than leaving a hole in the line."""
    axis = pd.DatetimeIndex(["2026-01-05", "2026-01-06", "2026-01-07"])
    spy = series(["2026-01-02", "2026-01-05", "2026-01-07"], [100, 110, 121])
    out = compare.lines({"SPY": spy}, {}, axis)
    assert out["SPY"] == pytest.approx([0.0, 0.0, 0.1])


def test_a_line_opens_on_the_axis_day_from_the_close_before_it():
    """The window's first day can be a session the other market did not
    trade: its line starts from the close it last had, not a day late."""
    axis = pd.DatetimeIndex(["2026-01-06", "2026-01-07"])
    other = series(["2026-01-02", "2026-01-07"], [50, 55])
    assert compare.lines({"X": other}, {}, axis)["X"] == pytest.approx([0.0, 0.1])


def test_a_late_listing_starts_where_its_history_does():
    axis = pd.DatetimeIndex(["2026-01-05", "2026-01-06", "2026-01-07"])
    ipo = series(["2026-01-06", "2026-01-07"], [20, 30])
    out = compare.lines({"IPO": ipo}, {}, axis)
    assert out["IPO"][0] is None
    assert out["IPO"][1:] == pytest.approx([0.0, 0.5])


def test_the_currency_moves_the_line_before_the_rebase():
    """Flat in dollars, up 10 % in euros when the dollar gains 10 %: the
    reader's money is what moved."""
    axis = pd.DatetimeIndex(["2026-01-05", "2026-01-06"])
    flat = series(["2026-01-05", "2026-01-06"], [100, 100])
    rate = pd.Series([0.9, 0.99], index=axis)
    assert compare.lines({"SPY": flat}, {"SPY": rate}, axis)["SPY"] == pytest.approx(
        [0.0, 0.1]
    )


def test_a_name_with_no_closes_is_left_out():
    axis = pd.DatetimeIndex(["2026-01-05", "2026-01-06"])
    assert compare.lines({"GONE": pd.Series(dtype=float)}, {}, axis) == {}


def test_zoned_bars_land_on_their_own_calendar_day():
    stamps = pd.DatetimeIndex(["2026-01-05 00:00", "2026-01-06 00:00"]).tz_localize(
        "America/New_York"
    )
    assert list(compare.day_index(stamps).strftime("%Y-%m-%d")) == [
        "2026-01-05",
        "2026-01-06",
    ]


# -------------------------------------------------------------------- route

DAYS = ["2026-01-05", "2026-01-06", "2026-01-07"]


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("API_TOKEN", TOKEN)
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: ESTC\n")
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)

    closes = {
        "ESTC": [10.0, 11.0, 12.0],
        "SPY": [100.0, 101.0, 102.0],
        "QQQ": [200.0, 210.0, 220.0],
        "EEM": [40.0, 40.0, 44.0],
        "XLK": [50.0, 55.0, 60.0],
        "MDB": [300.0, 290.0, 310.0],
        "SAN.MC": [5.0, 5.5, 6.0],
        "ODD.XX": [1.0, 1.0, 1.0],
    }
    patch_loaders(
        monkeypatch, "price_bars",
        lambda t, label: pd.DataFrame({"Close": closes[t]}, index=pd.DatetimeIndex(DAYS)),
    )

    def bar_closes(t, label):
        if t not in closes:
            return pd.Series(dtype=float)
        return series(DAYS, closes[t])

    patch_loaders(monkeypatch, "bar_closes", bar_closes)
    monkeypatch.setattr(
        ticker_route,
        "listing_currencies",
        lambda names: {n: {"SAN.MC": "EUR", "ODD.XX": None}.get(n, "USD") for n in names},
    )
    monkeypatch.setattr(
        portfolio_mod,
        "fx_frame",
        lambda currencies, index, base="EUR": {
            c: pd.Series(1.0, index=pd.DatetimeIndex(index))
            for c in currencies
            if c == "USD"
        },
    )
    monkeypatch.setattr(ticker_route, "_sector_of", lambda t: "Technology")
    patch_loaders(monkeypatch, "related", lambda t: ("MDB", "BTC-USD"))
    patch_loaders(monkeypatch, "sec_title", lambda t: {"ESTC": "Elastic N.V."}.get(t))


def ask(client, symbol="ESTC", **params):
    return client.get(
        f"/v1/ticker/{symbol}/compare",
        params={"account": EMAIL, "base": "EUR", **params},
        headers=AUTH,
    )


def test_nothing_asked_draws_the_index_the_sector_and_rivals(client):
    body = ask(client).json()
    assert [(line["ticker"], line["role"]) for line in body["lines"]] == [
        ("ESTC", "subject"),
        ("SPY", "index"),
        ("XLK", "sector"),
        ("MDB", "peer"),
    ]
    assert body["dates"] == DAYS and body["base"] == "EUR"
    assert body["lines"][0]["points"] == pytest.approx([0.0, 0.1, 0.2])
    assert body["lines"][0]["name"] == "Elastic N.V."


def test_the_opening_lines_take_a_few_rivals_not_every_chip(client, monkeypatch):
    many = tuple(f"P{i}" for i in range(9))
    patch_loaders(monkeypatch, "related", lambda t: many)
    body = ask(client).json()
    assert body["missing"] == list(many[: compare.OPENING_PEERS])


def test_the_picker_offers_the_sector_etf_and_related_names_but_no_coins(client):
    offered = [(o["ticker"], o["role"]) for o in ask(client).json()["offered"]]
    assert offered == [
        ("SPY", "index"),
        ("XLK", "sector"),
        ("MDB", "peer"),
    ]


def test_the_chips_offer_a_handful_of_peers_not_yahoos_whole_list(client, monkeypatch):
    many = tuple(f"P{i}" for i in range(9))
    patch_loaders(monkeypatch, "related", lambda t: many)
    peers = [o["ticker"] for o in ask(client).json()["offered"] if o["role"] == "peer"]
    assert peers == list(many[: compare.OFFERED_PEERS])


def test_asked_names_keep_their_order_and_the_subject_is_never_doubled(client):
    body = ask(client, **{"with": "xlk, estc,SAN.MC,xlk"}).json()
    assert [(line["ticker"], line["role"]) for line in body["lines"]] == [
        ("ESTC", "subject"),
        ("XLK", "sector"),
        ("SAN.MC", "pick"),
    ]


def test_an_empty_with_draws_the_subject_alone(client):
    assert [line["ticker"] for line in ask(client, **{"with": ""}).json()["lines"]] == [
        "ESTC"
    ]


def test_no_price_or_no_currency_is_named_not_drawn(client):
    """`ODD.XX` has no currency anyone could convert, `NOPE` no history: a line
    in the wrong money would read as a return it never made."""
    body = ask(client, **{"with": "SPY,ODD.XX,NOPE"}).json()
    assert [line["ticker"] for line in body["lines"]] == ["ESTC", "SPY"]
    assert body["missing"] == ["ODD.XX", "NOPE"]


def test_a_currency_without_a_rate_is_left_off(client):
    body = client.get(
        "/v1/ticker/ESTC/compare",
        params={"account": EMAIL, "base": "GBP", "with": "SAN.MC"},
        headers=AUTH,
    ).json()
    # The fake rate table knows USD only: euros cannot reach pounds here.
    assert [line["ticker"] for line in body["lines"]] == ["ESTC"]
    assert body["missing"] == ["SAN.MC"]


def test_at_most_six_names_beside_the_subject(client):
    many = ",".join(f"N{i}" for i in range(10))
    body = ask(client, **{"with": many}).json()
    assert len(body["missing"]) == compare.MAX_OTHERS


def test_an_intraday_range_is_refused(client):
    assert ask(client, range="1d").status_code == 422


def _first_buy(monkeypatch, day):
    """The book's first buy, as `ledger_state` would replay it."""
    buy = Transaction(date=day, ticker="ESTC", action="buy", quantity=1, price=10)
    state = type("State", (), {"txs": [buy]})
    patch_loaders(monkeypatch, "ledger_state", lambda db, mtime, *a, **k: state)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 0.0)


def test_inception_opens_on_the_books_first_buy(client, monkeypatch):
    """The comparison that cannot forgive what the picks lost before a later
    window opened: from the first session on or after the first buy."""
    _first_buy(monkeypatch, DAYS[1])
    asked = []
    patch_loaders(
        monkeypatch, "price_bars",
        lambda t, label: asked.append(label)
        or pd.DataFrame({"Close": [10.0, 11.0, 12.0]}, index=pd.DatetimeIndex(DAYS)),
    )
    body = ask(client, range="inception").json()
    assert body["range"] == "inception" and body["since"] == DAYS[1]
    assert body["dates"] == DAYS[1:]
    assert body["lines"][0]["points"] == pytest.approx([0.0, 12.0 / 11.0 - 1])
    # A named download that reaches back that far, never the label itself.
    assert asked and asked[0] in ("1y", "2y", "5y", "max")


def test_inception_without_a_book_is_the_year(client, monkeypatch):
    patch_loaders(
        monkeypatch, "ledger_state",
        lambda *a, **k: type("State", (), {"txs": []}),
    )
    patch_loaders(monkeypatch, "db_mtime", lambda db: 0.0)
    body = ask(client, range="inception").json()
    assert body["range"] == "1y" and body["since"] is None
    assert body["dates"] == DAYS


# ------------------------------------------------------- review's windows

ANCHOR = pd.Timestamp("2026-10-16")


def test_a_window_reads_the_close_on_or_before_its_first_day():
    """Each window opens a day after a close: that close is the one read."""
    closes = series(
        ["2024-10-15", "2025-10-15", "2026-04-15", "2026-09-15", "2026-10-16"],
        [50, 60, 80, 90, 99],
    )
    out = compare.window_returns(closes, None, ANCHOR)
    assert out["1m"] == pytest.approx(0.1)
    assert out["6m"] == pytest.approx(99 / 80 - 1)
    assert out["1y"] == pytest.approx(99 / 60 - 1)
    assert out["2y"] == pytest.approx(99 / 50 - 1)


def test_a_listing_younger_than_the_window_has_no_return_for_it():
    closes = series(["2026-01-02", "2026-10-15"], [10, 12])
    out = compare.window_returns(closes, None, ANCHOR)
    assert out["6m"] == pytest.approx(0.2)
    assert out["1y"] is None and out["2y"] is None


def test_a_window_return_is_in_the_readers_money():
    axis = compare.window_axis(ANCHOR)
    flat = pd.Series(100.0, index=axis)
    rate = pd.Series([0.8, 0.8, 0.8, 0.9, 1.0], index=axis)
    out = compare.window_returns(flat, rate, ANCHOR)
    assert out["2y"] == pytest.approx(0.25)
    assert out["1m"] == pytest.approx(1 / 0.9 - 1)


def test_a_window_opens_on_the_first_session_on_or_after_its_day():
    """`history.shape`'s cut, so a column and the plan's chart read one close."""
    sessions = pd.bdate_range(end=ANCHOR, periods=600)
    days = compare.window_days(ANCHOR, sessions)
    assert days["6m"] == pd.Timestamp("2026-04-16")  # a Thursday: itself
    saturday = compare.window_days(pd.Timestamp("2026-08-15"), sessions)
    # 2026-07-15 is a Wednesday; 2026-02-15 a Sunday, so the Monday after.
    assert saturday["1m"] == pd.Timestamp("2026-07-15")
    assert saturday["6m"] == pd.Timestamp("2026-02-16")


# --------------------------------------------------------- review's route


@pytest.fixture
def returns_offline(monkeypatch):
    from stocks.views import review as review_route

    # SPY's sessions: weekdays up to a Friday, so a window opening on a weekend
    # moves to the Monday, as the price chart starts it.
    sessions = pd.bdate_range(end=ANCHOR, periods=600)
    patch_loaders(
        monkeypatch, "bar_closes", lambda t, label: pd.Series(1.0, index=sessions)
    )
    # Oldest first: 2y, the trail's 18m step, 1y, 6m, 1m, the last session.
    closes = {
        "ESTC": [100.0, 65.0, 100.0, 100.0, 100.0, 130.0],
        "SPY": [100.0, 100.0, 100.0, 100.0, 100.0, 110.0],
        "XLK": [100.0, 100.0, 100.0, 100.0, 100.0, 120.0],
        "SAN.MC": [5.0, 5.0, 5.0, 5.0, 5.0, 6.0],
    }
    patch_loaders(
        monkeypatch, "window_closes",
        lambda t, days: (
            pd.Series(closes[t], index=pd.DatetimeIndex(days.split(",")))
            if t in closes
            else pd.Series(dtype=float)
        ),
    )
    monkeypatch.setattr(
        review_route,
        "listing_currencies",
        lambda names: {n: {"SAN.MC": "EUR"}.get(n, "USD") for n in names},
    )
    monkeypatch.setattr(
        review_route,
        "profile",
        lambda s: {
            "sector": "Technology" if s == "ESTC" else None,
            "country": None,
            "currency": None,
        },
    )
    monkeypatch.setattr(review_route, "_metrics", lambda s: TRAIL_METRICS.get(s))
    monkeypatch.setattr(review_route, "_history", lambda s: [])


# A mature name the engine scores on both axes.
TRAIL_METRICS = {
    "ESTC": {
        "pe_fwd": 32.0, "fcf_yield": 0.03, "ev_ebitda": 26.0, "ev": 3e10,
        "market_cap": 2.8e10, "roic": 0.25, "op_margin": 0.2, "moat": 70.0,
    },
}


def ask_returns(client, names):
    return client.get(
        "/v1/review/returns",
        params={"account": EMAIL, "base": "EUR", "names": names},
        headers=AUTH,
    )


def test_each_name_comes_with_the_index_and_its_sectors_etf(client, returns_offline):
    body = ask_returns(client, "estc,SAN.MC,NOPE").json()
    rows = {row["ticker"]: row for row in body["names"]}
    assert list(rows) == ["ESTC", "SAN.MC"]
    assert rows["ESTC"]["returns"]["1y"] == pytest.approx(0.3)
    assert rows["ESTC"]["sector_etf"] == "XLK"
    assert rows["SAN.MC"]["sector_etf"] is None
    assert [b["ticker"] for b in body["benchmarks"]] == ["SPY", "XLK"]
    assert body["benchmarks"][0]["returns"]["2y"] == pytest.approx(0.1)
    assert body["missing"] == ["NOPE"] and body["pending"] == 0
    assert body["as_of"] == "2026-10-16"  # SPY's last session


def test_a_name_that_is_not_a_ticker_is_refused(client, returns_offline):
    assert ask_returns(client, "ESTC,../etc").status_code == 422


def test_a_name_comes_with_where_it_sat_on_the_map_a_window_ago(client, returns_offline):
    """ESTC is up 30% over every window: the same business at the lower
    price it had then read cheaper, and the benchmarks carry no trail."""
    from stocks.analysis import review

    body = ask_returns(client, "ESTC,SAN.MC").json()
    rows = {row["ticker"]: row for row in body["names"]}
    now = review.score(TRAIL_METRICS["ESTC"])
    then = rows["ESTC"]["then"]
    assert set(then) == {"1m", "6m", "1y", "18m", "2y"}
    assert then["1y"]["source"] == "price"
    assert then["1y"]["cheapness"] > now.cheapness
    assert rows["SAN.MC"]["then"] == {}  # no KPIs, no place on the map
    assert all(b["then"] == {} for b in body["benchmarks"])


def test_the_trail_steps_half_a_year_but_the_columns_do_not(client, returns_offline):
    """ESTC doubled from its 18m step: that step reads cheaper than the 2y
    window it sits inside, and no return column is cut at 18 months."""
    row = ask_returns(client, "ESTC").json()["names"][0]
    assert set(row["returns"]) == {"1m", "6m", "1y", "2y"}
    assert row["then"]["18m"]["cheapness"] > row["then"]["2y"]["cheapness"]


def test_a_recorded_score_beats_the_price_replay(client, returns_offline):
    from datetime import date

    from stocks.data import score_history

    score_history.record({"ESTC": (40.0, 80.0)}, date(2025, 10, 14))
    then = ask_returns(client, "ESTC").json()["names"][0]["then"]
    assert then["1y"] == {"quality": 40.0, "cheapness": 80.0, "source": "record"}
    assert then["6m"]["source"] == "price"


def test_a_past_filing_places_the_name_on_its_business_then(
    client, returns_offline, monkeypatch
):
    """A year ago ESTC's last filing showed a weaker business: the 1y point
    moves today's score by what that filing at that price reads against
    today's filings, and a window older than every filing keeps the replay."""
    from stocks.analysis import review
    from stocks.views import review as review_route

    weaker = {**TRAIL_METRICS["ESTC"], "roic": 0.08, "op_margin": 0.05}
    entry = {"filed": "2025-06-01", "then": weaker, "base": TRAIL_METRICS["ESTC"]}
    monkeypatch.setattr(review_route, "_history", lambda s: [entry])
    then = ask_returns(client, "ESTC").json()["names"][0]["then"]
    now = review.score(TRAIL_METRICS["ESTC"])
    past = review.score(review.at_price(weaker, 1 / 1.3))
    assert then["1y"]["source"] == "filings"
    assert then["1y"]["quality"] == pytest.approx(round(past.quality, 1), abs=0.1)
    assert then["1y"]["quality"] < now.quality
    assert then["2y"]["source"] == "price"


def test_a_slow_book_keeps_its_foreign_names(client, returns_offline, monkeypatch):
    """Downloads that outlast the budget leave names pending, never the ones
    that landed without a currency: 16 of 86 came back "missing" with their
    closes in hand (prod 2026-12-28)."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from stocks import loaders
    from stocks.views import review as view

    fetch, gate = loaders.window_closes, threading.Event()

    def closes(ticker, days):
        if ticker.startswith("SLOW"):
            gate.wait(10)
            return pd.Series(dtype=float)
        return fetch(ticker, days)

    patch_loaders(monkeypatch, "window_closes", closes)
    monkeypatch.setattr(view, "GATHER_BUDGET_S", 0.5)
    # Its own pool, emptied before the patches come off: half of these lookups
    # are still queued when the answer is out, and on the shared pool they ran
    # the real loader inside whichever test came next.
    pool = ThreadPoolExecutor(max_workers=6)
    monkeypatch.setattr(view, "_RETURNS_POOL", pool)
    slow = [f"SLOW{i}" for i in range(12)]
    try:
        body = ask_returns(client, ",".join(["SAN.MC", *slow])).json()
    finally:
        gate.set()
        pool.shutdown(wait=True)
    assert [row["ticker"] for row in body["names"]] == ["SAN.MC"]
    assert body["pending"] == len(slow)
    assert body["missing"] == []


def test_a_funds_accounts_are_never_asked_for(client, returns_offline, monkeypatch):
    from stocks.views import review as view

    asked: list[str] = []
    monkeypatch.setattr(view, "_kind", lambda s: "equity_fund" if s == "SPY" else "stock")
    monkeypatch.setattr(view, "_metrics", lambda s: asked.append(s))
    monkeypatch.setattr(view, "_history", lambda s: asked.append(s) or [])
    ask_returns(client, "ESTC,SPY")
    assert set(asked) == {"ESTC"}


# --------------------------------------------------------- the closes' memo


@pytest.fixture
def downloads(monkeypatch):
    """Yahoo's five years, counted; `answer[0]` is what it sends."""
    from stocks import loaders
    from stocks.data import fetch

    days = pd.bdate_range("2026-10-01", "2026-10-16")
    answer = [pd.DataFrame({"Close": range(len(days))}, index=days, dtype=float)]
    asked: list[str] = []
    monkeypatch.setattr(
        fetch, "fetch_history", lambda t, **kw: asked.append(t) or answer[0]
    )
    clock = [10_000.0]
    monkeypatch.setattr("stocks.cache.time.monotonic", lambda: clock[0])
    loaders.window_closes.cache_clear()
    yield asked, answer, clock
    loaders.window_closes.cache_clear()


@pytest.mark.parametrize(("today", "again"), [("2026-10-17", 0), ("2026-10-16", 1)])
def test_closes_of_days_that_are_over_last_the_morning(
    downloads, monkeypatch, today, again
):
    from stocks import loaders

    asked, _, clock = downloads
    patch_loaders(monkeypatch, "new_york_today", lambda: today)
    first = loaders.window_closes("ESTC", "2026-10-01,2026-10-16")
    asked.clear()
    clock[0] += 5 * 3600
    assert loaders.window_closes("ESTC", "2026-10-01,2026-10-16").equals(first)
    assert len(asked) == again


def test_a_blank_answer_is_not_kept_all_morning(downloads, monkeypatch):
    from stocks import loaders

    asked, answer, clock = downloads
    good, answer[0] = answer[0], pd.DataFrame()
    patch_loaders(monkeypatch, "new_york_today", lambda: "2026-10-17")
    for _ in range(2):  # remembered for the prices' own ttl, asked once
        assert loaders.window_closes("ESTC", "2026-10-16").empty
    assert len(asked) == 1
    answer[0] = good
    clock[0] += 5 * 3600
    assert len(loaders.window_closes("ESTC", "2026-10-16")) == 1


# ------------------------------------------------------------- the warm-up


@pytest.fixture
def book(returns_offline, monkeypatch, tmp_path):
    """A book of SAN.MC with ESTC and its own holding on the watchlist, and
    every close asked for, as (name, days)."""
    from types import SimpleNamespace

    from stocks import loaders

    fetch = loaders.window_closes
    asked: list[tuple[str, str]] = []
    patch_loaders(
        monkeypatch, "window_closes", lambda t, d: asked.append((t, d)) or fetch(t, d)
    )
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    patch_loaders(
        monkeypatch,
        "ledger_state",
        lambda db, m, c: SimpleNamespace(positions=[SimpleNamespace(ticker="SAN.MC")]),
    )
    patch_loaders(monkeypatch, "display_symbol", lambda t: t)
    watchlist = tmp_path / "watchlist.yaml"
    watchlist.write_text("watchlist:\n  - ticker: ESTC\n  - ticker: SAN.MC\n")
    return watchlist, asked


def test_the_warm_up_asks_exactly_what_the_page_will(client, book, monkeypatch):
    from stocks.views import review as view

    watchlist, asked = book
    patch_loaders(monkeypatch, "new_york_today", lambda: "2026-10-17")
    assert view.warm_returns("book.db", watchlist, "EUR", 5) == 4
    warmed = set(asked)
    asked.clear()
    ask_returns(client, "SAN.MC,ESTC")
    assert warmed == set(asked)


def test_the_warm_up_waits_for_the_day_to_be_over(book, monkeypatch):
    from stocks.views import review as view

    watchlist, asked = book
    patch_loaders(monkeypatch, "new_york_today", lambda: "2026-10-16")
    assert view.warm_returns("book.db", watchlist, "EUR", 5) is None
    assert asked == []
