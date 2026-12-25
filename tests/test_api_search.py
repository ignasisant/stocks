"""The search endpoint: whose list it searches, and what it refuses to do.

The ranking itself is `stocks.search` and is tested in test_search_tiers.py.
What is tested here is what the route adds: the account binding, the caches
(every network tier is stubbed — nothing here goes out), and the one write in
this API.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from stocks import accounts, loaders
from stocks.api.app import app as fastapi_app
from stocks.portfolio import ledger
from stocks.portfolio.ledger import Transaction
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}

# Captured before any test patches the module attributes: the autouse fixture
# below swaps the network tiers for stubs, so the real cached functions are
# only reachable through these.
_REAL_WORLD = loaders.world_matches
_CACHED = (
    loaders.held,
    loaders.sec_title,
    loaders.sec_matches,
    loaders.world_matches,
    loaders.coin_matches,
    loaders.fund_matches,
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture
def signed_in(client, sign_in):
    """A browser session for EMAIL — what a write needs, since a token cannot."""
    return sign_in(client, EMAIL)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """No tier reaches the network, and no entry survives into the next test."""
    for fn in _CACHED:
        fn.cache_clear()
    patch_loaders(monkeypatch, "sec_matches", lambda q: [])
    patch_loaders(monkeypatch, "world_matches", lambda q: [])
    patch_loaders(monkeypatch, "sec_title", lambda t: None)
    yield
    for fn in _CACHED:
        fn.cache_clear()


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text(
        "watchlist:\n"
        "  - ticker: AAPL\n"
        "    name: Apple Inc.\n"
        "    favorite: true\n"
        "    tags: [Tech]\n"
        "  - ticker: MSFT\n"
        "    name: Microsoft Corp\n"
        "    tags: [Tech]\n"
    )
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    ledger.add_many(
        [Transaction("2024-01-02", "ORCL", "buy", 10, 100.0, "EUR", 1.0)], path=paths.db
    )
    monkeypatch.setattr(accounts, "USERS_DIR", users)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    return paths


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


def find(client, q, **params):
    response = client.get("/v1/search", params={"q": q, **WHO, **params}, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()["matches"]


# ------------------------------------------------------------------ the gate


def test_search_is_closed_to_a_guest(client, account):
    assert client.get("/v1/search", params={"q": "AAPL"}).status_code in (401, 403)
    refused = client.get("/v1/search", params={"q": "AAPL", "account": EMAIL})
    assert refused.status_code in (401, 403)


def test_a_token_has_to_name_the_account_it_is_searching(client, account, token):
    """The token names nobody, so "search" without an address has no subject."""
    response = client.get("/v1/search", params={"q": "AAPL"}, headers=AUTH)
    assert response.status_code == 422


# --------------------------------------------------------------- the account


def test_it_searches_the_callers_own_list(client, account, token):
    """Tag groups included — "tech" is how its owner refers to those two.

    Filtered to the own-list tier on purpose: the fund catalog is a local file
    and answers "tech" with a pile of sector ETFs, which is correct and is the
    next tier down.
    """
    own = [m["ticker"] for m in find(client, "tech") if m["kind"] == "watch"]
    assert own == ["AAPL", "MSFT"]


def test_a_starred_row_says_so_and_a_held_one_says_held(client, account, token):
    starred = next(m for m in find(client, "AAPL") if m["ticker"] == "AAPL")
    held = next(m for m in find(client, "ORCL") if m["ticker"] == "ORCL")
    plain = next(m for m in find(client, "MSFT") if m["ticker"] == "MSFT")
    assert (starred["mark"], held["mark"], plain["mark"]) == ("favorite", "held", "")


def test_an_open_position_is_searchable_even_off_the_watchlist(client, account, token):
    """Imported activity has to be reachable, or a book is browsable only
    through the pages that already list it."""
    assert "ORCL" in [m["ticker"] for m in find(client, "ORCL")]


def test_an_empty_query_answers_nothing_rather_than_the_whole_list(
    client, account, token
):
    assert find(client, "  ") == []


def test_the_query_comes_back_normalised(client, account, token):
    body = client.get("/v1/search", params={"q": " aapl ", **WHO}, headers=AUTH).json()
    assert body["query"] == "AAPL"


# ----------------------------------------------------------------- the tiers


def test_every_tier_is_reported_by_name(client, account, token, monkeypatch):
    """A client draws the tiers apart — a Yahoo guess and an own holding must
    not arrive looking the same."""
    patch_loaders(monkeypatch, "sec_matches", lambda q: [("AMZN", "Amazon.com Inc")])
    patch_loaders(
        monkeypatch, "world_matches", lambda q: [("AIR.PA", "Airbus SE", "Paris")]
    )
    kinds = {m["ticker"]: m["kind"] for m in find(client, "A")}
    assert kinds["AAPL"] == "watch"
    assert kinds["AMZN"] == "sec"
    assert kinds["AIR.PA"] == "world"


def test_a_worldwide_row_carries_its_venue(client, account, token, monkeypatch):
    patch_loaders(
        monkeypatch, "world_matches", lambda q: [("MIPS.ST", "Mips AB", "Stockholm")]
    )
    row = next(m for m in find(client, "MIPS") if m["kind"] == "world")
    assert row["exchange"] == "Stockholm"


def test_a_row_says_what_kind_of_asset_it_is_from_the_caches_alone(
    client, account, token, monkeypatch
):
    """The pill beside a match: read from what this host already learned, and
    no row costs a lookup — a keystroke that fetched per row would be the
    throttle this route is built to dodge."""
    from stocks.data import asset_kind, fetch, funds

    def no_network(*a, **k):
        raise AssertionError("a search row must not fetch")

    monkeypatch.setattr(fetch, "info", no_network)
    patch_loaders(
        monkeypatch, "world_matches",
        lambda q: [
            ("XEON.DE", "Xtrackers II EUR Overnight Rate Swap UCITS ETF", "XETRA"),
            ("IWDA.AS", "iShares Core MSCI World UCITS ETF", "Amsterdam"),
            ("SAP.DE", "SAP SE", "XETRA"),
        ],
    )
    funds.remember("XEON.DE", "ETF")
    funds.remember("IWDA.AS", "ETF")
    asset_kind.remember("SAP.DE", asset_kind.STOCK)
    assets = {m["ticker"]: m["asset"] for m in find(client, "A")}
    assert assets["XEON.DE"] == "money_market"
    # A fund whose name does not say which kind: a fund, not a guessed kind.
    assert assets["IWDA.AS"] == "fund"
    assert assets["SAP.DE"] == "stock"
    # Nothing learned about it yet: no label rather than a wrong one.
    assert assets["AAPL"] is None


def test_an_analyze_offer_carries_no_kind(client, account, token):
    assert [m["asset"] for m in find(client, "ZZQQ")] == [None]


def test_an_unknown_symbol_comes_back_as_an_analyze_offer(client, account, token):
    rows = find(client, "ZZQQ")
    assert [(m["ticker"], m["kind"]) for m in rows] == [("ZZQQ", "analyze")]


def test_a_dead_tier_degrades_the_search_instead_of_failing_it(
    client, account, token, monkeypatch
):
    """Yahoo throttles this deployment's egress IP routinely. A keystroke must
    still answer with the tiers that did work."""

    def boom(_q):
        raise RuntimeError("Yahoo said no")

    _REAL_WORLD.cache_clear()
    monkeypatch.setattr("stocks.data.symbols.search_lines", boom)
    patch_loaders(monkeypatch, "world_matches", _REAL_WORLD)
    assert [m["ticker"] for m in find(client, "AAPL") if m["kind"] == "watch"] == ["AAPL"]


def test_a_cooling_yahoo_is_flagged_not_passed_off_as_nothing(
    client, account, token, monkeypatch
):
    """Samsung read as only "Analyze SAMSUNG" while Yahoo cooled down: the box
    must be told the worldwide tier was not asked, and only then."""
    from stocks.data import symbols

    def down(**params):
        params = {"q": "samsung", **WHO, **params}
        response = client.get("/v1/search", params=params, headers=AUTH)
        return response.json()["world_down"]

    monkeypatch.setattr(symbols, "reachable", lambda: False)
    assert down()
    assert not down(world="false")  # a local-only ask never claims it
    # A memo hit answered anyway: the tier spoke.
    patch_loaders(
        monkeypatch, "world_matches", lambda q: [("005930.KS", "Samsung", "Korea")]
    )
    assert not down()
    monkeypatch.setattr(symbols, "reachable", lambda: True)
    patch_loaders(monkeypatch, "world_matches", lambda q: [])
    assert not down()


def test_without_world_the_yahoo_tier_is_not_asked(client, account, token, monkeypatch):
    """`world=false` is the box's first paint: local rows at once, no Yahoo."""

    def boom(_q):
        raise AssertionError("asked Yahoo")

    patch_loaders(monkeypatch, "world_matches", boom)
    kinds = {m["kind"] for m in find(client, "AAPL", world="false")}
    assert kinds == {"watch"}


