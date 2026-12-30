"""Earlier years' losses, and the regimes a country keeps apart.

Through the whole pipeline, as the Tax tab runs it: `Transaction`s ->
`positions.build` under the country's own matching -> `fiscal_year`. The
per-country files call a module's `fiscal_period` and never see another year;
and a hand-built sale hides what averaging does to a lot's own date.
"""

import pytest

from stocks.portfolio import tax
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.positions import build
from stocks.portfolio.tax import TaxSettings
from stocks.portfolio.tax.de import income_tax


def buy(day, ticker, qty, price):
    return Transaction(day, ticker, "buy", qty, price, "EUR", 0.0)


def sell(day, ticker, qty, price):
    return Transaction(day, ticker, "sell", qty, price, "EUR", 0.0)


def trade(bought, sold, cost, proceeds, ticker):
    return [buy(bought, ticker, 1, cost), sell(sold, ticker, 1, proceeds)]


def report(code, txs, year, **settings):
    jur = tax.get(code)
    _, sales = build(
        txs, lambda amount, currency, day: amount,
        base=jur.currency, matching=jur.matching,
    )
    return jur.fiscal_year(
        sales, year, tax.buy_dates(txs), TaxSettings(**settings)
    )


def notes(period):
    return {n.key: n.kwargs for n in period.notes()}


# A 5,000 loss in 2025 and a 5,000 gain in 2026, each held over two years.
# August, so Australia's July year and the UK's April one see two years too.
LOSS = trade("2022-01-10", "2025-08-10", 10_000, 5_000, "AAA")
GAIN = trade("2022-01-10", "2026-08-10", 10_000, 15_000, "BBB")

CARRIERS = ("FR", "IT", "IE", "DE", "CA", "AU")


@pytest.mark.parametrize("code", CARRIERS)
def test_last_years_loss_cancels_this_years_gain(code):
    ty = report(code, LOSS + GAIN, 2026, other_income=60_000.0)
    assert ty.net_taxable == pytest.approx(0)
    assert ty.estimated_tax == pytest.approx(0)
    assert ty.carryforward_loss == pytest.approx(0)
    assert ty.brought_forward == pytest.approx(5_000)
    assert notes(ty)["brought_note"] == {"brought": 5_000}


@pytest.mark.parametrize("code", CARRIERS)
def test_an_unused_loss_is_one_balance_and_not_one_per_year(code):
    small = trade("2022-01-10", "2026-08-10", 10_000, 12_000, "BBB")
    years = [report(code, LOSS + small, y) for y in (2025, 2026)]
    assert [y.carryforward_loss for y in years] == pytest.approx([5_000, 3_000])
    kpis = {k.key: k.value for k in tax.total_of(years).kpis()}
    assert kpis["carryforward_loss"] == pytest.approx(3_000)


def test_us_and_uk_balances_are_not_summed_either():
    small = trade("2022-01-10", "2026-08-10", 10_000, 12_000, "BBB")
    for code, left in (("US", 0), ("UK", 5_000)):
        years = [report(code, LOSS + small, y) for y in (2025, 2026)]
        kpis = {k.key: k.value for k in tax.total_of(years).kpis()}
        assert kpis["carryforward_loss"] == pytest.approx(left)


@pytest.mark.parametrize("code", tax.codes())
def test_all_the_years_at_once_match_each_one_alone(code):
    jur = tax.get(code)
    txs = [
        *LOSS, *GAIN, *trade("2019-01-10", "2020-08-10", 9_000, 2_000, "CCC"),
        *trade("2023-01-10", "2023-09-10", 1_000, 1_500, "ETH-EUR"),
    ]
    _, sales = build(
        txs, lambda a, c, d: a, base=jur.currency, matching=jur.matching
    )
    bought = tax.buy_dates(txs)
    for years in ([2020, 2023, 2025, 2026], [2025, 2026], [2019, 2026], []):
        alone = [jur.fiscal_year(sales, y, bought) for y in years]
        assert jur.fiscal_years(sales, years, bought) == alone


