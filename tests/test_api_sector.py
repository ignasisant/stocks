"""The sector cohorts over HTTP.

Who belongs in a cohort and how it is scored is `analysis.sectors`' job and is
tested with it. What is tested here is the contract this endpoint adds: a
sector nobody has scanned yet is a different answer from a sector that does not
exist, a metric nobody defined is refused rather than sorted by, and a row with
no value for the sort metric sinks instead of ranking as a zero.

Nothing here touches the network or the bucket: the scan loader is replaced.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stocks import loaders
from stocks.analysis.sectors import SECTORS, SectorScan
from stocks.api.app import app as fastapi_app
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TECH = "Technology"


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _cold_cache():
    loaders.sector_scans.cache_clear()
    yield
    loaders.sector_scans.cache_clear()


def scan() -> SectorScan:
    """Three names: a cheap one, an expensive one, and one nobody could price."""
    return SectorScan(
        sector=TECH,
        as_of="2026-09-17",
        tickers=("AAPL", "MSFT", "XYZ"),
        metrics=(
            {"ticker": "AAPL", "pe_ttm": 30.0, "roic": 0.40},
            {"ticker": "MSFT", "pe_ttm": 35.0, "roic": 0.25},
            {"ticker": "XYZ", "pe_ttm": None, "roic": None},
        ),
        scores={"AAPL": 0.91, "MSFT": 0.74},
        podium=("AAPL", "MSFT"),
    )


@pytest.fixture
def scanned(monkeypatch):
    patch_loaders(monkeypatch, "sector_scans", lambda: {TECH: scan()})


def test_every_sector_is_listed_even_the_unscanned_ones(client, scanned):
    """"Not scanned yet" and "no such sector" are different answers."""
    payload = client.get("/v1/sectors", headers=AUTH).json()
    assert [row["sector"] for row in payload["sectors"]] == list(SECTORS)
    tech = next(row for row in payload["sectors"] if row["sector"] == TECH)
    assert tech["as_of"] == "2026-09-17"
    assert tech["cohort"] == 3
    assert tech["etf"]  # the basket the cohort was seeded from
    other = next(row for row in payload["sectors"] if row["sector"] != TECH)
    assert other["as_of"] is None and other["cohort"] == 0


def test_a_sector_url_does_not_have_to_carry_the_capitals(client, scanned):
    """A sector travels in a URL; it is resolved back to the catalog spelling,
    which is what `info["sector"]` joins on."""
    payload = client.get("/v1/sectors/technology", headers=AUTH).json()
    assert payload["sector"] == TECH


def test_an_invented_sector_is_a_404(client, scanned):
    assert client.get("/v1/sectors/Cryptozoology", headers=AUTH).status_code == 404


def test_the_default_rank_puts_the_best_compounder_first(client, scanned):
    payload = client.get(f"/v1/sectors/{TECH}", headers=AUTH).json()
    assert payload["sort"] == "roic"
    assert payload["ascending"] is False  # more ROIC is better
    assert [row["ticker"] for row in payload["rows"]] == ["AAPL", "MSFT", "XYZ"]
    assert [row["rank"] for row in payload["rows"]] == [1, 2, 3]
    assert payload["rows"][0]["score"] == pytest.approx(0.91)


def test_a_cheapness_ranking_climbs_instead_of_falling(client, scanned):
    """P/E is in `lower_is_better`, so the default direction flips with it."""
    payload = client.get(
        f"/v1/sectors/{TECH}", params={"sort": "pe_ttm"}, headers=AUTH
    ).json()
    assert payload["ascending"] is True
    assert [row["ticker"] for row in payload["rows"]][:2] == ["AAPL", "MSFT"]
    assert "pe_ttm" in payload["lower_is_better"]


def test_an_unmeasured_row_sinks_rather_than_ranking_as_zero(client, scanned):
    """Null is "nobody could measure this", and on a cheapness ranking a zero
    would make it the cheapest name in the sector."""
    payload = client.get(
        f"/v1/sectors/{TECH}", params={"sort": "pe_ttm"}, headers=AUTH
    ).json()
    last = payload["rows"][-1]
    assert last["ticker"] == "XYZ"
    assert last["metrics"]["pe_ttm"] is None


def test_the_sort_direction_can_be_asked_for_outright(client, scanned):
    payload = client.get(
        f"/v1/sectors/{TECH}",
        params={"sort": "roic", "ascending": "true"},
        headers=AUTH,
    ).json()
    assert [row["ticker"] for row in payload["rows"]][:2] == ["MSFT", "AAPL"]


def test_a_metric_nobody_defined_is_refused(client, scanned):
    response = client.get(
        f"/v1/sectors/{TECH}", params={"sort": "vibes"}, headers=AUTH
    )
    assert response.status_code == 422


def test_an_unscanned_sector_still_answers_with_the_table_it_would_draw(
    client, monkeypatch
):
    """The metric catalog is not a property of the scan: a client can build the
    columns and the sort control before any cohort exists."""
    patch_loaders(monkeypatch, "sector_scans", lambda: {})
    payload = client.get(f"/v1/sectors/{TECH}", headers=AUTH).json()
    assert payload["rows"] == [] and payload["as_of"] is None
    assert "roic" in payload["metric_keys"]
    assert payload["default_columns"]


def test_the_cohort_is_closed_to_a_guest(client, monkeypatch):
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr("stocks.api.security.configured_token", lambda: "")
    assert client.get("/v1/sectors").status_code in (401, 403)


# --------------------------------------------------------- what a table needs
# Two things every screen that lists holdings needs and that used to have no
# batch answer: how to format a KPI, and what to draw beside a ticker. Both are
# tested here because the cohort table is what made each of them a problem.


def test_a_kpi_says_how_it_reads(client, scanned):
    """Nothing else on the wire says `roic` is a fraction shown as a percentage
    while `pe_ttm` is a multiple. A client formatting them alike prints one of
    them wrong, and the alternative is every client carrying its own copy of
    this table and drifting from it."""
    rows = client.get("/v1/kpi-sources", headers=AUTH).json()["kpis"]
    units = {row["key"]: row["unit"] for row in rows}
    assert units["roic"] == "pct"
    assert units["pe_ttm"] == "x"
    assert units["market_cap"] == "money"
    assert all(row["unit"] for row in rows), "a KPI with no unit cannot be printed"


def test_every_row_carries_the_review_pages_read_of_it(client, scanned):
    """The map puts a company where Sell or add would: the same outside-name
    verdict and scores, worked out from the scan's own row, not a second
    scorer that could drift from the first."""
    from stocks.analysis import review

    payload = client.get(f"/v1/sectors/{TECH}", headers=AUTH).json()
    for row in payload["rows"]:
        metrics = next(m for m in scan().metrics if m["ticker"] == row["ticker"])
        expected = review.judge_candidate(metrics, kind="stock")
        judged = row["judged"]
        assert judged["verdict"] == expected.verdict
        assert judged["reasons"] == list(expected.reasons)
        assert judged["quality"] == expected.quality
        assert judged["cheapness"] == expected.cheapness
        assert set(judged["metrics"]) == set(expected.metrics)
    assert all(row.get("judged") is None for row in payload["tech_rows"])


def test_growth_names_are_listed_unranked_and_marked(client, monkeypatch):
    grown = SectorScan(
        sector=TECH,
        as_of="2026-11-20",
        tickers=("AAPL",),
        metrics=({"ticker": "AAPL", "roic": 0.40, "market_cap_usd": 4e12},),
        scores={"AAPL": 0.91},
        podium=(),
        growth_metrics=(
            {"ticker": "STRL", "roic": 0.30, "market_cap_usd": 5e9,
             "currency": "USD"},
        ),
    )
    patch_loaders(monkeypatch, "sector_scans", lambda: {TECH: grown})
    rows = {r["ticker"]: r for r in client.get(f"/v1/sectors/{TECH}",
                                               headers=AUTH).json()["rows"]}
    assert rows["STRL"]["growth"] is True
    assert rows["STRL"]["score"] is None
    assert rows["STRL"]["size"] == "mid"
    assert rows["AAPL"]["growth"] is False
    assert rows["AAPL"]["size"] == "large"
    # The summary counts the cohort, not the names beside it.
    summary = client.get("/v1/sectors", headers=AUTH).json()["sectors"]
    assert next(s for s in summary if s["sector"] == TECH)["cohort"] == 1


def test_a_size_is_read_in_dollars_or_not_at_all():
    from stocks.api.routes.sector import size_band

    assert size_band({"market_cap_usd": 1.5e9}) == "small"
    assert size_band({"market_cap_usd": 9e9}) == "mid"
    assert size_band({"market_cap_usd": 50e9}) == "large"
    # An older scan: a dollar listing's cap is dollars, a yen one's is not.
    assert size_band({"market_cap": 1e9, "currency": "USD"}) == "small"
    assert size_band({"market_cap": 2.5e13, "currency": "JPY"}) is None
    assert size_band({}) is None


# --------------------------------------------- names a reader ranks with it


KPIS = ("pe_ttm", "roic", "op_margin", "fcf_yield", "revenue_cagr", "roe",
        "net_margin", "gross_margin")


def company(ticker: str, good: float) -> dict:
    """`good` high is better on every figure, the P/E included."""
    return {"ticker": ticker, "currency": "EUR", **dict.fromkeys(KPIS, good),
            "pe_ttm": 100 - good * 100}


@pytest.fixture
def banks(monkeypatch):
    """Feedback 2026-12-08: BBVA led Financials because Intesa and UniCredit,
    which the app rates higher, were not in the cohort."""
    from stocks.views import review

    rows = [company("BBVA.MC", 0.3), company("JPM", 0.2), company("WFC", 0.1)]
    base = SectorScan(
        sector="Financial Services", as_of="2026-12-08",
        tickers=("BBVA.MC", "JPM", "WFC"), metrics=tuple(rows),
        scores={"BBVA.MC": 1.0, "JPM": 0.5, "WFC": 0.0},
        podium=("BBVA.MC", "JPM", "WFC"),
    )
    patch_loaders(monkeypatch, "sector_scans", lambda: {"Financial Services": base})
    facts = {"ISP.MI": company("ISP.MI", 0.5), "XOM": company("XOM", 0.9)}
    filed = {"ISP.MI": "Financial Services", "XOM": "Energy"}
    monkeypatch.setattr(review, "gather", lambda asked: (
        {s: ("stock", facts.get(s)) for s in asked if s != "SLOW"}, {"SLOW"} & set(asked)
    ))
    monkeypatch.setattr(review, "profile", lambda s: {"sector": filed.get(s)})
    return "/v1/sectors/Financial Services"


def test_a_name_added_is_ranked_with_the_cohort(client, banks):
    body = client.get(banks, params={"add": "isp.mi"}, headers=AUTH).json()
    assert body["podium"] == ["ISP.MI", "BBVA.MC", "JPM"]
    added = [row for row in body["rows"] if row["added"]]
    assert [row["ticker"] for row in added] == ["ISP.MI"]
    assert added[0]["score"] == 1.0 and added[0]["rank"] == 1


def test_adding_a_name_changes_nobody_elses_cohort(client, banks):
    client.get(banks, params={"add": "ISP.MI"}, headers=AUTH)
    body = client.get(banks, headers=AUTH).json()
    assert body["podium"] == ["BBVA.MC", "JPM", "WFC"]
    assert len(body["rows"]) == 3 and body["not_added"] == []


def test_a_name_left_out_says_why(client, banks):
    body = client.get(
        banks, params={"add": "XOM,NOPE,SLOW,JPM"}, headers=AUTH
    ).json()
    assert len(body["rows"]) == 3
    why = {one["ticker"]: (one["reason"], one["sector"]) for one in body["not_added"]}
    assert why == {
        "XOM": ("sector", "Energy"), "NOPE": ("unknown", None), "SLOW": ("late", None),
    }


def test_a_bank_joins_before_its_profile_is_known(client, banks, monkeypatch):
    """After a restart the figures are there and the profile is not."""
    from stocks.data import fetch
    from stocks.views import review

    monkeypatch.setattr(review, "profile", lambda s: {"sector": None})
    monkeypatch.setattr(fetch, "info", lambda s: {"sector": "Financial Services"})
    body = client.get(banks, params={"add": "ISP.MI"}, headers=AUTH).json()
    assert body["podium"][0] == "ISP.MI" and body["not_added"] == []


def test_nobody_signed_out_can_have_names_fetched(client, banks):
    assert client.get(banks, params={"add": "ISP.MI"}).status_code == 401


def test_a_list_that_is_not_tickers_is_refused(client, banks):
    assert client.get(banks, params={"add": "a b"}, headers=AUTH).status_code == 422
