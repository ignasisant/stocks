"""Recurring-EPS line tests: pure maths over synthetic frames, no network."""

import math
from datetime import date

import pandas as pd

from stocks.analysis.recurring_eps import TAX_RATE, one_off_per_share, recurring_quarters

Q1, Q2, Q3 = date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30)
FY = date(2025, 12, 31)


def _frame(rows, cols):
    return pd.DataFrame(rows, columns=cols)


def _one_offs(rows):
    # tag, end, filed, val, kind — as data.edgar._tagged_periods returns them.
    return _frame(rows, ["tag", "end", "filed", "val", "kind"])


def _shares(rows):
    return _frame(rows, ["end", "filed", "val", "kind"])


def _gaap(rows):
    return _frame(rows, ["end", "filed", "eps", "kind"])


def test_gain_is_taxed_and_removed_per_share():
    one = _one_offs([("GainLossOnSaleOfBusiness", Q1, date(2025, 5, 1), 100e6, "Q")])
    shares = _shares([(Q1, date(2025, 5, 1), 10e6, "Q")])
    out = one_off_per_share(one, shares)
    assert len(out) == 1
    # Negative: a gain taken out lowers the recurring figure.
    expected = -100e6 * (1 - TAX_RATE) / 10e6
    assert math.isclose(out.iloc[0]["eps"], expected)


def test_loss_on_a_gain_tag_is_not_added_back():
    one = _one_offs([("GainLossOnSaleOfBusiness", Q1, date(2025, 5, 1), -50e6, "Q")])
    shares = _shares([(Q1, date(2025, 5, 1), 10e6, "Q")])
    assert one_off_per_share(one, shares).empty


def test_gain_without_share_count_is_nan_not_zero():
    one = _one_offs([("GainLossOnSaleOfBusiness", Q1, date(2025, 5, 1), 100e6, "Q")])
    out = one_off_per_share(one, _shares([]))
    assert len(out) == 1
    assert math.isnan(out.iloc[0]["eps"])


def test_same_event_tagged_twice_in_one_family_counted_once():
    filed = date(2025, 5, 1)
    one = _one_offs([
        ("GainLossOnSaleOfBusiness", Q1, filed, 100e6, "Q"),
        ("GainLossOnDispositionOfAssets1", Q1, filed, 100e6, "Q"),
    ])
    shares = _shares([(Q1, filed, 10e6, "Q")])
    out = one_off_per_share(one, shares)
    assert math.isclose(out.iloc[0]["eps"], -100e6 * (1 - TAX_RATE) / 10e6)


def test_debt_extinguishment_is_its_own_family_and_adds_up():
    filed = date(2025, 5, 1)
    one = _one_offs([
        ("GainLossOnSaleOfBusiness", Q1, filed, 100e6, "Q"),
        ("GainsLossesOnExtinguishmentOfDebt", Q1, filed, 20e6, "Q"),
    ])
    shares = _shares([(Q1, filed, 10e6, "Q")])
    out = one_off_per_share(one, shares)
    expected = -(100e6 + 20e6) * (1 - TAX_RATE) / 10e6
    assert math.isclose(out.iloc[0]["eps"], expected)


def test_equity_fair_value_gain_is_taken_out_once_and_a_loss_stays():
    filed = date(2025, 5, 1)
    one = _one_offs([
        ("EquitySecuritiesFvNiGainLoss", Q1, filed, 100e6, "Q"),
        ("DebtAndEquitySecuritiesGainLoss", Q1, filed, 100e6, "Q"),
        ("EquitySecuritiesFvNiGainLoss", Q2, filed, -50e6, "Q"),
    ])
    shares = _shares([(Q1, filed, 10e6, "Q"), (Q2, filed, 10e6, "Q")])
    out = one_off_per_share(one, shares)
    assert len(out) == 1  # the Q2 loss is not a gain: left in
    assert math.isclose(out.iloc[0]["eps"], -100e6 * (1 - TAX_RATE) / 10e6)


def test_discontinued_ops_are_taken_out_of_gaap():
    gaap = _gaap([
        (Q1, date(2025, 5, 1), 2.0, "Q"),
        (Q2, date(2025, 8, 1), 3.0, "Q"),
        (FY, date(2026, 2, 15), 10.0, "FY"),
    ])
    disc = _frame(
        [(Q1, date(2025, 5, 1), 0.5, "Q"), (Q2, date(2025, 8, 1), 0.0, "Q")],
        ["end", "filed", "val", "kind"],
    )
    out = recurring_quarters(gaap, {"disc_ps": disc}, {}).set_index("end")["eps"]
    assert math.isclose(out[Q1], 1.5)
    assert math.isclose(out[Q2], 3.0)