@pytest.mark.parametrize("code", [c for c in tax.codes() if c != "ES"])
def test_a_month_takes_no_earlier_loss(code):
    jur = tax.get(code)
    _, sales = build(
        LOSS + GAIN, lambda a, c, d: a, base=jur.currency, matching=jur.matching
    )
    month = jur.fiscal_period(sales, "2026-08", tax.buy_dates(LOSS + GAIN))
    assert month.brought_forward == 0


@pytest.mark.parametrize(
    ("code", "last"), [("FR", 2035), ("IT", 2029), ("IE", None), ("CA", None)]
)
def test_a_loss_expires_when_the_law_says(code, last):
    def used(year):
        gain = trade("2022-01-10", f"{year}-08-10", 10_000, 15_000, "BBB")
        return report(code, LOSS + gain, year).brought_forward

    if last is None:
        assert used(2050) == pytest.approx(5_000)
    else:
        assert used(last) == pytest.approx(5_000)
        assert used(last + 1) == 0


# --- the order each country gives -------------------------------------------

def test_us_takes_3000_off_income_first_and_carries_the_rest():
    ty = report("US", LOSS + GAIN, 2026)
    assert ty.net_taxable == pytest.approx(3_000)
    assert ty.long_net == pytest.approx(5_000)  # the year's own, untouched


def test_us_quiet_years_use_their_3000_too():
    late = trade("2022-01-10", "2027-08-10", 10_000, 15_000, "BBB")
    # 5,000 - 3,000 (2025) - 2,000 (2026, no sale) leaves nothing for 2027.
    assert report("US", LOSS + late, 2027).net_taxable == pytest.approx(5_000)


def test_us_offset_eats_the_short_loss_and_the_long_one_keeps_its_character():
    txs = [
        *trade("2025-02-01", "2025-08-10", 10_000, 8_000, "SHT"),  # -2,000 short
        *LOSS,  # -5,000 long
        *trade("2026-02-01", "2026-08-10", 10_000, 16_000, "CCC"),  # +6,000 short
    ]
    first = report("US", txs, 2025)
    assert first.carryforward_loss == pytest.approx(4_000)
    assert first.left_over == {"short": (), "long": ((2025, pytest.approx(4_000)),)}
    assert report("US", txs, 2026).net_taxable == pytest.approx(2_000)


def test_uk_earlier_losses_stop_at_the_allowance():
    ty = report("UK", LOSS + GAIN, 2026)
    assert ty.allowance == pytest.approx(3_000)
    assert ty.brought_forward == pytest.approx(2_000)
    assert ty.estimated_tax == 0
    assert ty.carryforward_loss == pytest.approx(3_000)


def test_ie_earlier_losses_waste_the_exemption():
    small = trade("2022-01-10", "2026-08-10", 10_000, 11_000, "BBB")
    ty = report("IE", LOSS + small, 2026)
    assert ty.exemption == 0  # 1,000 would have fitted inside the 1,270
    assert ty.carryforward_loss == pytest.approx(4_000)


def test_ie_october_2026_cut_applies_after_the_dearer_gains_are_relieved():
    txs = [
        *trade("2022-01-10", "2026-03-10", 10_000, 12_000, "AAA"),  # +2,000 at 33%
        *trade("2022-01-10", "2026-10-07", 10_000, 15_000, "BBB"),  # +5,000 at 31%
    ]
    # The 1,270 comes off the 2,000: 730 * 33% + 5,000 * 31%.
    assert report("IE", txs, 2026).estimated_tax == pytest.approx(240.90 + 1_550)


def test_au_earlier_losses_come_off_before_the_discount():
    big = trade("2022-01-10", "2026-08-10", 10_000, 21_000, "BBB")
    ty = report("AU", LOSS + big, 2026)
    assert ty.net_taxable == pytest.approx(3_000)  # (11,000 - 5,000) / 2


