"""Trading 212 through its API: read only, nothing kept, same pipeline.

The client is tested against a fake transport that records every call, so the
claims in its docstring are checked, not repeated: only the three history
calls are ever made, the secret never leaves in anything but the Authorization
header of a Trading 212 request, and the CSV it returns is the one the
existing parser already reads.
"""

# ruff: noqa: F811 — fixtures imported from test_api_import are used by name
from __future__ import annotations

import base64
import json

import pytest

from stocks.portfolio import trading212
from stocks.portfolio import trading212_api as api
from tests.test_api_import import (  # noqa: F401 — fixtures
    account,
    client,
    offline,
    signed_in,
    token,
)

KEY, SECRET = "key-abcdef123", "secret-xyz98765"
LINK = "https://reports.example.com/r/1.csv"
CSV = (
    "Action,Time,ISIN,Ticker,Name,No. of shares,Price / share,"
    "Currency (Price / share),Total,Currency (Total)\n"
    "Market buy,2024-03-01 10:00:00,US0378331005,AAPL,Apple,2,150,USD,300,USD\n"
)


class Fake:
    def __init__(self, listing=None, status=200, link_status=200):
        self.calls: list[tuple[str, str, dict, bytes | None]] = []
        self.listing = (
            listing
            if listing is not None
            else [{"reportId": 7, "status": "Finished", "downloadLink": LINK}]
        )
        self.status = status
        self.link_status = link_status

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if url == LINK:
            return self.link_status, {}, CSV.encode()
        if self.status != 200:
            return self.status, {"retry-after": "42"}, b""
        if method == "POST":
            return 200, {}, json.dumps({"reportId": 7}).encode()
        return 200, {}, json.dumps(self.listing).encode()


def test_only_history_calls_are_ever_made():
    fake = Fake()
    assert api.request_report(KEY, SECRET, send=fake) == 7
    assert api.report(KEY, SECRET, 7, send=fake).finished
    api.download(LINK, send=fake)
    paths = {(m, u.split("/api/v0")[-1]) for m, u, *_ in fake.calls if u != LINK}
    assert paths == {
        ("POST", "/equity/history/exports"),
        ("GET", "/equity/history/exports"),
    }


def test_an_order_path_is_refused_by_the_client_itself():
    with pytest.raises(ValueError):
        api._call(
            "POST",
            "/equity/orders/market",
            KEY,
            SECRET,
            demo=False,
            payload={},
            send=Fake(),
        )


def test_the_secret_goes_only_to_trading_212_and_only_in_the_header():
    fake = Fake()
    api.request_report(KEY, SECRET, send=fake)
    api.report(KEY, SECRET, 7, send=fake)
    api.download(LINK, send=fake)
    for _, url, headers, body in fake.calls:
        if url == LINK:
            assert "Authorization" not in headers  # nothing leaves with the file
            continue
        assert url.startswith("https://live.trading212.com/api/v0/")
        basic = headers["Authorization"].removeprefix("Basic ")
        assert base64.b64decode(basic).decode() == f"{KEY}:{SECRET}"
        assert SECRET not in url and SECRET not in (body or b"").decode()


def test_the_report_asks_for_orders_and_dividends_only():
    fake = Fake()
    api.request_report(KEY, SECRET, send=fake)
    sent = json.loads(fake.calls[0][3])
    assert sent["dataIncluded"] == {
        "includeOrders": True,
        "includeDividends": True,
        "includeInterest": False,
        "includeTransactions": False,
    }


def test_demo_uses_the_demo_host():
    fake = Fake()
    api.request_report(KEY, SECRET, demo=True, send=fake)
    assert fake.calls[0][1].startswith("https://demo.trading212.com/")


@pytest.mark.parametrize(
    "code, exc", [(401, api.BadKey), (403, api.MissingPermission), (429, api.RateLimited)]
)
def test_trading_212_refusals_have_their_own_errors(code, exc):
    with pytest.raises(exc):
        api.request_report(KEY, SECRET, send=Fake(status=code))


def test_a_rate_limit_carries_how_long_to_wait():
    with pytest.raises(api.RateLimited) as caught:
        api.report(KEY, SECRET, 7, send=Fake(status=429))
    assert caught.value.retry_after == 42


