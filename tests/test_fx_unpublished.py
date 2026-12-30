"""`data.fx` when the ECB has no rate for the day yet, or none for the currency.

A trade dated today, booked before the ECB publishes, used to file yesterday's
rate as today's for good. And one row in a currency the ECB does not quote
(the Taiwan dollar) took the whole Portfolio page down with a 503.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from stocks.data import fx

TODAY = date.today().isoformat()
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()
KEY = f"{TODAY}:USD:EUR"


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "FX_CACHE", tmp_path / "fx_history.json")
    for name, empty in (("_MEM_CACHE", None), ("_mirror_timer", None)):
        monkeypatch.setattr(fx, name, empty)
    for name in ("_range_memo", "_pending", "_SPOT_CACHE"):
        monkeypatch.setattr(fx, name, {})
    monkeypatch.setattr(fx.storage, "enabled", lambda: False)
    return tmp_path / "fx_history.json"


def _day(rate: float, published: str):
    return lambda url, timeout=15: {"date": published, "rates": {"EUR": rate}}


def _on_disk(path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def test_a_rate_not_out_yet_is_answered_and_not_kept(history, monkeypatch):
    monkeypatch.setattr(fx, "get_json", _day(0.80, YESTERDAY))
    assert fx.rate_on(TODAY, "USD", "EUR") == 0.80
    assert KEY not in _on_disk(history)

    monkeypatch.setattr(fx, "get_json", _day(0.88, TODAY))
    assert fx.rate_on(TODAY, "USD", "EUR") == 0.80, "one request a quarter hour"
    monkeypatch.setattr(fx, "_PENDING_TTL_S", 0.0)
    assert fx.rate_on(TODAY, "USD", "EUR") == 0.88
    assert _on_disk(history)[KEY] == 0.88


def test_a_prefetch_does_not_keep_it_either(history, monkeypatch):
    monkeypatch.setattr(
        fx, "get_json", lambda url, timeout=15: {"rates": {YESTERDAY: {"EUR": 0.80}}}
    )
    fx.prefetch([(TODAY, "USD")])
    assert KEY not in _on_disk(history)
    assert fx.rate_on(TODAY, "USD", "EUR") == 0.80


def test_an_old_weekend_is_settled_on_the_friday_before(history, monkeypatch):
    monkeypatch.setattr(fx, "get_json", _day(0.9, "2026-05-15"))
    assert fx.rate_on("2026-05-17", "USD", "EUR") == 0.9
    assert _on_disk(history)["2026-05-17:USD:EUR"] == 0.9


def test_a_day_kept_wrong_is_corrected_by_the_published_series(history, monkeypatch):
    history.write_text(json.dumps({"2026-05-14:USD:EUR": 0.80}))
    published = {"2026-05-14": {"EUR": 0.88}, "2026-05-15": {"EUR": 0.89}}
    monkeypatch.setattr(fx, "get_json", lambda url, timeout=15: {"rates": published})
    fx.rates_range("2026-05-14", "2026-05-15", "USD", "EUR")
    assert fx.rate_on("2026-05-14", "USD", "EUR") == 0.88


def test_a_range_up_to_today_is_asked_again_until_today_is_in_it(history, monkeypatch):
    monkeypatch.setattr(fx, "_PENDING_TTL_S", 0.0)
    rates = {YESTERDAY: {"EUR": 0.80}}
    monkeypatch.setattr(fx, "get_json", lambda url, timeout=15: {"rates": dict(rates)})
    assert TODAY not in fx.rates_range(YESTERDAY, TODAY, "USD", "EUR")
    rates[TODAY] = {"EUR": 0.88}
    assert fx.rates_range(YESTERDAY, TODAY, "USD", "EUR")[TODAY] == 0.88


def test_a_currency_the_ecb_does_not_quote_is_asked_of_v2(history, monkeypatch):
    asked = []

    def get_json(url, timeout=15):
        asked.append(url)
        return [
            {"date": "2026-05-13", "base": "TWD", "quote": "EUR", "rate": 0.027},
            {"date": "2026-05-14", "base": "TWD", "quote": "EUR", "rate": 0.028},
        ]

    monkeypatch.setattr(fx, "get_json", get_json)
    assert fx.rate_on("2026-05-14", "TWD", "EUR") == 0.028
    assert fx.rates_range("2026-05-13", "2026-05-14", "TWD", "EUR") == {
        "2026-05-13": 0.027, "2026-05-14": 0.028,
    }
    assert all("/v2/" in url for url in asked)


def test_a_pair_the_ecb_quotes_never_goes_to_v2(history, monkeypatch):
    asked = []

    def get_json(url, timeout=15):
        asked.append(url)
        return {"date": "2010-05-14", "rates": {"EUR": 0.5}}

    monkeypatch.setattr(fx, "get_json", get_json)
    for ccy in ("USD", "GBP", "HRK", "RUB", "BGN"):
        fx.rate_on("2010-05-14", ccy, "EUR")
    assert asked and all("/v1/" in url for url in asked)


def test_pence_are_a_hundredth_of_a_pound(history, monkeypatch):
    monkeypatch.setattr(fx, "get_json", _day(1.2, "2026-05-14"))
    assert fx.to_base(250.0, "GBX", "2026-05-14") == pytest.approx(3.0)
