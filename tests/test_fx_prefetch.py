"""One request per currency, whatever currency the figures are read in."""

import pytest

from stocks.data import fx


@pytest.mark.parametrize("base", ["USD", "GBP", "AED"])
@pytest.mark.parametrize("read", ["payments", "by_year"])
def test_dividends_are_priced_in_one_request(monkeypatch, tmp_path, base, read):
    from stocks.portfolio import dividends
    from stocks.portfolio.ledger import Transaction

    monkeypatch.setattr(fx, "FX_CACHE", tmp_path / "fx.json")
    monkeypatch.setattr(fx, "_MEM_CACHE", {})
    monkeypatch.setattr(fx, "_range_memo", {})
    asked: list[str] = []

    def answer(url, timeout=0):
        asked.append(url)
        quote = url.split("symbols=")[1]
        days = [f"2025-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 29)]
        return {"date": "2025-01-01",
                "rates": {day: {quote: 2.0} for day in days} if ".." in url
                else {quote: 2.0}}

    monkeypatch.setattr(fx, "get_json", answer)
    rows = [
        Transaction(f"2025-{m:02d}-{d:02d}", "SAN.MC", "dividend", 0, 10.0, "EUR", 0.0)
        for m in range(1, 11) for d in (3, 10, 17, 24)
    ]
    getattr(dividends, read)(rows, base=base)
    assert len(asked) == 1 and ".." in asked[0]