def test_q4_recurring_is_derived_from_fy_minus_three_quarters():
    filed = date(2026, 2, 15)
    gaap = _gaap([
        (Q1, date(2025, 5, 1), 1.0, "Q"),
        (Q2, date(2025, 8, 1), 2.0, "Q"),
        (Q3, date(2025, 11, 1), 3.0, "Q"),
        (FY, filed, 10.0, "FY"),  # Q4 GAAP = 4.0
    ])
    one = _one_offs([("GainLossOnSaleOfBusiness", FY, filed, 40e6, "FY")])
    shares = _shares([(FY, filed, 10e6, "FY")])
    out = recurring_quarters(gaap, {"one_offs": one, "shares": shares}, {})
    q4 = out.set_index("end")["eps"][FY]
    assert math.isclose(q4, 4.0 - 40e6 * (1 - TAX_RATE) / 10e6)


def test_unknown_share_count_blanks_the_quarter_only():
    filed = date(2025, 5, 1)
    gaap = _gaap([
        (Q1, filed, 2.0, "Q"),
        (Q2, date(2025, 8, 1), 3.0, "Q"),
    ])
    one = _one_offs([("GainLossOnSaleOfBusiness", Q1, filed, 100e6, "Q")])
    out = recurring_quarters(gaap, {"one_offs": one, "shares": _shares([])}, {})
    by_end = out.set_index("end")["eps"]
    assert math.isnan(by_end[Q1])
    assert math.isclose(by_end[Q2], 3.0)


def test_no_inputs_leaves_gaap_untouched():
    gaap = _gaap([(Q1, date(2025, 5, 1), 2.0, "Q")])
    out = recurring_quarters(gaap, {}, {})
    assert math.isclose(out.iloc[0]["eps"], 2.0)


def test_a_period_without_its_own_share_count_borrows_the_nearest():
    filed = date(2025, 5, 1)
    one = _one_offs([("EquitySecuritiesFvNiGainLoss", Q1, filed, 100e6, "Q")])
    shares = _shares([(Q2, filed, 10e6, "Q")])
    out = one_off_per_share(one, shares)
    assert math.isclose(out.iloc[0]["eps"], -100e6 * (1 - TAX_RATE) / 10e6)


def test_an_unknown_stretch_stays_blank_instead_of_carrying_the_last_figure():
    import pandas as pd

    from stocks.analysis.pe_history import (
        RECURRING_MAX_AGE_DAYS,
        pe_series,
        reconstruct_ttm_eps,
    )

    ends = pd.date_range("2019-03-31", periods=12, freq="QE")
    eps = [1.0] * 4 + [float("nan")] * 3 + [1.0] * 5
    quarters = pd.DataFrame({
        "end": [d.date() for d in ends],
        "filed": [(d + pd.Timedelta(days=30)).date() for d in ends],
        "eps": eps,
    })
    known = reconstruct_ttm_eps(quarters)
    days = pd.date_range("2019-03-01", "2022-03-31", freq="D")
    close = pd.Series(10.0, index=days)
    pe = pe_series(close, known, max_age_days=RECURRING_MAX_AGE_DAYS)
    assert pe.loc["2020-07-01":"2021-10-01"].empty
    assert not pe.loc["2021-12-01":].empty


def test_a_missing_share_count_is_worked_out_from_net_income_and_eps():
    from stocks.data.edgar import _shares_filled

    filed = date(2025, 5, 1)
    reported = _one_offs([
        ("WeightedAverageNumberOfDilutedSharesOutstanding", Q1, filed, 10e6, "Q"),
    ])
    income = _one_offs([
        ("NetIncomeLoss", Q1, filed, 99e6, "Q"),
        ("NetIncomeLoss", Q2, filed, 50e6, "Q"),
        ("NetIncomeLoss", Q3, filed, -5e6, "Q"),
    ])
    eps = _frame(
        [(Q1, filed, 9.9, "Q"), (Q2, filed, 2.5, "Q"), (Q3, filed, -0.5, "Q")],
        ["end", "filed", "eps", "kind"],
    )
    out = _shares_filled(reported, income, eps).set_index("end")["val"]
    assert math.isclose(out[Q1], 10e6)  # reported wins, not recomputed
    assert math.isclose(out[Q2], 20e6)  # 50M / 2.5
    assert Q3 not in out.index  # a loss gives no share count
