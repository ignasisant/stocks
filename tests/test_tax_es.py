"""Spanish tax engine tests — pure, no network."""

from datetime import date

import pytest

from stocks.portfolio.positions import RealizedSale
from stocks.portfolio.tax.base import month_range
from stocks.portfolio.tax.es import (
    WINDOW,
    EsTaxPeriod,
    brackets_for,
    fiscal_period,
    reporting_flags,
    tax_on_savings_base,
)


def fiscal_year(realized, year: int, buy_dates, settings=None) -> EsTaxPeriod:
    """One calendar year as a period — `fiscal_period` takes the "YYYY" form."""
    return fiscal_period(realized, f"{year:04d}", buy_dates, settings)


def modelo_720_flag(total_foreign_value: float):
    """The >50.000 EUR foreign-asset flag: Spain reports exactly one."""
    return reporting_flags(total_foreign_value)[0]


def sale(ticker, buy_date, sell_date, cost, proceeds) -> RealizedSale:
    return RealizedSale(ticker, buy_date, sell_date, 1, cost, proceeds, "EUR")


# --- brackets ---

def test_tax_zero_or_negative_base():
    assert tax_on_savings_base(0, 2025) == 0.0
    assert tax_on_savings_base(-1000, 2025) == 0.0


def test_tax_first_bracket():
    assert tax_on_savings_base(6_000, 2025) == pytest.approx(6_000 * 0.19)


def test_tax_progressive_spans_brackets():
    # 60k: 6000@19% + 44000@21% + 10000@23%
    expected = 6_000 * 0.19 + 44_000 * 0.21 + 10_000 * 0.23
    assert tax_on_savings_base(60_000, 2025) == pytest.approx(expected)


def test_tax_top_bracket_follows_the_year():
    # 400k reaches the top band: 30% from 2025 (Ley 7/2024), 28% in 2023-2024
    below = 6_000 * 0.19 + 44_000 * 0.21 + 150_000 * 0.23 + 100_000 * 0.27
    assert tax_on_savings_base(400_000, 2025) == pytest.approx(below + 100_000 * 0.30)
    assert tax_on_savings_base(400_000, 2024) == pytest.approx(below + 100_000 * 0.28)


def test_tax_scale_before_2023_tops_out_lower():
    # 2021-2022: 26% over 200k; before 2021: 23% over 50k
    assert tax_on_savings_base(300_000, 2022) == pytest.approx(
        6_000 * 0.19 + 44_000 * 0.21 + 150_000 * 0.23 + 100_000 * 0.26
    )
    assert tax_on_savings_base(300_000, 2019) == pytest.approx(
        6_000 * 0.19 + 44_000 * 0.21 + 250_000 * 0.23
    )


def test_brackets_for_a_later_year_keep_the_latest_scale():
    assert brackets_for(2030) == brackets_for(2025)
    assert brackets_for(2030)[-1] == (float("inf"), 0.30)


# --- 2-month rule ---

def test_within_two_months_window():
    s = date(2025, 3, 15)
    assert WINDOW(s, date(2025, 4, 1))   # after, inside
    assert WINDOW(s, date(2025, 1, 20))  # before, inside
    assert not WINDOW(s, date(2025, 6, 1))  # too late


def test_fiscal_year_nets_gains_and_losses():
    realized = [
        sale("AAPL", "2024-01-01", "2025-02-01", 1000, 1500),  # +500 gain
        sale("MSFT", "2024-01-01", "2025-03-01", 1000, 700),   # -300 loss, no rebuy
    ]
    ty = fiscal_year(realized, 2025, buy_dates={"AAPL": ["2024-01-01"],
                                                "MSFT": ["2024-01-01"]})
    assert ty.realized_gain == pytest.approx(500)
    assert ty.realized_loss == pytest.approx(300)
    assert ty.disallowed_loss == pytest.approx(0)
    assert ty.net_taxable == pytest.approx(200)
    assert ty.estimated_tax == pytest.approx(200 * 0.19)


def test_two_month_rule_defers_loss_on_repurchase():
    # sold MSFT at a loss 2025-03-01, rebought within 2 months -> loss deferred
    realized = [sale("MSFT", "2024-01-01", "2025-03-01", 1000, 700)]
    buy_dates = {"MSFT": ["2024-01-01", "2025-04-10"]}  # 2025-04-10 is a replacement
    ty = fiscal_year(realized, 2025, buy_dates)
    assert ty.realized_loss == pytest.approx(300)
    assert ty.disallowed_loss == pytest.approx(300)
    assert ty.deductible_loss == pytest.approx(0)
    assert ty.net_taxable == pytest.approx(0)


