"""Fetch raw fundamentals (snapshot + annual statements) via yfinance.

yfinance is the *loading* source (free, no key). It is NOT the verification
source — see stocks.analysis.fundamentals.KPI_SOURCES for where each KPI
should be cross-checked (SEC EDGAR primary for US filers).

Every request here goes through `data.fetch`: the shared `.info` memo, and the
circuit breaker in front of it. This module used to call yfinance raw — fine
for one ticker page, ruinous for a screen, and a sector scan is two hundred
companies at roughly five requests each.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from stocks.data import fetch

#: What only the figures half of Yahoo's answer for a company carries. A
#: throttled Yahoo answers the quote (price, market cap, forward P/E) and
#: drops the rest, in more than one shape; none of these three survives any.
_FIGURES_ONLY = ("enterpriseValue", "totalDebt", "operatingMargins")


def quote_only(blob: dict) -> bool:
    """Yahoo answered a company's quote without its figures.

    Such a blob reads like a company with no debt and no margin: scored, it
    stood on the map for hours as a valuation. Only a company Yahoo is known
    to describe counts (`fetch.info` fills the industry it gave before): a
    preferred share or a fresh listing has no figures on its best day, and
    refusing those would leave their page without an answer for good."""
    described = blob.get("industry") or blob.get("sector")
    bare = not any(k in blob for k in _FIGURES_ONLY)
    return blob.get("quoteType") == "EQUITY" and bool(described) and bare


@dataclass
class RawFundamentals:
    """One ticker's raw fundamental data, annual statements newest-first."""

    ticker: str
    info: dict = field(default_factory=dict)
    income: pd.DataFrame = field(default_factory=pd.DataFrame)
    balance: pd.DataFrame = field(default_factory=pd.DataFrame)
    cashflow: pd.DataFrame = field(default_factory=pd.DataFrame)
    income_q: pd.DataFrame = field(default_factory=pd.DataFrame)
    # Where the annual rows were audited, when a primary source was laid over
    # Yahoo's ("ESEF" for EU/UK issuers, see stocks.data.esef) and which fiscal
    # years it covers. None = Yahoo's own figures.
    source: str | None = None
    source_years: tuple[str, ...] = ()


SHARES_ROW = "Diluted Average Shares"


# How far a year's own change in shares may sit from the split's factor and
# still be the split: Sezzle's 6:1 reads 6.28 with a year of issuing in it.
_SPLIT_SLACK = 1.25


def _one_basis(counts: pd.Series, info: dict) -> pd.Series:
    """`counts` (newest first) with every year on today's side of the last split.

    Yahoo restates the balance sheets for a split it knows of, but not always
    the oldest ones: Sezzle's 2022 stood at 5.4M shares beside 34M for 2023 to
    2025, all before its 6:1 split, and read as 84 % of dilution a year. A step
    between two such years that is the size of the split is the split.
    """
    try:
        new, old = (float(x) for x in str(info["lastSplitFactor"]).split(":"))
        factor = new / old
        day = pd.Timestamp(info["lastSplitDate"], unit="s")
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return counts
    if factor <= 0 or 1 / _SPLIT_SLACK < factor < _SPLIT_SLACK:
        return counts
    out = counts.copy()
    dates = pd.to_datetime(out.index, errors="coerce")
    for i in range(1, len(out)):
        newer, older = out.iloc[i - 1], out.iloc[i]
        if not (newer > 0 and older > 0) or not dates[i] < day:
            continue
        if 1 / _SPLIT_SLACK < newer / older / factor < _SPLIT_SLACK:
            out.iloc[i:] = out.iloc[i:] * factor
            break
    return out


def with_shares(income: pd.DataFrame, balance: pd.DataFrame, info: dict) -> pd.DataFrame:
    """`income` carrying a share-count row when Yahoo's own is missing.

    Yahoo dropped "Diluted Average Shares" from the statements; every per-share
    figure (DCF, dilution, moat) reads it. The balance sheet's "Ordinary
    Shares Number" is the period-end count for the same years, and the quote's
    `sharesOutstanding` stands in for the newest year when that is absent too.
    A row Yahoo does give is left untouched.
    """
    if income is None or income.empty or SHARES_ROW in income.index:
        return income
    counts = pd.Series(dtype=float, index=income.columns)
    if balance is not None and "Ordinary Shares Number" in balance.index:
        held = balance.loc["Ordinary Shares Number"]
        counts = _one_basis(held.reindex(income.columns).astype(float), info or {})
    if counts.isna().all():
        now = (info or {}).get("sharesOutstanding")
        if not now:
            return income
        counts.iloc[0] = float(now)
    out = income.copy()
    out.loc[SHARES_ROW] = counts
    return out


def fetch_fundamentals(ticker: str) -> RawFundamentals:
    """Download snapshot info + annual + quarterly statements for one ticker.

    Raises `YFRateLimitError` when the host is cooling off, without touching
    the network — callers already degrade on it (`analysis.screener` turns it
    into an all-n/a row rather than aborting a whole screen). A quote without
    its figures (`quote_only`) is the same throttle answering by halves and
    raises the same: the last whole answer in the memo stands in for it.

    `.info` comes from `fetch.info`, which memoizes it for 120s and records the
    facts that never move — sector, country, currency, quoteType — in the
    on-disk profile memo. That side effect is why a sector scan classifies
    every company it touches for free.
    """
    symbol = fetch.resolve(ticker)
    if fetch.unaskable(symbol):
        return RawFundamentals(ticker=ticker.upper())
    blob = fetch.retry(lambda: fetch.info(symbol))
    if quote_only(blob or {}):
        # Outside the ladder on purpose: the quote did answer, so this is no
        # reason to open the cooldown for every other request.
        raise YFRateLimitError()
    t = yf.Ticker(symbol)

    def statements():
        # One ladder for the four frames, not four. yfinance memoizes each one
        # on the Ticker instance, so a retry after a 429 on the last frame
        # re-requests that frame alone.
        return (t.financials, t.quarterly_financials, t.balance_sheet, t.cashflow)

    income, income_q, balance, cashflow = fetch.retry(statements)
    return RawFundamentals(
        # What the caller asked for, not what Yahoo calls it: an alias resolves
        # for the request, but `report.gather` and the comps table read these
        # rows back by the symbol they passed in.
        ticker=ticker.upper(),
        info=blob or {},
        income=with_shares(income, balance, blob or {}),
        income_q=income_q,
        balance=balance,
        cashflow=cashflow,
    )