# ----------------------------------------------------- the shared world memo


def _yahoo(monkeypatch, answer):
    """Stub Yahoo's search with `answer`, counting the calls."""
    from stocks.data import symbols

    calls = []

    def lines(q, limit=6):
        calls.append(q)
        # A row with no fifth field is an issuer's own, as most of them are.
        return [row if len(row) == 5 else (*row, "") for row in answer]

    monkeypatch.setattr(symbols, "search_lines", lines)
    _REAL_WORLD.cache_clear()
    return calls


def test_a_worldwide_answer_is_asked_once_for_every_account(monkeypatch):
    """What Yahoo lists for "mips" is the same for everybody: the second ask —
    another account, or this one after the process memo is gone — is served
    from the shared memo, not from Yahoo."""
    calls = _yahoo(monkeypatch, [("MIPS.ST", "Mips AB", "Stockholm", "EQUITY")])
    assert _REAL_WORLD("mips") == [("MIPS.ST", "Mips AB", "Stockholm")]
    _REAL_WORLD.cache_clear()
    assert _REAL_WORLD("MIPS") == [("MIPS.ST", "Mips AB", "Stockholm")]
    assert calls == ["MIPS"]


def test_the_shared_memo_does_not_keep_what_was_typed(monkeypatch):
    """The bucket is no log of the search box: the query is hashed, and an
    empty answer (throttled or a real "nothing") is not kept at all."""
    _yahoo(monkeypatch, [("MIPS.ST", "Mips AB", "Stockholm", "EQUITY")])
    _REAL_WORLD("mips")
    _yahoo(monkeypatch, [])
    _REAL_WORLD("my secret typo")
    loaders.WORLD_MEMO.flush()
    stored = loaders.WORLD_MEMO.path.read_text()
    assert "MIPS.ST" in stored
    assert '"MIPS"' not in stored and "SECRET" not in stored.upper()