def test_de_pools_stay_apart_and_come_off_before_the_allowance():
    funds = frozenset({"ETF"})
    fund_gain = trade("2022-01-10", "2026-08-10", 10_000, 20_000, "ETF")
    ty = report("DE", LOSS + fund_gain, 2026, fund_tickers=funds)
    # A share loss never reaches a fund: 7,000 after the 30%, less 1,000.
    assert ty.net_taxable == pytest.approx(6_000)
    assert ty.share_carryforward == pytest.approx(5_000)
    both = report("DE", LOSS + fund_gain + GAIN, 2026, fund_tickers=funds)
    assert both.net_taxable == pytest.approx(6_000)
    assert both.carryforward_loss == pytest.approx(0)
    small = trade("2022-01-10", "2026-08-10", 10_000, 15_500, "BBB")
    assert report("DE", LOSS + small, 2026).allowance == pytest.approx(500)


def test_pt_carries_nothing_by_itself():
    """It takes opting for englobamento, which the ledger cannot see."""
    ty = report("PT", LOSS + GAIN, 2026)
    assert ty.brought_forward == 0
    assert ty.estimated_tax == pytest.approx(5_000 * 0.9 * 0.28)


# --- Canada: the denied loss joins an averaged cost --------------------------

def test_ca_a_denied_loss_comes_back_with_the_averaged_shares():
    txs = [
        buy("2024-01-10", "SHOP", 100, 100),
        sell("2025-03-03", "SHOP", 100, 60),  # -4,000
        buy("2025-03-13", "SHOP", 100, 60),
        sell("2025-09-01", "SHOP", 100, 20),  # -4,000 more
    ]
    ty = report("CA", txs, 2025)
    assert ty.disallowed_loss == pytest.approx(4_000)
    assert ty.recovered_loss == pytest.approx(4_000)
    assert ty.net_taxable == pytest.approx(-8_000)


def test_ca_it_comes_back_in_proportion_to_the_shares_sold():
    txs = [
        buy("2024-01-10", "SHOP", 100, 100),
        sell("2025-03-03", "SHOP", 100, 60),
        buy("2025-03-13", "SHOP", 100, 60),
        sell("2025-09-01", "SHOP", 25, 60),
        sell("2026-09-01", "SHOP", 75, 60),
    ]
    assert report("CA", txs, 2025).recovered_loss == pytest.approx(1_000)
    assert report("CA", txs, 2026).recovered_loss == pytest.approx(3_000)


def test_ca_only_the_shares_still_held_deny_a_loss():
    """CRA: min(sold, bought in the window, left when it closes) / sold."""
    gone = [
        buy("2025-03-01", "SHOP", 100, 100),
        sell("2025-03-10", "SHOP", 100, 60),
    ]
    assert report("CA", gone, 2025).disallowed_loss == 0
    part = [
        buy("2025-03-01", "SHOP", 50, 100),
        sell("2025-03-10", "SHOP", 30, 60),  # -1,200, and 20 are left
    ]
    assert report("CA", part, 2025).disallowed_loss == pytest.approx(800)


def test_ca_a_loss_made_of_an_older_denied_one_can_be_denied_again():
    txs = [
        buy("2024-01-10", "SHOP", 100, 100),
        sell("2025-03-03", "SHOP", 100, 60),  # -4,000, denied
        buy("2025-03-13", "SHOP", 100, 60),
        sell("2025-06-02", "SHOP", 100, 60),  # flat, but its cost is 10,000
        buy("2025-06-12", "SHOP", 100, 60),
        sell("2026-09-01", "SHOP", 100, 60),
    ]
    first = report("CA", txs, 2025)
    assert (first.net_taxable, first.recovered_loss) == pytest.approx((0, 0))
    assert report("CA", txs, 2026).net_taxable == pytest.approx(-4_000)


def test_ca_a_split_between_the_two_sales_changes_nothing():
    txs = [
        buy("2024-01-10", "SHOP", 100, 100),
        sell("2025-03-03", "SHOP", 100, 60),
        buy("2025-03-13", "SHOP", 100, 60),
        Transaction("2025-05-01", "SHOP", "split", 2, 0.0, "EUR", 0.0),
        sell("2025-09-01", "SHOP", 100, 30),  # half of the 200
    ]
    assert report("CA", txs, 2025).recovered_loss == pytest.approx(2_000)


