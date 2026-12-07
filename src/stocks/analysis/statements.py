"""Three reads of the annual statements the KPI grid already pulls: how the
margins moved, what stock pay costs against the cash a business makes, and
Piotroski's nine yes/no signs of financial health [derived].

Pure functions over `RawFundamentals`, so tests run offline. Every figure that
cannot be computed is None, never zero: a bank has no gross profit and a
company that pays nothing in shares has no share-based line, and both are
different claims from "0 %".
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from stocks.data.fundamentals import RawFundamentals

# Piotroski's F-score bands: 8-9 strong, 0-2 weak (Piotroski 2000).
HEALTHY_AT = 7
WEAK_AT = 3


def _row(frame: pd.DataFrame, *labels: str) -> pd.Series | None:
    """The first of these statement rows that exists, newest-first by year."""
    if frame is None or frame.empty:
        return None
    for label in labels:
        if label in frame.index:
            row = pd.to_numeric(frame.loc[label], errors="coerce")
            row.index = [getattr(c, "year", c) for c in row.index]
            if row.notna().any():
                return row
    return None


def _at(row: pd.Series | None, year) -> float | None:
    if row is None or year not in row.index:
        return None
    value = row[year]
    return None if pd.isna(value) else float(value)


def _ratio(num: float | None, den: float | None, scale: float = 100.0) -> float | None:
    if num is None or not den:
        return None
    return num / den * scale


def is_financial(raw: RawFundamentals) -> bool:
    """A bank or insurer: no current assets and no gross profit. Its cash flow
    is lending and deposits, so a free-cash-flow margin or Piotroski's
    liquidity and cash signs would say nothing true about it."""
    return _row(raw.balance, "Current Assets") is None and (
        _row(raw.income, "Gross Profit") is None
    )


def _years(raw: RawFundamentals) -> list:
    """Fiscal years the income statement covers, oldest first."""
    income = raw.income
    if income is None or income.empty:
        return []
    return sorted(getattr(c, "year", c) for c in income.columns)


@dataclass
class MarginYear:
    year: str
    gross: float | None
    operating: float | None
    net: float | None
    fcf: float | None


def margins(raw: RawFundamentals) -> list[MarginYear]:
    """Gross, operating, net and free-cash-flow margin per year, oldest first."""
    revenue = _row(raw.income, "Total Revenue")
    gross = _row(raw.income, "Gross Profit")
    operating = _row(raw.income, "Operating Income")
    net = _row(raw.income, "Net Income")
    fcf = None if is_financial(raw) else _row(raw.cashflow, "Free Cash Flow")
    out = []
    for year in _years(raw):
        rev = _at(revenue, year)
        out.append(
            MarginYear(
                year=str(year),
                gross=_ratio(_at(gross, year), rev),
                operating=_ratio(_at(operating, year), rev),
                net=_ratio(_at(net, year), rev),
                fcf=_ratio(_at(fcf, year), rev),
            )
        )
    return [
        m for m in out if any(v is not None for v in (m.gross, m.operating, m.net, m.fcf))
    ]


@dataclass
class PayYear:
    year: str
    sbc: float | None
    fcf: float | None
    real_fcf: float | None = None
    sbc_pct_revenue: float | None = None
    sbc_pct_fcf: float | None = None
    shares_change_pct: float | None = None


def stock_pay(raw: RawFundamentals) -> list[PayYear]:
    """Share-based pay, the free cash flow, and the cash left once pay in shares
    is counted as the cost it is. Oldest first; years without the pay line are
    left out, since a missing line is not a zero."""
    if is_financial(raw):
        return []
    sbc = _row(raw.cashflow, "Stock Based Compensation")
    fcf = _row(raw.cashflow, "Free Cash Flow")
    revenue = _row(raw.income, "Total Revenue")
    shares = _row(raw.balance, "Ordinary Shares Number", "Share Issued")
    years = _years(raw)
    out = []
    for i, year in enumerate(years):
        pay = _at(sbc, year)
        if pay is None:
            continue
        cash = _at(fcf, year)
        prior = _at(shares, years[i - 1]) if i else None
        now = _at(shares, year)
        out.append(
            PayYear(
                year=str(year),
                sbc=pay,
                fcf=cash,
                real_fcf=None if cash is None else cash - pay,
                sbc_pct_revenue=_ratio(pay, _at(revenue, year)),
                sbc_pct_fcf=_ratio(pay, cash) if cash and cash > 0 else None,
                shares_change_pct=(
                    _ratio(now - prior, prior) if now is not None and prior else None
                ),
            )
        )
    return out


@dataclass
class Signal:
    key: str
    group: str
    passed: bool | None


@dataclass
class Health:
    score: int | None
    judged: int
    signals: list[Signal] = field(default_factory=list)
    year: str | None = None


def health(raw: RawFundamentals) -> Health:
    """Piotroski's F-score for the latest year: nine signs, one point each.

    A sign needs two years of figures (some three). One whose inputs are
    missing is None and is left out of the score, which then reports how many
    were judged — an 8 out of 9 and an 8 out of 6 judged are different claims.
    """
    years = _years(raw)
    if len(years) < 2 or is_financial(raw):
        return Health(score=None, judged=0)
    y, p = years[-1], years[-2]
    pp = years[-3] if len(years) > 2 else None

    net = _row(raw.income, "Net Income")
    revenue = _row(raw.income, "Total Revenue")
    gross = _row(raw.income, "Gross Profit")
    assets = _row(raw.balance, "Total Assets")
    cfo = _row(raw.cashflow, "Operating Cash Flow")
    debt = _row(raw.balance, "Long Term Debt", "Total Debt")
    cur_a = _row(raw.balance, "Current Assets")
    cur_l = _row(raw.balance, "Current Liabilities")
    shares = _row(raw.balance, "Ordinary Shares Number", "Share Issued")

    def roa(year, before):
        return _ratio(_at(net, year), _at(assets, before), 1.0)

    def lev(year):
        return _ratio(_at(debt, year), _at(assets, year), 1.0)

    def current(year):
        return _ratio(_at(cur_a, year), _at(cur_l, year), 1.0)

    def margin(year):
        return _ratio(_at(gross, year), _at(revenue, year), 1.0)

    def turnover(year, before):
        return _ratio(_at(revenue, year), _at(assets, before), 1.0)

    def gt(a, b):
        return None if a is None or b is None else a > b

    roa_now, roa_prev = roa(y, p), (roa(p, pp) if pp is not None else None)
    cfo_now = _at(cfo, y)
    shares_now, shares_prev = _at(shares, y), _at(shares, p)
    net_now = _at(net, y)
    checks = [
        ("roa_positive", "profit", None if roa_now is None else roa_now > 0),
        ("cfo_positive", "profit", None if cfo_now is None else cfo_now > 0),
        ("roa_rising", "profit", gt(roa_now, roa_prev)),
        (
            "cash_beats_profit",
            "profit",
            None if cfo_now is None or net_now is None else cfo_now > net_now,
        ),
        ("debt_falling", "balance", gt(lev(p), lev(y))),
        ("liquidity_rising", "balance", gt(current(y), current(p))),
        (
            "no_new_shares",
            "balance",
            None
            if shares_now is None or shares_prev is None
            else shares_now <= shares_prev * 1.005,
        ),
        ("gross_margin_rising", "efficiency", gt(margin(y), margin(p))),
        (
            "turnover_rising",
            "efficiency",
            gt(turnover(y, p), turnover(p, pp)) if pp is not None else None,
        ),
    ]
    signals = [Signal(key=k, group=g, passed=v) for k, g, v in checks]
    judged = [s for s in signals if s.passed is not None]
    return Health(
        score=sum(1 for s in judged if s.passed) if len(judged) >= 5 else None,
        judged=len(judged),
        signals=signals,
        year=str(y),
    )


def latest_revenue(raw: RawFundamentals) -> float | None:
    """The newest fiscal year's revenue, or None."""
    years = _years(raw)
    return _at(_row(raw.income, "Total Revenue"), years[-1]) if years else None
