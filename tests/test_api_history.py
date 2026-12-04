"""The book's daily path over HTTP, and the file it can be taken away as.

The arithmetic is already covered — test_portfolio.py owns `book_history`,
`injected_vs_value` and `time_weighted_returns`, and test_exports.py owns the
CSV. What is tested here is what the API layer promises on top of them:

* the window is clipped *and the return rebased* on the server, because those
  two are not the same operation and a client that sliced locally would draw a
  one-month chart starting at last year's cumulative return;
* a day whose return could not be taken is null, never zero — including the
  book's very first day, which has no prior close to measure against;
* a name with no price series is carried at cost and *said so*, rather than
  quietly leaving the value low;
* the export is the same bytes the Profile page hands back, so the two cannot
  drift apart.

Nothing here touches the network: the ledgers are single-currency so no rate is
ever looked up, and the one loader that would download closes is replaced.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders, obs
from stocks.api.app import app as fastapi_app
from stocks.api.routes.portfolio import _ledger_csv
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}

# The book starts here and `shares_frame` runs its index to *today*, forward
# filling — so every fixture below prices from this date to now rather than
# stopping at the last trade, which is what a real close download does.
START = "2024-01-02"


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _cold_caches():
    """Process-wide TTL memos keyed on (db path, mtime, base) — the right key in
    production and the wrong one across tests, where two books land on the same
    tmp path inside one mtime tick."""
    memos = (loaders.ledger_state, loaders.held_closes, loaders.history, _ledger_csv)
    for fn in memos:
        fn.cache_clear()
    yield
    for fn in memos:
        fn.cache_clear()


@pytest.fixture
def book(monkeypatch, tmp_path):
    """An account whose ledger can be written per test, in one currency."""
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)

    def write(transactions, prefs: dict | None = None):
        paths.prefs.write_text(json.dumps(prefs or {"currency": "EUR"}))
        if transactions:
            ledger.add_many(transactions, path=paths.db)
        else:
            paths.db.touch()
        return paths

    return write


def closes(prices: dict[str, float]) -> dict[str, pd.Series]:
    """A flat daily close per ticker, from the book's first day to today.

    The shape `analysis.portfolio.load_closes` returns: one named float Series
    per ticker on a DatetimeIndex, tickers with no data simply absent. Flat on
    purpose — a value that never moves makes every figure the endpoint reports
    the endpoint's own arithmetic rather than the fixture's drift.
    """
    days = pd.date_range(START, pd.Timestamp.today().normalize(), freq="D")
    return {
        ticker: pd.Series([price] * len(days), index=days, name=ticker)
        for ticker, price in prices.items()
    }


def download(prices: dict[str, float]):
    """A fake `stocks.data.fetch.fetch_many` serving `closes(prices)` as frames.

    The shape the book's one download comes back in (`loaders._held_frames`):
    an unadjusted OHLCV frame per ticker, `Adj Close` beside `Close`. Flat and
    equal, so which column a reader takes cannot move a figure.
    """

    def fetch_many(tickers, period="1y", interval="1d", auto_adjust=True, **_):
        return {
            ticker: pd.DataFrame({"Close": series, "Adj Close": series})
            for ticker, series in closes(prices).items()
            if ticker in tickers
        }

    return fetch_many


@pytest.fixture
def priced(monkeypatch):
    """Swap the one loader that would download a year of bars per ticker."""

    def use(prices: dict[str, float]) -> None:
        series = closes(prices)
        patch_loaders(monkeypatch, "held_closes", lambda db, mtime: series)

    return use


def trades() -> list[Transaction]:
    """One buy, then a second a week later — two flows, so the TWR has work."""
    return [
        Transaction(START, "AAPL", "buy", 10, 100.0, "EUR", 2.0, note="revolut"),
        Transaction("2024-01-09", "AAPL", "buy", 5, 100.0, "EUR", 1.0, note="revolut"),
    ]


def get(client, **params) -> dict:
    response = client.get("/v1/portfolio/history", params={**WHO, **params}, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------- the series


def test_the_series_is_one_point_a_day_from_the_first_trade_to_today(
    client, book, priced
):
    """A chart's x-axis, not a list of events: the quiet days between two trades
    are points too, or the line jumps over a fortnight nothing happened in."""
    book(trades())
    priced({"AAPL": 100.0})

    payload = get(client)
    assert payload["base"] == "EUR"
    assert payload["window"] == "all"
    assert payload["start"] == START
    assert payload["end"] == str(pd.Timestamp.today().date())

    dates = [p["date"] for p in payload["points"]]
    assert dates == sorted(dates)
    span = (pd.Timestamp.today().normalize() - pd.Timestamp(START)).days + 1
    assert len(dates) == span
    assert len(set(dates)) == span  # no day reported twice


def test_money_put_in_and_what_it_is_worth_are_both_reported(client, book, priced):
    """The pair the chart is: a flat reference line and the value read against
    it. Fees are part of what went in — they left the account too."""
    book(trades())
    priced({"AAPL": 100.0})

    points = {p["date"]: p for p in get(client)["points"]}
    assert points[START]["injected"] == pytest.approx(1002.0)  # 10 x 100 + 2 fee
    assert points[START]["value"] == pytest.approx(1000.0)
    # The second buy lands, and both lines step with it.
    assert points["2024-01-09"]["injected"] == pytest.approx(1503.0)
    assert points["2024-01-09"]["value"] == pytest.approx(1500.0)
    assert points[START]["pnl_pct"] == pytest.approx(1000.0 / 1002.0 - 1)


def test_the_first_day_of_the_book_has_no_return_to_report(client, book, priced):
    """Null, not zero. A daily return needs a prior close to measure against and
    the book's opening day has none — reporting 0% would claim a flat day
    nobody measured, and a chart would draw it."""
    book(trades())
    priced({"AAPL": 100.0})

    points = get(client)["points"]
    assert points[0]["date"] == START
    assert points[0]["twr"] is None
    assert points[1]["twr"] is not None


def test_a_window_clips_the_series_and_rebases_the_return(client, book, priced):
    """The reason this is clipped on the server at all.

    `injected` and `value` are levels: the same day reads the same in any
    window. The TWR is an index that restarts wherever the chart does, so the
    same day reads differently — and a client that fetched `all` and sliced it
    would draw a one-month chart opening at two years of accumulated return.
    """
    book(trades())
    priced({"AAPL": 100.0})

    whole = {p["date"]: p for p in get(client)["points"]}
    month = get(client, window="1m")
    assert month["window"] == "1m"
    assert len(month["points"]) < len(whole)
    # 30 days back from the series' own last day, inclusive of both ends.
    assert len(month["points"]) == 31

    first = month["points"][0]
    assert first["injected"] == pytest.approx(whole[first["date"]]["injected"])
    assert first["value"] == pytest.approx(whole[first["date"]]["value"])
    # Rebased: the window opens on its own first day's return (flat prices, so
    # zero), not on the cumulative one that day carried in the full series —
    # which by then has the second buy's flow-adjustment in it.
    carried = whole[first["date"]]["twr"]
    assert first["twr"] == pytest.approx(0.0)
    assert carried is not None and carried != pytest.approx(0.0)


def test_an_explicit_range_is_honoured_end_to_end(client, book, priced):
    book(trades())
    priced({"AAPL": 100.0})

    payload = get(client, **{"from": "2024-01-05", "to": "2024-01-11"})
    assert payload["window"] == "custom"
    assert payload["start"] == "2024-01-05"
    assert payload["end"] == "2024-01-11"
    assert [p["date"] for p in payload["points"]][0] == "2024-01-05"
    assert len(payload["points"]) == 7


@pytest.mark.parametrize(
    "params",
    [
        {"window": "decade"},  # nobody defined it
        {"window": "1m", "from": "2024-01-05"},  # two answers to one question
        {"from": "2024-06-01", "to": "2024-01-01"},  # backwards
    ],
)
def test_a_window_the_route_cannot_honour_is_refused(client, book, priced, params):
    """Refused rather than guessed at. Silently preferring one of two windows a
    caller named is how a client ships a chart it never asked for."""
    book(trades())
    priced({"AAPL": 100.0})
    response = client.get("/v1/portfolio/history", params={**WHO, **params}, headers=AUTH)
    assert response.status_code == 422


def test_a_range_outside_the_book_is_an_empty_series_not_an_error(client, book, priced):
    book(trades())
    priced({"AAPL": 100.0})
    payload = get(client, **{"from": "2000-01-01", "to": "2000-12-31"})
    assert payload["points"] == []
    assert payload["start"] is None and payload["end"] is None


def test_a_book_with_no_transactions_has_no_series(client, book, priced):
    book([])
    priced({})
    payload = get(client)
    assert payload["points"] == []
    assert payload["base"] == "EUR"


# --------------------------------------------------- what could not be priced


def test_a_name_with_no_price_series_is_carried_at_cost_and_disclosed(
    client, book, priced
):
    """Not dropped, and not marked to zero. A held name nobody could price sits
    in the value line at what was paid for it — which keeps `value` comparable
    to `injected` — and `missing` is the only thing that says so."""
    book(
        [
            Transaction(START, "AAPL", "buy", 10, 100.0, "EUR", 0.0, note="revolut"),
            Transaction(START, "ORGN", "buy", 10, 50.0, "EUR", 0.0, note="revolut"),
        ]
    )
    priced({"AAPL": 100.0})  # ORGN delisted: no series came back for it

    payload = get(client)
    assert payload["missing"] == ["ORGN"]
    first = payload["points"][0]
    assert first["injected"] == pytest.approx(1500.0)
    # 1000 marked to market + 500 carried at cost. Dropping ORGN would read as
    # a book down a third on the day it was bought.
    assert first["value"] == pytest.approx(1500.0)


def test_a_name_with_no_price_series_is_logged_for_us_too(
    client, book, priced, monkeypatch
):
    """The reader sees the caption; we get nothing unless this fires — the
    only way to notice a ticker keeps showing up otherwise is someone asking."""
    seen = []
    monkeypatch.setattr(obs, "event", lambda name, **fields: seen.append((name, fields)))
    book([
        Transaction(START, "ORGN", "buy", 10, 50.0, "EUR", 0.0, note="revolut"),
        Transaction(START, "WOLF", "buy", 5, 20.0, "EUR", 0.0, note="revolut"),
        Transaction(START, "WOLF", "sell", 5, 21.0, "EUR", 0.0, note="revolut"),
        # Arrived from a broker the book never saw: held all the same.
        Transaction(START, "TWTR", "transfer_in", 3, 0.0, "USD", 0.0, note="ibkr"),
    ])
    priced({})

    get(client)

    events = [
        f for n, f in seen if n == "data.inconsistency" and f["kind"] == "unpriced_held"
    ]
    # `open` splits what a reader sees at cost today from a name long sold.
    assert sorted((f["ticker"], f["open"]) for f in events) == [
        ("ORGN", True), ("TWTR", True), ("WOLF", False)]


def test_a_day_the_return_priced_below_minus_one_is_null_and_named(
    client, book, monkeypatch
):
    """A long-only book cannot lose more than everything, so r <= -100% means
    the day's flow never landed in the value path — an unrecorded split, a
    corporate action. One such sample drags the whole cumulative line negative,
    so the day is excluded from the TWR, reads null rather than zero, and is
    listed where a client can print the caveat."""
    book(
        [
            Transaction(START, "AAPL", "buy", 10, 100.0, "EUR", 0.0, note="revolut"),
            Transaction(
                "2024-01-04", "AAPL", "buy", 1000, 100.0, "EUR", 0.0, note="revolut"
            ),
        ]
    )
    # Right at the first fill, then a 100:1 step the ledger never recorded:
    # the second buy's 100k lands in a value path pricing it at 1k. (A series
    # off at *every* fill is another instrument, rejected before any return.)
    series = closes({"AAPL": 100.0})
    series["AAPL"] = series["AAPL"].where(series["AAPL"].index < "2024-01-04", 1.0)
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: series)

    payload = get(client)
    assert payload["dropped_days"] == ["2024-01-04"]
    broken = next(p for p in payload["points"] if p["date"] == "2024-01-04")
    assert broken["twr"] is None
    # The level lines still report that day: they are facts about the ledger
    # and the price series, not a return anybody could take.
    assert broken["injected"] is not None and broken["value"] is not None


# ------------------------------------------------------------------ the index


def _index_closes(monkeypatch, closes_by_symbol):
    from stocks.views import briefing

    monkeypatch.setattr(briefing, "closes_since", lambda first: closes_by_symbol)


def test_the_index_is_only_sent_when_asked_for(client, book, priced, monkeypatch):
    """Opt-in: the Portfolio page's chart has no use for it, and the download
    behind it is not one every caller should wait on."""
    book(trades())
    priced({"AAPL": 100.0})

    def refuse(first):
        raise AssertionError("downloaded an index nobody asked for")

    from stocks.views import briefing

    monkeypatch.setattr(briefing, "closes_since", refuse)
    assert all(p["in_index"] is None for p in get(client)["points"])


def test_the_index_line_is_the_books_own_money_in_spy_in_euros(
    client, book, priced, monkeypatch
):
    """Dollars over the euro pair, the book's value bought on its first day and
    the second buy added on its own day. A flat index holds the money as it
    went in; a weekend in the book still has the Friday's price to buy at."""
    book(trades())
    priced({"AAPL": 100.0})
    sessions = pd.bdate_range(START, pd.Timestamp.today().normalize())
    _index_closes(
        monkeypatch,
        {
            "SPY": pd.Series(500.0, index=sessions),
            "EURUSD=X": pd.Series(1.25, index=sessions),
        },
    )

    points = {p["date"]: p for p in get(client, index="true")["points"]}
    assert points[START]["in_index"] == pytest.approx(1000.0)  # the book's value
    assert points["2024-01-07"]["in_index"] == pytest.approx(1000.0)  # a Sunday
    # +501 put in on the 9th (5 x 100 + 1 fee), bought at the day's close.
    assert points["2024-01-09"]["in_index"] == pytest.approx(1501.0)