# --- crypto ------------------------------------------------------------------

OLD_COIN = trade("2023-01-10", "2026-02-10", 10_000, 20_000, "BTC-EUR")
NEW_COIN = trade("2025-09-10", "2026-02-10", 10_000, 20_000, "BTC-EUR")


@pytest.mark.parametrize("code", ["DE", "PT"])
def test_a_coin_held_over_a_year_is_not_taxed(code):
    ty = report(code, OLD_COIN, 2026)
    assert (ty.net_taxable, ty.estimated_tax) == (0, 0)
    # And its loss relieves nothing: neither side of the sale is in the base.
    lost = trade("2023-01-10", "2026-02-10", 10_000, 2_000, "ETH-EUR")
    both = report(code, lost + GAIN, 2026)
    assert both.estimated_tax == report(code, GAIN, 2026).estimated_tax
    assert both.disallowed_loss == 0


def test_de_a_coin_sold_within_the_year_pays_the_income_scale():
    ty = report("DE", NEW_COIN, 2026, other_income=60_000.0)
    # Under 20,350 of income tax there is no surcharge: 60,000 -> 70,000.
    assert ty.estimated_tax == pytest.approx(
        income_tax(70_000, 2026) - income_tax(60_000, 2026)
    )
    church = report("DE", NEW_COIN, 2026, other_income=60_000.0, church_tax_rate=0.09)
    assert church.estimated_tax == pytest.approx(ty.estimated_tax * 1.09)
    # 42 %, plus the surcharge easing in: 80,000 pays 22,464.37 of income tax
    # and 90,000 pays 26,664.37, so 11.9 % of the 4,200 between them.
    high = report("DE", NEW_COIN, 2026, other_income=80_000.0)
    assert high.estimated_tax == pytest.approx(4_200 + 499.80)
    # Well past the easing zone it is the plain 5.5 %.
    top = report("DE", NEW_COIN, 2026, other_income=200_000.0)
    assert top.estimated_tax == pytest.approx(4_200 * 1.055)
    assert "crypto_income_note" not in notes(ty)
    assert "crypto_income_note" in notes(report("DE", NEW_COIN, 2026))


def test_de_the_freigrenze_is_a_cliff():
    def at(gain):
        txs = trade("2025-09-10", "2026-02-10", 10_000, 10_000 + gain, "BTC-EUR")
        return report("DE", txs, 2026).net_taxable

    assert (at(999), at(1_000)) == (0, 1_000)


def test_de_a_coin_loss_waits_for_a_coin_gain():
    lost = trade("2025-01-10", "2025-06-10", 10_000, 4_000, "ETH-EUR")
    ty = report("DE", lost + NEW_COIN + GAIN, 2026)
    assert ty.private_taxable == pytest.approx(4_000)
    assert ty.capital_taxable == pytest.approx(4_000)  # 5,000 less the allowance


def test_it_crypto_is_a_pool_of_its_own_at_33_percent():
    assert report("IT", NEW_COIN, 2026).estimated_tax == pytest.approx(3_300)
    in_2025 = trade("2024-09-10", "2025-02-10", 10_000, 20_000, "BTC-EUR")
    assert report("IT", in_2025, 2025).estimated_tax == pytest.approx(2_600)
    in_2024 = trade("2023-09-10", "2024-02-10", 10_000, 20_000, "BTC-EUR")
    assert report("IT", in_2024, 2024).estimated_tax == pytest.approx(2_080)
    # And of a 2,500 loss only the 500 above it carries (circolare 30/E, p. 50).
    lost = trade("2022-09-10", "2023-02-10", 10_000, 7_500, "ETH-EUR")
    assert report("IT", lost, 2023).carryforward_loss == pytest.approx(500)
    # A share loss does not reach it.
    assert report("IT", LOSS + NEW_COIN, 2026).estimated_tax == pytest.approx(3_300)


