"""Another coin to hold instead of one sold at a loss.

A repurchase rule defers a loss when the *same* asset comes back, and each
coin is its own asset (DGT V0525-25: units are homogeneous "dentro de cada
tipo o protocolo"). So money moved from SOL to ETH stays in crypto with the
loss kept. The exception is a coin itself sold at a loss while its own window
is open: buying that one back defers the earlier loss, so it is never named.

A measurement (which large coin moved most like it), not a recommendation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date

import pandas as pd

from stocks.data.crypto import split_pair
from stocks.portfolio.tax.base import window_end

# The large, liquid coins a swap may name. Short on purpose: a small coin that
# happened to track this one for a year is not a stand-in for it.
POOL = ("BTC", "ETH", "SOL", "BNB", "XRP")
DAYS = 365
MIN_DAYS = 180
# Below this the two do not move alike, and nothing is named.
MIN_CORR = 0.7


def rank(coin: str, closes: Mapping[str, pd.Series]) -> list[tuple[str, float]]:
    """(other coin, correlation of daily returns over the last year), closest
    first; `closes` is keyed by coin and holds `coin` itself."""
    own = closes.get(coin)
    if own is None or own.empty:
        return []
    mine = own.pct_change(fill_method=None).tail(DAYS)
    out = []
    for other, close in closes.items():
        if other == coin or close is None or close.empty:
            continue
        both = pd.concat([mine, close.pct_change(fill_method=None)],
                         axis=1, join="inner").dropna()
        if len(both) < MIN_DAYS:
            continue
        corr = float(both.iloc[:, 0].corr(both.iloc[:, 1]))
        if corr >= MIN_CORR:
            out.append((other, corr))
    return sorted(out, key=lambda pair: -pair[1])


def barred(realized: Iterable, jurisdiction, today: date) -> set[str]:
    """Coins sold at a loss whose own repurchase window is still open."""
    out = set()
    for sale in realized:
        pair = split_pair(sale.ticker)
        if pair is None or sale.gain >= 0:
            continue
        clear = window_end(date.fromisoformat(sale.sell_date[:10]),
                           jurisdiction.warning_window(sale.ticker))
        if clear is not None and clear > today:
            out.add(pair[0])
    return out