def test_quick_roundtrip_loss_not_flagged():
    # bought and sold within 2 months, no later replacement -> deductible now
    realized = [sale("MSFT", "2025-02-01", "2025-03-01", 1000, 700)]
    buy_dates = {"MSFT": ["2025-02-01"]}  # only the sold lot's own purchase
    ty = fiscal_year(realized, 2025, buy_dates)
    assert ty.disallowed_loss == pytest.approx(0)
    assert ty.deductible_loss == pytest.approx(300)


def test_deferred_loss_recovers_when_replacement_sold_next_year():
    # loss deferred in 2025 (rebuy 2025-04-10); replacement lot sold 2026
    # -> the 300 unlocks as a recovered loss in 2026, not 2025.
    realized = [
        sale("MSFT", "2024-01-01", "2025-03-01", 1000, 700),   # -300, deferred
        sale("MSFT", "2025-04-10", "2026-05-01", 800, 900),    # replacement sold
    ]
    buy_dates = {"MSFT": ["2024-01-01", "2025-04-10"]}
    ty25 = fiscal_year(realized, 2025, buy_dates)
    assert ty25.disallowed_loss == pytest.approx(300)
    assert ty25.recovered_loss == pytest.approx(0)
    ty26 = fiscal_year(realized, 2026, buy_dates)
    assert ty26.recovered_loss == pytest.approx(300)
    assert ty26.net_taxable == pytest.approx(100 - 300)  # 100 gain - recovered


def test_deferred_loss_recovers_within_same_year():
    # rebuy AND resale of the replacement in the same year: deferral and
    # recovery cancel, so the loss stays effectively deductible in 2025.
    realized = [
        sale("MSFT", "2024-01-01", "2025-03-01", 1000, 700),   # -300, deferred
        sale("MSFT", "2025-04-10", "2025-09-01", 800, 800),    # replacement sold
    ]
    buy_dates = {"MSFT": ["2024-01-01", "2025-04-10"]}
    ty = fiscal_year(realized, 2025, buy_dates)
    assert ty.disallowed_loss == pytest.approx(300)
    assert ty.recovered_loss == pytest.approx(300)
    assert ty.net_taxable == pytest.approx(-300)


def test_partial_replacement_sale_recovers_pro_rata():
    # 1-share deferred loss; replacement sold in two half-share pieces across
    # two years -> the loss unlocks 50/50.
    lot = RealizedSale("MSFT", "2024-01-01", "2025-03-01", 1, 1000, 700, "EUR")
    half1 = RealizedSale("MSFT", "2025-04-10", "2026-02-01", 0.5, 400, 450, "EUR")
    half2 = RealizedSale("MSFT", "2025-04-10", "2027-02-01", 0.5, 400, 500, "EUR")
    buy_dates = {"MSFT": ["2024-01-01", "2025-04-10"]}
    realized = [lot, half1, half2]
    assert fiscal_year(realized, 2026, buy_dates).recovered_loss == pytest.approx(150)
    assert fiscal_year(realized, 2027, buy_dates).recovered_loss == pytest.approx(150)


def test_net_loss_carries_forward_no_tax():
    realized = [sale("MSFT", "2024-01-01", "2025-03-01", 1000, 400)]  # -600
    ty = fiscal_year(realized, 2025, buy_dates={"MSFT": ["2024-01-01"]})
    assert ty.net_taxable == pytest.approx(-600)
    assert ty.estimated_tax == 0.0
    assert ty.carryforward_loss == pytest.approx(600)


def test_fiscal_year_filters_by_year():
    realized = [
        sale("AAPL", "2023-01-01", "2024-06-01", 1000, 1200),  # +200 in 2024
        sale("AAPL", "2024-01-01", "2025-06-01", 1000, 1300),  # +300 in 2025
    ]
    ty = fiscal_year(realized, 2025, buy_dates={"AAPL": ["2023-01-01", "2024-01-01"]})
    assert ty.realized_gain == pytest.approx(300)
    assert len(ty.sales) == 1


# --- monthly slices ---

def test_month_range_spans_year_boundaries():
    assert month_range("2025-11", "2026-02") == [
        "2025-11", "2025-12", "2026-01", "2026-02"]
    assert month_range("2025-03", "2025-03") == ["2025-03"]
    assert month_range("2026-01", "2025-12") == []