def test_a_window_is_a_stretch_of_the_race_from_the_books_first_day(
    client, book, priced, monkeypatch
):
    """Not restarted where the window opens: the index doubled since the book's
    first day, so a month's window opens with the index line far above a book
    that stayed flat, not level with it."""
    book(trades())
    priced({"AAPL": 100.0})
    sessions = pd.bdate_range(START, pd.Timestamp.today().normalize())
    rising = pd.Series(
        [400.0 * (1 + i / (len(sessions) - 1)) for i in range(len(sessions))],
        index=sessions,
    )
    _index_closes(
        monkeypatch, {"SPY": rising, "EURUSD=X": pd.Series(1.0, index=sessions)}
    )

    whole = {p["date"]: p["in_index"] for p in get(client, index="true")["points"]}
    month = get(client, window="1m", index="true")["points"]
    assert [p["in_index"] for p in month] == [whole[p["date"]] for p in month]
    assert month[0]["in_index"] > 1.5 * month[0]["value"]


def test_an_index_that_cannot_be_had_in_base_is_null_not_dollars(
    client, book, priced, monkeypatch
):
    """No euro pair, no line: a dollar price beside a euro book makes the gap
    the exchange rate's."""
    book(trades())
    priced({"AAPL": 100.0})
    sessions = pd.bdate_range(START, pd.Timestamp.today().normalize())
    _index_closes(monkeypatch, {"SPY": pd.Series(500.0, index=sessions)})

    assert all(p["in_index"] is None for p in get(client, index="true")["points"])