def test_no_error_message_holds_the_key_or_the_secret():
    for code in (400, 401, 403, 429, 500):
        with pytest.raises(api.T212Error) as caught:
            api.request_report(KEY, SECRET, send=Fake(status=code))
        assert KEY not in str(caught.value) and SECRET not in str(caught.value)


def test_a_report_still_building_is_not_finished_and_a_lost_one_is_dead():
    building = Fake(listing=[{"reportId": 7, "status": "Processing"}])
    assert not api.report(KEY, SECRET, 7, send=building).finished
    assert api.report(KEY, SECRET, 99, send=building).dead


def test_a_download_link_must_be_https():
    with pytest.raises(api.T212Error):
        api.download("http://reports.example.com/r.csv", send=Fake())
    with pytest.raises(api.T212Error):
        api.download("file:///etc/passwd", send=Fake())


def test_what_it_downloads_is_what_the_existing_parser_reads():
    result = trading212.parse_csv(api.download(LINK, send=Fake()))
    assert [(t.ticker, t.action, t.quantity) for t in result.transactions] == [
        ("AAPL", "buy", 2.0)
    ]


# ----------------------------------------------------------------- the route


@pytest.fixture
def t212(monkeypatch):
    fake = Fake()
    monkeypatch.setattr(api, "_transport", fake)
    for name in ("request_report", "report", "download"):
        fn = getattr(api, name)
        monkeypatch.setattr(api, name, lambda *a, _fn=fn, **k: _fn(*a, send=fake, **k))
    return fake


CREDS = {"key": KEY, "secret": SECRET}


def test_the_route_needs_a_session(client, account, t212):
    r = client.post("/v1/import/trading212/report", json=CREDS)
    assert r.status_code in (401, 403)


def test_a_malformed_credential_is_never_echoed_back(client, account, signed_in, t212):
    r = signed_in.post(
        "/v1/import/trading212/report", json={"key": "K", "secret": "SHOR", "extra": 1}
    )
    assert r.status_code == 422 and "SHOR" not in r.text
    long = "x" * 300
    r = signed_in.post(
        "/v1/import/trading212/report", json={"key": long, "secret": SECRET}
    )
    assert r.status_code == 422 and long not in r.text


def test_start_then_status_hands_back_a_file_the_preview_reads(
    client, account, signed_in, t212
):
    start = signed_in.post("/v1/import/trading212/report", json=CREDS)
    assert start.json() == {"report_id": 7}
    got = signed_in.post(
        "/v1/import/trading212/report/status", json={**CREDS, "report_id": 7}
    ).json()
    assert got["status"] == "ready"
    preview = signed_in.post(
        "/v1/import/preview",
        json={
            "platform": got["platform"],
            "filename": got["filename"],
            "content": got["content"],
        },
    )
    assert preview.status_code == 200
    assert [r["ticker"] for r in preview.json()["importable"]] == ["AAPL"]


def test_a_building_report_says_pending(client, account, signed_in, t212):
    t212.listing = [{"reportId": 7, "status": "Running"}]
    got = signed_in.post(
        "/v1/import/trading212/report/status", json={**CREDS, "report_id": 7}
    ).json()
    assert got == {
        "status": "pending",
        "filename": None,
        "content": None,
        "platform": "trading212",
    }


def test_a_wrong_key_is_never_a_401_and_is_not_echoed(client, account, signed_in, t212):
    t212.status = 401
    r = signed_in.post("/v1/import/trading212/report", json=CREDS)
    # 401 is "your session ended" to this app, which signs the reader out.
    assert r.status_code == 424
    assert KEY not in r.text and SECRET not in r.text


def test_a_rate_limit_is_a_429_with_retry_after(client, account, signed_in, t212):
    t212.status = 429
    r = signed_in.post("/v1/import/trading212/report", json=CREDS)
    assert r.status_code == 429 and r.headers["retry-after"] == "42"


def test_a_route_never_writes_the_ledger(client, account, signed_in, t212):
    from stocks.portfolio.ledger import all_transactions

    signed_in.post("/v1/import/trading212/report", json=CREDS)
    signed_in.post("/v1/import/trading212/report/status", json={**CREDS, "report_id": 7})
    assert all_transactions(account.db) == []
