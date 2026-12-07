"""Margins, pay in shares and the Piotroski score, from hand-built statements."""

import pandas as pd

from stocks.analysis import statements
from stocks.data.fundamentals import RawFundamentals


def _frame(rows: dict[str, list[float]]) -> pd.DataFrame:
    years = [pd.Timestamp("2024-12-31"), pd.Timestamp("2023-12-31")]
    years.append(pd.Timestamp("2022-12-31"))
    # Newest first; the oldest year repeats the middle one's figures.
    data = {k: [*v, v[-1]] for k, v in rows.items()}
    return pd.DataFrame(data, index=years).T


def _company() -> RawFundamentals:
    return RawFundamentals(
        ticker="X",
        income=_frame(
            {
                "Total Revenue": [1000, 800],
                "Gross Profit": [600, 440],
                "Operating Income": [300, 200],
                "Net Income": [200, 100],
            }
        ),
        balance=_frame(
            {
                "Total Assets": [1000, 1000],
                "Current Assets": [500, 400],
                "Current Liabilities": [250, 250],
                "Long Term Debt": [100, 200],
                "Ordinary Shares Number": [100, 100],
            }
        ),
        cashflow=_frame(
            {
                "Operating Cash Flow": [300, 150],
                "Capital Expenditure": [-100, -50],
                "Free Cash Flow": [200, 100],
                "Stock Based Compensation": [50, 20],
            }
        ),
    )


def test_margins_are_shares_of_revenue_oldest_first():
    rows = statements.margins(_company())
    assert [r.year for r in rows] == sorted(r.year for r in rows)
    last = rows[-1]
    assert (last.gross, last.operating, last.net, last.fcf) == (60.0, 30.0, 20.0, 20.0)


def test_real_free_cash_takes_share_pay_out():
    last = statements.stock_pay(_company())[-1]
    assert last.real_fcf == 150.0
    assert last.sbc_pct_fcf == 25.0


def test_an_improving_company_passes_every_sign():
    h = statements.health(_company())
    assert h.score == 9 and h.judged == 9


def test_signs_that_need_a_third_year_are_left_out_not_failed():
    raw = _company()
    raw.income, raw.balance, raw.cashflow = (
        f.iloc[:, :2] for f in (raw.income, raw.balance, raw.cashflow)
    )
    h = statements.health(raw)
    assert h.judged == 7 and h.score == 7


def test_a_bank_has_no_score():
    raw = RawFundamentals(
        ticker="B",
        income=_frame({"Total Revenue": [100, 90], "Net Income": [20, 18]}),
        balance=_frame({"Total Assets": [1000, 900]}),
        cashflow=_frame({"Operating Cash Flow": [30, 25]}),
    )
    assert statements.is_financial(raw)
    assert statements.health(raw).score is None
    assert statements.stock_pay(raw) == []


def test_dividend_record_counts_complete_years_and_raises():
    from datetime import date

    from stocks.analysis import payout
    from stocks.data.dividends import DividendHistory

    pays = tuple(
        (f"{y}-06-01", amount)
        for y, amount in [(2019, 1.0), (2020, 1.0), (2021, 1.1), (2022, 1.2), (2023, 1.3),
                          (2024, 1.4), (2025, 1.5), (2026, 0.7)]
    )
    made = payout.record(DividendHistory("X", pays, "USD"), date(2026, 12, 5))
    assert [r.year for r in made.years][0] == 2025  # 2026 is partial: left out
    assert made.streak == 5  # 2021..2025 each above the year before; 2020 was flat
    assert round(made.cagr_pct, 1) == 8.4  # 1.0 (2020) to 1.5 (2025)


def test_a_gap_year_breaks_the_run_and_the_growth_rate():
    from datetime import date

    from stocks.analysis import payout
    from stocks.data.dividends import DividendHistory

    pays = tuple((f"{y}-06-01", 1.0 + i) for i, y in enumerate([2019, 2021, 2022]))
    made = payout.record(DividendHistory("X", pays, "USD"), date(2026, 12, 5))
    assert made.streak == 1 and made.cagr_pct is None