def test_fiscal_period_filters_by_month():
    realized = [
        sale("AAPL", "2024-01-01", "2025-06-10", 1000, 1300),  # +300 in june
        sale("AAPL", "2024-01-02", "2025-07-10", 1000, 800),   # -200 in july
    ]
    buy_dates = {"AAPL": ["2024-01-01", "2024-01-02"]}
    jun = fiscal_period(realized, "2025-06", buy_dates)
    assert jun.period == "2025-06"
    assert jun.year == 2025
    assert jun.realized_gain == pytest.approx(300)
    assert jun.realized_loss == 0
    jul = fiscal_period(realized, "2025-07", buy_dates)
    assert jul.deductible_loss == pytest.approx(200)
    assert jul.net_taxable == pytest.approx(-200)
    assert fiscal_period(realized, "2025-08", buy_dates).sales == []


def test_monthly_slices_sum_to_the_year():
    realized = [
        sale("AAPL", "2024-01-01", "2025-06-10", 1000, 1300),
        sale("MSFT", "2024-01-01", "2025-07-10", 1000, 800),
        sale("TSLA", "2024-01-01", "2025-07-20", 1000, 1100),
    ]
    buy_dates = {t: ["2024-01-01"] for t in ("AAPL", "MSFT", "TSLA")}
    months = [f"2025-{m:02d}" for m in range(1, 13)]
    monthly = [fiscal_period(realized, m, buy_dates) for m in months]
    year = fiscal_year(realized, 2025, buy_dates)
    assert sum(m.realized_gain for m in monthly) == pytest.approx(
        year.realized_gain)
    assert sum(m.deductible_loss for m in monthly) == pytest.approx(
        year.deductible_loss)
    assert sum(m.recovered_loss for m in monthly) == pytest.approx(
        year.recovered_loss)


def test_monthly_recovered_loss_lands_in_the_sale_month():
    # Loss deferred by a repurchase inside the 2-month window; the replacement
    # lot is sold in september, so that month recovers the deferral.
    realized = [
        sale("AAPL", "2024-01-01", "2025-03-01", 1000, 700),   # -300, deferred
        sale("AAPL", "2025-04-01", "2025-09-15", 1000, 1000),  # replacement out
    ]
    buy_dates = {"AAPL": ["2024-01-01", "2025-04-01"]}
    mar = fiscal_period(realized, "2025-03", buy_dates)
    assert mar.disallowed_loss == pytest.approx(300)
    assert mar.deductible_loss == 0
    assert mar.recovered_loss == 0
    sep = fiscal_period(realized, "2025-09", buy_dates)
    assert sep.recovered_loss == pytest.approx(300)
    assert sep.net_taxable == pytest.approx(-300)


# --- foreign-asset flag ---

def test_modelo_720_flag_threshold():
    assert not modelo_720_flag(49_999).reportable
    assert modelo_720_flag(50_000).reportable
    assert modelo_720_flag(120_000).reportable


# --- dividends in the savings base (art. 49 LIRPF) ---

def _with_dividends(realized, period: str, *paid):
    from stocks.portfolio import tax

    return tax.get("ES").fiscal_period(realized, period, {}, None, list(paid))


def test_dividends_join_a_positive_capital_result():
    from stocks.portfolio.tax import Payment

    ty = _with_dividends(
        [sale("AAA", "2024-01-02", "2025-03-01", 1_000, 1_500)],
        "2025",
        Payment("2025-06-10", 200.0),
        Payment("2024-12-30", 999.0),  # another year's
    )
    assert ty.dividends == pytest.approx(200)
    assert ty.net_taxable == pytest.approx(700)
    assert ty.estimated_tax == pytest.approx(tax_on_savings_base(700, 2025))
    assert ty.carryforward_loss == 0.0
    assert [n.key for n in ty.notes()] == ["dividends_note"]


def test_a_net_loss_offsets_only_a_quarter_of_the_dividends():
    from stocks.portfolio.tax import Payment

    ty = _with_dividends(
        [sale("AAA", "2024-01-02", "2025-03-01", 1_500, 500)],
        "2025",
        Payment("2025-06-10", 2_000.0),
    )
    # 1,000 loss against 2,000 of dividends: 500 offset, 1,500 taxed, 500 carried.
    assert ty.cross_offset == pytest.approx(500)
    assert ty.net_taxable == pytest.approx(1_500)
    assert ty.carryforward_loss == pytest.approx(500)
    assert "cross_offset_note" in [n.key for n in ty.notes()]