def test_fr_a_coin_loss_neither_crosses_nor_carries():
    lost = trade("2024-01-10", "2025-06-10", 10_000, 4_000, "ETH-EUR")
    assert report("FR", lost, 2025).carryforward_loss == 0
    ty = report("FR", lost + GAIN, 2026)
    assert ty.estimated_tax == pytest.approx(1_570)
    tiny = trade("2024-01-10", "2025-06-10", 100, 300, "ETH-EUR")
    assert report("FR", tiny, 2025).estimated_tax == 0  # 305 EUR of sales a year


def test_pt_a_young_coin_is_never_aggregated():
    ty = report("PT", NEW_COIN, 2026, other_income=90_000.0)
    assert not ty.aggregated
    assert ty.estimated_tax == pytest.approx(2_800)


# --- Italy: an ETF's gain, Portugal: the time held ---------------------------

def test_it_no_loss_reduces_an_etf_gain_but_an_etf_loss_reduces_a_share_gain():
    funds = frozenset({"ETF"})
    share_loss = trade("2022-01-10", "2026-03-10", 10_000, 5_000, "AAA")
    etf_gain = trade("2022-01-10", "2026-08-10", 10_000, 15_000, "ETF")
    ty = report("IT", share_loss + etf_gain, 2026, fund_tickers=funds)
    assert ty.estimated_tax == pytest.approx(1_300)
    assert ty.carryforward_loss == pytest.approx(5_000)
    etf_loss = trade("2022-01-10", "2026-03-10", 10_000, 5_000, "ETF")
    ty = report("IT", etf_loss + GAIN, 2026, fund_tickers=funds)
    assert ty.estimated_tax == 0


@pytest.mark.parametrize(
    ("bought", "taxed"),
    [
        ("2024-08-10", 10_000),  # two years to the day: not "more than" two
        ("2024-08-09", 9_000),
        ("2021-08-11", 9_000),
        ("2021-08-10", 8_000),  # five or more
        ("2018-08-11", 8_000),
        ("2018-08-10", 7_000),  # eight or more
    ],
)
def test_pt_part_of_a_long_holding_is_left_out(bought, taxed):
    txs = trade(bought, "2026-08-10", 10_000, 20_000, "EDP")
    ty = report("PT", txs, 2026)
    assert ty.net_taxable == pytest.approx(taxed)
    assert ty.estimated_tax == pytest.approx(taxed * 0.28)
    assert ty.excluded == pytest.approx(10_000 - taxed)


def test_pt_the_exclusion_cuts_a_loss_too_and_starts_in_2024():
    lost = trade("2015-01-10", "2026-08-10", 10_000, 0, "EDP")
    assert report("PT", lost, 2026).net_taxable == pytest.approx(-7_000)
    before = trade("2010-01-10", "2023-08-10", 10_000, 20_000, "EDP")
    assert report("PT", before, 2023).estimated_tax == pytest.approx(2_800)


# --- a month is a slice of the year ------------------------------------------

@pytest.mark.parametrize("code", ["UK", "IE", "DE", "IT", "FR"])
def test_a_month_takes_no_annual_allowance(code):
    """One allowance taken off each month would count twelve times."""
    txs = [
        *trade("2021-01-10", "2024-05-10", 1_000, 3_000, "AAA"),
        *trade("2021-01-10", "2024-06-10", 1_000, 3_500, "BBB"),
        *trade("2021-01-10", "2024-07-10", 1_000, 400, "CCC"),
        *trade("2023-09-10", "2024-08-10", 100, 250, "ETH-EUR"),
    ]
    jur = tax.get(code)
    _, sales = build(
        txs, lambda a, c, d: a, base=jur.currency, matching=jur.matching
    )
    nets = [
        jur.fiscal_period(sales, f"2024-0{m}", tax.buy_dates(txs)).net_taxable
        for m in (5, 6, 7, 8)
    ]
    assert nets == pytest.approx([2_000, 2_500, -600, 150])