def test_a_failed_index_download_leaves_the_book_drawn(client, book, priced, monkeypatch):
    book(trades())
    priced({"AAPL": 100.0})

    def boom(first):
        raise RuntimeError("yahoo said no")

    from stocks.views import briefing

    monkeypatch.setattr(briefing, "closes_since", boom)
    points = get(client, index="true")["points"]
    assert points and all(p["in_index"] is None for p in points)
    assert all(p["value"] is not None for p in points)


# -------------------------------------------------------------- the CSV file


def test_the_export_is_a_named_attachment_of_the_whole_ledger(client, book):
    book(trades())
    response = client.get("/v1/portfolio/transactions.csv", params=WHO, headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment; ")
    assert "mybrainstock-ledger-" in disposition and disposition.endswith('.csv"')

    lines = response.text.strip().splitlines()
    assert len(lines) == 1 + len(trades())  # a header and a row per transaction
    header = lines[0].split(",")
    assert header[:3] == ["date", "ticker", "action"]
    # Every row also in the reporting currency, at its own trade date's rate.
    assert "amount_eur" in header


def test_the_export_is_the_formatter_the_page_already_uses(client, book):
    """Byte for byte. A second CSV writer on this side would drift the moment
    either grew a column, and the drift would only show up in somebody's
    spreadsheet."""
    from stocks.web.exports import ledger_csv

    paths = book(trades())
    response = client.get("/v1/portfolio/transactions.csv", params=WHO, headers=AUTH)
    assert response.content == ledger_csv(paths.db, "EUR")


def test_the_export_follows_the_accounts_own_currency(client, book):
    """The app reckons in the account's reference currency, and an export whose
    amounts are in five native ones is not the book the user sees."""
    book(trades(), prefs={"currency": "USD"})
    body = client.get("/v1/portfolio/transactions.csv", params=WHO, headers=AUTH).text
    assert "amount_usd" in body.splitlines()[0]


def test_a_book_with_nothing_in_it_has_no_file_to_hand_back(client, book):
    """404, not a zero-byte attachment. The page offers no button in this state,
    and handing somebody a file that turns out to be empty is worse than
    telling them there is nothing to take."""
    book([])
    response = client.get("/v1/portfolio/transactions.csv", params=WHO, headers=AUTH)
    assert response.status_code == 404


# ------------------------------------------------- one price, every endpoint


def test_summary_and_performance_value_the_book_off_one_download(
    client, book, monkeypatch
):
    """The Posiciones tile and the Rendimiento real tile are the same number.

    Only the network is faked here, not a loader: the two used to price the
    book through two separate downloads, and a test that swaps `held_closes`
    or `positions_table` whole cannot see that. The collided name (a memecoin
    whose ticker Yahoo resolves to another, 2000x pricier coin) must be
    carried at cost by both, not valued off the wrong asset by either.
    """
    from stocks.analysis import portfolio as analysis
    from stocks.data import fetch as data_fetch

    book(
        trades() + [Transaction(START, "CAT-EUR", "buy", 44_000_000, 1.1e-5, "EUR", 0.0)]
    )
    monkeypatch.setattr(
        data_fetch, "fetch_many", download({"AAPL": 120.0, "CAT-EUR": 0.02})
    )
    monkeypatch.setattr(
        analysis,
        "price_units",
        lambda tickers, ccys, *a, **k: {t: ("EUR", 1.0) for t in tickers},
    )

    summary = client.get("/v1/portfolio/summary", params=WHO, headers=AUTH).json()
    perf = client.get("/v1/portfolio/performance", params=WHO, headers=AUTH).json()

    # Same prices; the only gap is the one each tile captions: the summary
    # leaves an unpriced name out of both cost and value, the TWR path
    # carries it at cost. CAT at its ~484 EUR cost, not at 880k, in either.
    assert summary["value"] == pytest.approx(15 * 120.0)
    assert summary["unpriced"] == 1
    assert perf["value"] == pytest.approx(summary["value"] + 44_000_000 * 1.1e-5)


def test_a_gutted_download_prices_the_table_itself_and_caches_nothing(
    client, book, monkeypatch
):
    """Most symbols missing from the book's download is Yahoo refusing, not
    delisting: the positions table prices itself instead of reading n/d, and
    the partial download is not memoised for the next request."""
    from stocks.analysis import portfolio as analysis
    from stocks.data import fetch as data_fetch

    book(
        trades()
        + [Transaction(START, "MSFT", "buy", 1, 100.0, "EUR", 0.0)]
        + [Transaction(START, f"X{i}", "buy", 1, 100.0, "EUR", 0.0) for i in range(6)]
    )
    calls = []
    serve = download({"AAPL": 120.0})

    def gutted(tickers, period="1y", **kwargs):
        calls.append(period)
        return serve(tickers, period, **kwargs)

    monkeypatch.setattr(data_fetch, "fetch_many", gutted)
    monkeypatch.setattr(
        analysis,
        "market_values",
        lambda positions, base="EUR", **k: {p.ticker: 7.0 for p in positions},
    )
    summary = client.get("/v1/portfolio/summary", params=WHO, headers=AUTH).json()
    assert summary["unpriced"] == 0  # self-priced, not n/d
    assert summary["value"] == pytest.approx(7.0 * 8)
    client.get("/v1/portfolio/summary", params=WHO, headers=AUTH)
    assert len(calls) >= 1
    loaders.positions_table.cache_clear()
    client.get("/v1/portfolio/summary", params=WHO, headers=AUTH)
    assert len(calls) >= 2  # the refused download was never cached


def test_a_refused_download_reads_what_the_live_pass_missed_off_the_kept_frames(
    client, book, monkeypatch
):
    """One throttled morning the live pass priced 7 names of 47 and Home set a
    28k "value today" beside 111k injected. The rest read the book's last kept
    close now, flagged stale; a name the kept frames never held stays unpriced
    and its basis is reported, for the headline to hold it at cost."""
    from yfinance.exceptions import YFRateLimitError

    from stocks.analysis import portfolio as analysis

    book(
        trades()
        + [Transaction(START, "MSFT", "buy", 1, 100.0, "EUR", 0.0)]
        + [Transaction(START, f"X{i}", "buy", 1, 100.0, "EUR", 0.0) for i in range(3)]
    )

    def refused(db, mtime):
        raise YFRateLimitError()

    patch_loaders(monkeypatch, "held_closes", refused)
    monkeypatch.setattr(
        analysis,
        "market_values",
        lambda positions, base="EUR", **k: {"AAPL": 15 * 7.0},
    )
    kept = download({"MSFT": 150.0, "X0": 50.0, "X1": 50.0})(["MSFT", "X0", "X1"])
    patch_loaders(monkeypatch, "_stored_base", lambda db: (START, kept, 0.0))
    loaders._self_priced_positions.cache_clear()
    summary = client.get("/v1/portfolio/summary", params=WHO, headers=AUTH).json()
    assert summary["stale"] == ["MSFT", "X0", "X1"]
    assert summary["unpriced"] == 1  # X2: nowhere to read it from
    assert summary["unpriced_cost"] == pytest.approx(100.0)
    assert summary["value"] == pytest.approx(15 * 7.0 + 150.0 + 2 * 50.0)
    loaders._self_priced_positions.cache_clear()


def test_a_new_download_moves_the_tile_and_the_history_together(
    client, book, monkeypatch
):
    """Posiciones and Rendimiento real used to sit on separate timers (15 min
    and an hour), so after a fresh download one tile moved and the other kept
    the old price. Both are keyed on the download now, never on a clock."""
    book(trades())
    current = {"series": closes({"AAPL": 120.0})}
    patch_loaders(monkeypatch, "held_closes", lambda db, mtime: current["series"])

    def values() -> tuple[float, float]:
        s = client.get("/v1/portfolio/summary", params=WHO, headers=AUTH).json()
        p = client.get("/v1/portfolio/performance", params=WHO, headers=AUTH).json()
        return s["value"], p["value"]

    assert values() == pytest.approx((15 * 120.0, 15 * 120.0))
    current["series"] = closes({"AAPL": 130.0})  # the next download
    assert values() == pytest.approx((15 * 130.0, 15 * 130.0))