def test_an_isin_never_reaches_the_shared_memo(monkeypatch):
    """A typed ISIN is one somebody holds — a fingerprint of a portfolio."""
    calls = _yahoo(monkeypatch, [("NOW", "ServiceNow", "NYSE", "EQUITY")])
    assert _REAL_WORLD("US81762P1021") == [("NOW", "ServiceNow", "NYSE")]
    _REAL_WORLD.cache_clear()
    _REAL_WORLD("US81762P1021")
    assert len(calls) == 2
    assert loaders.WORLD_MEMO.items() == []


# ------------------------------------------------------ the reader's own line

# What Yahoo answers "santander" with, as `symbols.search_lines` keeps it: the
# New York line first, and Madrid and London as lines of the same share.
SANTANDER = [
    ("SAN", "Banco Santander, S.A.", "NYSE", "EQUITY", ""),
    ("SAN.MC", "Banco Santander, S.A.", "Madrid", "EQUITY", "SAN"),
    ("BNC.L", "Banco Santander, S.A.", "London", "EQUITY", "SAN"),
    ("BSBR", "Banco Santander (Brasil) S.A.", "NYSE", "EQUITY", ""),
]
SANTANDER_SEC = [
    ("SAN", "Banco Santander, S.A."),
    ("BSBR", "Banco Santander (Brasil) S.A."),
    ("BKZHF", "Santander Bank Polska SA/ADR"),
    ("BSAC", "Banco Santander Chile"),
    ("BCDRF", "Banco Santander, S.A."),
    ("BKZHY", "Santander Bank Polska SA/ADR"),
]