def test_a_small_loss_is_absorbed_whole():
    from stocks.portfolio.tax import Payment

    ty = _with_dividends(
        [sale("AAA", "2024-01-02", "2025-03-01", 1_100, 1_000)],
        "2025",
        Payment("2025-06-10", 2_000.0),
    )
    assert ty.net_taxable == pytest.approx(1_900)
    assert ty.carryforward_loss == 0.0


def test_a_month_adds_its_dividends_without_the_yearly_cap():
    from stocks.portfolio.tax import Payment

    month = _with_dividends(
        [sale("AAA", "2024-01-02", "2025-06-01", 1_500, 500)],
        "2025-06",
        Payment("2025-06-10", 200.0),
        Payment("2025-07-10", 300.0),
    )
    assert month.dividends == pytest.approx(200)
    assert month.net_taxable == pytest.approx(-800)


def _year(realized, year: int, *paid):
    from stocks.portfolio import tax

    return tax.get("ES").fiscal_year(realized, year, {}, None, list(paid))


def test_an_earlier_loss_comes_off_a_later_gain():
    book = [
        sale("AAA", "2023-01-02", "2025-03-01", 4_000, 1_000),
        sale("BBB", "2023-01-02", "2026-03-01", 1_000, 3_000),
        sale("CCC", "2023-01-02", "2027-03-01", 1_000, 3_000),
    ]
    assert _year(book, 2025).carryforward_loss == pytest.approx(3_000)
    second = _year(book, 2026)
    assert second.brought_forward == pytest.approx(2_000)
    assert (second.net_taxable, second.estimated_tax) == (0, 0)
    assert second.carryforward_loss == pytest.approx(1_000)
    third = _year(book, 2027)
    assert third.net_taxable == pytest.approx(1_000)
    assert third.estimated_tax == pytest.approx(190)
    assert third.carryforward_loss == 0
    assert "brought_note" in [n.key for n in third.notes()]


@pytest.mark.parametrize(("year", "used", "left"), [(2029, 500, 0), (2030, 0, 0)])
def test_a_loss_lives_four_years(year, used, left):
    book = [
        sale("AAA", "2023-01-02", "2025-03-01", 2_000, 1_000),
        sale("BBB", "2023-01-02", f"{year}-03-01", 1_000, 1_500),
    ]
    ty = _year(book, year)
    assert ty.brought_forward == pytest.approx(used)
    assert ty.carryforward_loss == pytest.approx(left)


def test_the_oldest_loss_goes_first():
    from stocks.portfolio.tax.es import settle_year

    out = settle_year(2027, 500, 0, ((2024, 400.0), (2025, 400.0)), ())
    assert out.gains_left == ((2025, pytest.approx(300)),)


def test_the_quarter_is_one_cap_for_new_and_old_losses():
    """AEAT, manual de Renta 2025: 4,000 positive gives a cap of 1,000; the
    year's own 800 leaves 200 of it for earlier years."""
    from stocks.portfolio.tax.es import settle_year

    out = settle_year(2025, 4_000, -800, (), ((2022, 1_500.0),))
    assert out.gains_base == pytest.approx(3_000)
    assert out.brought == pytest.approx(200)
    assert out.income_left == ((2022, pytest.approx(1_300)),)


def test_an_earlier_loss_meets_gains_before_dividends():
    from stocks.portfolio.tax.es import settle_year

    out = settle_year(2026, 1_000, 2_000, ((2025, 3_000.0),), ())
    assert (out.gains_base, out.income_base) == (0, pytest.approx(1_500))
    assert out.gains_left == ((2025, pytest.approx(1_500)),)


def test_all_years_report_the_last_balance_not_a_sum():
    from stocks.portfolio import tax

    book = [
        sale("AAA", "2023-01-02", "2025-03-01", 4_000, 1_000),
        sale("BBB", "2023-01-02", "2026-03-01", 1_000, 2_000),
    ]
    total = tax.total_of([_year(book, 2025), _year(book, 2026)])
    kpis = {k.key: k.value for k in total.kpis()}
    assert kpis["carryforward_loss"] == pytest.approx(2_000)
    # 2026 is wiped out by 2025's loss, which must not come off a second time.
    assert kpis["net_taxable"] == 0


