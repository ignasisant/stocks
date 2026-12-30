"""Why the book moved: the change in its value over a window, taken apart.

TWR and IRR say how much. This says where it came from, in the reporting
currency and in bars that add up exactly to `end - start`:

* contributions — net cash put in (buys incl. commission, minus sale proceeds),
  the ledger's own flows, the same ones the TWR and IRR strip out;
* price — each holding's move in its own currency, on the shares held the day
  before, at the previous day's rate (a trade day's close-versus-fill gap
  belongs here too);
* currency — the same shares' move from the rate alone;
* dividends — what the shares held were paid in the window, gross, on the
  ex-date (tax withheld never reaches the value path, so it is not a bar of
  its own);
* fees — trade commissions (a buy's cash includes it, the shares' value does not);
* other — whatever the steps above cannot place: a name carried at cost
  (no usable price) moves only by its flows, and anything else lands here
  instead of being buried in the price bar. Zero on a clean book;
* paid out — the same dividends leaving as cash. They are part of the result
  and not of the closing value, which holds shares only.

A merger moves no money, but it does move value from one name to another: the
source's holding leaves, the target's arrives. Left alone, the source would
read as a total loss and the target as a gift. So the day carries an internal
flow, out of the source and into the target, at what the arrived shares are
worth (the target's close, or the source's last value when the target has no
price yet). The two cancel in the contributions bar; each name keeps only its
own move.

The value path is at printed closes, so a price falls by the dividend on its
ex-date: the price bar carries the fall and the dividend bar the payment. The
payments are the path's own (`Leg.paid`), read off the prices, the same ones
the TWR and IRR count; the ledger's rows may be missing, net, or weeks later.
A name without a usable price is carried at cost and has none.

A pure function over `injected_vs_value`'s own legs and the ledger — no fetches.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from stocks.data.fx import ToBase, converter
from stocks.portfolio import mergers, transfers

# Below this (in base currency) an "other" residual is rounding, not a bar.
OTHER_FLOOR = 0.5


@dataclass
class Attribution:
    start: str
    end: str
    start_value: float = 0.0
    contributions: float = 0.0
    price: float = 0.0
    fx: float = 0.0
    dividends: float = 0.0
    fees: float = 0.0
    other: float = 0.0
    paid_out: float = 0.0
    end_value: float = 0.0
    # ticker -> price + currency + income + costs (contributions excluded)
    movers: dict[str, float] = field(default_factory=dict)

    @property
    def residual(self) -> float:
        """end - (start + every bar): zero by construction, kept as the check."""
        return self.end_value - (
            self.start_value
            + self.contributions
            + self.price
            + self.fx
            + self.dividends
            + self.fees
            + self.other
            + self.paid_out
        )

    @property
    def result(self) -> float:
        """What the window made: every bar but the money that came and went."""
        return self.price + self.fx + self.dividends + self.fees + self.other


def _ledger_arrays(transactions, idx: pd.DatetimeIndex, base: str, to_base: ToBase):
    """ticker -> dict of per-day arrays (flow, fee) in `base`."""
    out: dict[str, dict[str, np.ndarray]] = {}
    n = len(idx)
    rows = transfers.normalize(transfers.relabel(list(transactions)))
    for t in rows:
        if t.action not in ("buy", "sell"):
            continue
        pos = idx.get_indexer([pd.Timestamp(t.date)])[0]
        if pos < 0:
            continue
        row = out.setdefault(t.ticker, {k: np.zeros(n) for k in ("flow", "fee")})
        if t.action == "buy":
            row["flow"][pos] += to_base(t.quantity * t.price + t.fee, t.currency, t.date)
            row["fee"][pos] += to_base(t.fee, t.currency, t.date)
        else:
            row["flow"][pos] -= to_base(t.quantity * t.price - t.fee, t.currency, t.date)
            row["fee"][pos] += to_base(t.fee, t.currency, t.date)
    return out, rows


def _merger_flows(rows, idx: pd.DatetimeIndex, legs, ledger) -> None:
    """Book each merger as value leaving its source and reaching its target.

    The amount is the arrived shares at the target's close that day, or the
    source's value the day before when the target is not marked yet.
    """
    n = len(idx)
    arrived = {
        (t.date, t.ticker.upper()): t.quantity
        for t in rows
        if t.action == mergers.MERGER_IN
    }
    by_name = {name.upper(): name for name in legs}
    for m in mergers.pairs(rows):
        src, tgt = by_name.get(m.source), by_name.get(m.target)
        # The first day on or after the merger: the value path steps there.
        pos = int(np.searchsorted(idx.values, np.datetime64(m.date)))
        if src is None or tgt is None or not 0 < pos < n:
            continue
        leg = legs[tgt]
        amount = np.nan
        if bool(leg.marked.iloc[pos]):
            shares = arrived.get((m.date, m.target), 0.0)
            amount = shares * float(leg.px.iloc[pos]) * float(leg.rate.iloc[pos])
        if not np.isfinite(amount):
            amount = float(legs[src].value.iloc[pos - 1])
        for name, sign in ((src, -1.0), (tgt, 1.0)):
            row = ledger.setdefault(name, {k: np.zeros(n) for k in ("flow", "fee")})
            row["flow"][pos] += sign * amount


def attribution(
    hist: pd.DataFrame,
    transactions,
    start: pd.Timestamp | None = None,
    base: str = "EUR",
    to_base: ToBase | None = None,
) -> Attribution | None:
    """Decompose the book's value change from `start` (or inception) to the last day.

    `hist` is `book_history`'s frame, whose `attrs["legs"]` carry each name's
    shares, price and rate. `start` opens the window at that day's close (the
    first day on or after it), exactly as `/portfolio/performance` anchors its
    buy-in; a window reaching back before the first trade is inception.
    None when there is nothing to take apart.
    """
    legs = hist.attrs.get("legs") if not hist.empty else None
    if not legs:
        return None
    to_base = to_base or converter(base)
    idx = pd.DatetimeIndex(hist.index)
    n = len(idx)
    first = 0  # first step; the opening value is the day before it
    if start is not None and start > idx[0]:
        after = int(np.searchsorted(idx.to_numpy(), start.to_datetime64()))
        if after < n:
            first = after + 1
        # else: the window starts past the data; fall back to inception
    steps = np.arange(first, n)
    if not len(steps):
        return None
    ledger, rows = _ledger_arrays(transactions, idx, base, to_base)
    _merger_flows(rows, idx, legs, ledger)

    total = hist["value"].to_numpy(dtype=float)
    result = Attribution(
        start=str(idx[first - 1 if first else 0].date()),
        end=str(idx[-1].date()),
        start_value=float(total[first - 1]) if first else 0.0,
        end_value=float(total[-1]),
    )
    zeros = np.zeros(n)
    for ticker, leg in legs.items():
        v = leg.value.to_numpy(dtype=float)
        q = leg.shares.to_numpy(dtype=float)
        marked = leg.marked.to_numpy(dtype=bool)
        px = leg.px.to_numpy(dtype=float) if leg.px is not None else np.full(n, np.nan)
        rt = (
            leg.rate.to_numpy(dtype=float) if leg.rate is not None else np.full(n, np.nan)
        )
        led = ledger.get(ticker, {})
        flow = led.get("flow", zeros)
        fee = led.get("fee", zeros)
        div = leg.paid.to_numpy(dtype=float) if leg.paid is not None else zeros

        k = steps
        prev = k - 1
        has_prev = prev >= 0
        p = np.where(has_prev, prev, 0)
        v_prev = np.where(has_prev, v[p], 0.0)
        ok_prev = has_prev & marked[p]
        with np.errstate(invalid="ignore"):
            price_part = np.where(ok_prev, q[p] * (px[k] - px[p]) * rt[p], 0.0)
            fx_part = np.where(ok_prev, q[p] * px[k] * (rt[k] - rt[p]), 0.0)
        price_part = np.nan_to_num(price_part)
        fx_part = np.nan_to_num(fx_part)
        dv = v[k] - v_prev
        m = marked[k]
        resid = dv - flow[k] + fee[k] - price_part - fx_part

        price = np.where(m, price_part + resid, 0.0)
        fx = np.where(m, fx_part, 0.0)
        divs = div[k]
        costs = np.where(m, -fee[k], 0.0)
        other = np.where(m, 0.0, dv - flow[k])

        result.contributions += float(flow[k].sum())
        result.price += float(price.sum())
        result.fx += float(fx.sum())
        result.dividends += float(divs.sum())
        result.paid_out -= float(divs.sum())
        result.fees += float(costs.sum())
        result.other += float(other.sum())
        effect = float((price + fx + divs + costs + other).sum())
        if effect:
            result.movers[ticker] = effect

    if abs(result.other) < OTHER_FLOOR:
        result.price += result.other
        result.other = 0.0
    return result