def _santander(monkeypatch):
    patch_loaders(monkeypatch, "sec_matches", lambda q: SANTANDER_SEC)
    patch_loaders(monkeypatch, "world_matches", _REAL_WORLD)
    return _yahoo(monkeypatch, SANTANDER)


def test_a_euro_reader_is_offered_the_madrid_line_of_a_share_listed_in_new_york(
    client, account, token, monkeypatch
):
    """The picker asks for six and draws five. Madrid was a duplicate of the
    New York line and was never among them: a Spanish reader typing the name
    of their own bank was offered it in dollars."""
    _santander(monkeypatch)
    found = find(client, "santander", limit=6)
    assert [m["ticker"] for m in found][:2] == ["SAN", "SAN.MC"]
    madrid = found[1]
    assert (madrid["kind"], madrid["exchange"]) == ("world", "Madrid")
    assert madrid["line_of"] == "SAN"  # drawn with the row it is a line of
    assert "BNC.L" not in [m["ticker"] for m in found]  # one line, the reader's


def test_a_dollar_reader_keeps_the_list_as_it_was(client, account, token, monkeypatch):
    account.prefs.write_text(json.dumps({"currency": "USD"}))
    _santander(monkeypatch)
    tickers = [m["ticker"] for m in find(client, "santander", limit=6)]
    assert tickers[0] == "SAN"
    assert "SAN.MC" not in tickers


def test_the_shared_answer_is_the_same_whoever_asks(monkeypatch):
    """One memo for every account: the lines are kept whole, and which one a
    reader is shown is picked after the read."""
    calls = _yahoo(monkeypatch, SANTANDER)
    assert [t for t, _, _ in _REAL_WORLD("santander")] == ["SAN", "BSBR"]
    assert loaders.world_lines("santander", "EUR") == {
        "SAN": ("SAN.MC", "Banco Santander, S.A.", "Madrid")
    }
    assert loaders.world_lines("santander", "GBP") == {
        "SAN": ("BNC.L", "Banco Santander, S.A.", "London")
    }
    assert loaders.world_lines("santander", "USD") == {}
    assert calls == ["SANTANDER"]  # the lines are read, never asked for


def test_a_share_already_on_the_readers_exchange_gets_no_second_line(monkeypatch):
    _yahoo(
        monkeypatch,
        [
            ("IBE.MC", "Iberdrola, S.A.", "Madrid", "EQUITY", ""),
            ("IBE1.DE", "Iberdrola, S.A.", "XETRA", "EQUITY", "IBE.MC"),
        ],
    )
    _REAL_WORLD("iberdrola")
    assert loaders.world_lines("iberdrola", "EUR") == {}


def test_an_answer_kept_under_the_old_rules_is_not_read(monkeypatch):
    """Production holds a month of answers with one row an issuer and four
    fields a row. They are asked again rather than read as having no lines."""
    import hashlib

    old = hashlib.sha256(b"v2:SANTANDER").hexdigest()[:24]
    loaders.WORLD_MEMO.put(old, [("SAN", "Banco Santander, S.A.", "NYSE", "EQUITY")])
    calls = _yahoo(monkeypatch, SANTANDER)
    _REAL_WORLD("santander")
    assert calls == ["SANTANDER"]
    assert "SAN" in loaders.world_lines("santander", "EUR")