def test_the_balance_carried_is_the_one_the_year_before_reports():
    """With a loss the two-month rule blocks in one year and frees in the next."""
    from stocks.portfolio import tax
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.positions import build
    from stocks.portfolio.tax import Payment

    def row(n, day, ticker, action, quantity, price):
        return Transaction(id=n, date=day, ticker=ticker, action=action,
                           quantity=quantity, price=price, currency="EUR")

    txs = [
        row(1, "2023-01-10", "AAA", "buy", 100, 50),
        row(2, "2023-01-10", "BBB", "buy", 100, 50),
        row(3, "2024-06-03", "AAA", "sell", 100, 30),  # -2,000, blocked in part
        row(4, "2024-06-20", "AAA", "buy", 40, 30),  # 40 of 100: 800 deferred
        row(5, "2025-03-03", "AAA", "sell", 40, 30),  # frees the 800
        row(6, "2026-03-03", "BBB", "sell", 100, 80),  # +3,000
    ]
    _, realized = build(txs, base="EUR", matching="fifo")
    paid = [Payment("2024-05-02", 400.0), Payment("2025-05-02", 400.0)]
    years = [
        tax.get("ES").fiscal_year(realized, y, tax.buy_dates(txs), None, paid)
        for y in (2024, 2025, 2026)
    ]
    # 1,200 less a quarter of 400; then 800 more, less another quarter.
    assert [y.carryforward_loss for y in years] == pytest.approx([1_100, 1_800, 0])
    for before, after in zip(years, years[1:], strict=False):
        reached = sum(left for _, left in (*after.gains_in, *after.income_in))
        assert reached == pytest.approx(before.carryforward_loss)
    assert years[2].net_taxable == pytest.approx(1_200)


def test_foreign_tax_comes_off_the_bill():
    from stocks.portfolio.tax import Payment

    ty = _year([], 2025, Payment("2025-06-10", 1_000.0, foreign_tax=150.0))
    assert ty.net_taxable == pytest.approx(1_000)
    assert ty.estimated_tax == pytest.approx(190 - 150)
    assert "foreign_credit" in [k.key for k in ty.kpis()]


def test_the_credit_never_passes_the_spanish_tax_on_it():
    from stocks.portfolio.tax import Payment

    # The loss takes 250 of the 1,000: 750 taxed at 19 % is 142.50, under 150.
    ty = _year(
        [sale("AAA", "2024-01-02", "2025-03-01", 1_500, 500)],
        2025,
        Payment("2025-06-10", 1_000.0, foreign_tax=150.0),
    )
    assert ty.foreign_credit == pytest.approx(142.5)
    assert ty.estimated_tax == pytest.approx(0)


def test_custody_comes_off_the_dividends_only():
    from stocks.portfolio.tax import Payment

    ty = _year(
        [], 2025, Payment("2025-06-10", 100.0), Payment("2025-07-01", 0.0, cost=30.0)
    )
    assert (ty.dividends, ty.net_taxable) == (100, pytest.approx(70))


def test_the_feed_reads_custody_and_foreign_tax_off_the_ledger():
    from stocks.portfolio import dividends
    from stocks.portfolio.ledger import Transaction

    def row(ticker, action, price, fee=0.0, note=""):
        return Transaction(date="2025-06-10", ticker=ticker, action=action,
                           price=price, fee=fee, currency="EUR", note=note)

    paid = dividends.payments([
        row("KO", "dividend", 100, 30),  # no W-8BEN: 15 is Spain's to credit
        row("SAN.MC", "dividend", 100, 19),  # a prepayment, not a foreign tax
        row("PDD", "fee", 2, note="ibkr ADR custody"),
        row("KO", "fee", 0, 3, note="Comisión de custodia"),
        row("KO", "fee", 5, note="market data"),
        row("KO", "fee", 9),
    ], to_base=lambda amount, *_: amount)
    assert [p.foreign_tax for p in paid] == [15, 0, 0, 0]
    assert [p.cost for p in paid] == [0, 0, 2, 3]


def test_other_jurisdictions_ignore_dividends():
    from stocks.portfolio import tax
    from stocks.portfolio.tax import Payment

    ty = tax.get("US").fiscal_period(
        [sale("AAA", "2024-01-02", "2025-03-01", 1_000, 1_500)],
        "2025", {}, None, [Payment("2025-06-10", 200.0)],
    )
    assert ty.dividends == 0.0
    assert ty.net_taxable == pytest.approx(500)