# --------------------------------------------------------------- the recents


def test_recents_start_empty_and_grow_by_one_post(client, account, token, signed_in):
    assert (
        client.get("/v1/search/recent", params=WHO, headers=AUTH).json()["tickers"] == []
    )
    response = client.post(
        "/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": "aapl"}
    )
    assert response.status_code == 200
    assert response.json()["tickers"] == ["AAPL"]
    assert client.get("/v1/search/recent", params=WHO, headers=AUTH).json()[
        "tickers"
    ] == ["AAPL"]


def test_a_symbol_that_does_not_exist_is_not_kept(
    client, account, token, signed_in, monkeypatch
):
    """The "analyze" row hands on whatever was typed: a typo Yahoo has never
    heard of must not sit in the history to be clicked again."""
    patch_loaders(monkeypatch, "company_name", lambda t, w: None)
    patch_loaders(monkeypatch, "listed", lambda t: t != "DIGITALOCE")
    for ticker in ("DOCN", "DIGITALOCE"):
        client.post(
            "/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": ticker}
        )
    assert accounts.load_recent_searches(account.prefs) == ["DOCN"]


def test_a_repeat_moves_to_the_front_rather_than_duplicating(
    client, account, token, signed_in
):
    for ticker in ("AAPL", "MSFT", "AAPL"):
        client.post(
            "/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": ticker}
        )
    assert client.get("/v1/search/recent", params=WHO, headers=AUTH).json()[
        "tickers"
    ] == ["AAPL", "MSFT"]


def test_a_name_sent_with_the_pick_comes_back_with_the_list(
    client, account, token, signed_in
):
    """A Korean listing is in no local catalog: the name the search row carried
    is the only one the recents strip will ever have."""
    client.post(
        "/v1/search/recent",
        params=WHO,
        headers=AUTH,
        json={"ticker": "005930.KS", "name": "Samsung Electronics Co., Ltd."},
    )
    body = client.get("/v1/search/recent", params=WHO, headers=AUTH).json()
    assert body["names"]["005930.KS"] == "Samsung Electronics Co., Ltd."


def test_names_leave_with_the_ticker_they_belong_to(client, account, token, signed_in):
    for i in range(accounts.RECENT_SEARCHES_MAX + 1):
        client.post(
            "/v1/search/recent",
            params=WHO,
            headers=AUTH,
            json={"ticker": f"T{i}", "name": f"Name {i}"},
        )
    assert "T0" not in accounts.load_recent_names(account.prefs)


def test_the_list_is_capped(client, account, token, signed_in):
    for i in range(accounts.RECENT_SEARCHES_MAX + 3):
        client.post(
            "/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": f"T{i}"}
        )
    tickers = client.get("/v1/search/recent", params=WHO, headers=AUTH).json()["tickers"]
    assert len(tickers) == accounts.RECENT_SEARCHES_MAX


def test_recording_a_search_leaves_every_other_preference_alone(
    client, account, token, signed_in
):
    """It is a read-modify-write over the whole file: rewriting only this key
    would drop whatever a concurrent app run had just saved."""
    client.post("/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": "AAPL"})
    assert json.loads(account.prefs.read_text())["currency"] == "EUR"


def test_recents_are_per_account(client, account, token, signed_in):
    """They come out of that account's prefs.json, not a process-wide list."""
    client.post("/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": "AAPL"})
    assert accounts.load_recent_searches(account.prefs) == ["AAPL"]


def test_a_token_cannot_plant_entries_in_somebody_else_history(client, account, token):
    """The rule the whole write gate exists for: a bearer token names nobody and
    any holder can name any account, so one leaked secret must not be able to
    edit a stranger's data — not even a search history."""
    response = client.post(
        "/v1/search/recent", params=WHO, headers=AUTH, json={"ticker": "AAPL"}
    )
    assert response.status_code == 403
    assert accounts.load_recent_searches(account.prefs) == []
