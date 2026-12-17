"""Recurring EPS: GAAP diluted EPS without the one-off gains.

The valuation chart's main line is GAAP. This is the second, dashed line: the
same quarters with two things taken out, each per diluted share:

- discontinued operations (already net of tax in the filing, read per share);
- pre-tax one-off gains the filer tagged in XBRL (a sale of a business, a
  disposal, a deconsolidation, a debt extinguishment, a fair-value gain on
  equity securities), taxed at a flat
  statutory rate and taken out.

Only gains are taken out, as asked: a benefit that will not repeat flatters
the multiple, and a charge is left in. Charges are left out on purpose: the
same impairment is tagged under several concepts (INTC's Q1 2026 charge sits
in goodwill, asset-impairment and restructuring tags alike), and summing them
double counts it.

It is an approximation, and the chart says so. A company's own "adjusted EPS"
is not in XBRL, and the tagged items miss whatever a filer left untagged. The
tax rate is the US federal 21%, not the filer's effective rate. A period with
no tagged gain counts as having none, so the line is only as complete as the
tagging. A year's gain that the quarters do not split is taken to fall in Q4,
since a Q4 event has no 10-Q of its own. A quarter whose gain has no share
count is left blank, not zero.

Pure functions over frames from `data.edgar.recurring_inputs`; no network.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta

import pandas as pd

from stocks.analysis.pe_history import discrete_quarters, split_factors

# US federal statutory rate, applied to every pre-tax one-off.
TAX_RATE = 0.21

# Gains, one family per kind of event. Within a family the first tag the filer
# reports for a period stands for it, so a sale that is tagged both as a
# business sale and as a disposal is counted once.
FAMILIES: list[tuple[int, list[str]]] = [
    (-1, ["GainLossOnSaleOfBusiness", "DeconsolidationGainOrLossAmount",
          "GainLossOnDispositionOfAssets1"]),
    (-1, ["GainsLossesOnExtinguishmentOfDebt"]),
    # Mark-to-market gains on equity stakes (Alphabet's private holdings, a
    # holding company's portfolio): they run through net income, swing the
    # quarter by tens of billions and do not repeat.
    (-1, ["EquitySecuritiesFvNiGainLoss", "DebtAndEquitySecuritiesGainLoss"]),
]

_EMPTY = pd.DataFrame(columns=["end", "filed", "eps"])


def _quarters_zero_filled(
    facts: pd.DataFrame, factors: Mapping[date, float]
) -> pd.DataFrame:
    """Discrete quarters for an item the filer reports only when it happens.

    `discrete_quarters` derives a Q4 only when all three quarters of the year
    are present. A one-off or a discontinued-ops item is usually absent from
    the quarters it did not touch, and a Q4 event has no Q4 10-Q at all, so
    there Q4 is the year's figure less the quarters that carry it, with the
    missing ones counted as none. A NaN quarter still propagates.
    """
    if facts is None or facts.empty:
        return _EMPTY.copy()
    df = facts.copy()
    df["eps"] = [
        float(eps) / factors.get(end, 1.0)
        for end, eps in zip(df["end"], df["eps"], strict=True)
    ]
    q = df[df["kind"] == "Q"]
    rows = [{"end": r.end, "filed": r.filed, "eps": r.eps} for r in q.itertuples()]
    q_ends = set(q["end"])
    for fy in df[df["kind"] == "FY"].itertuples():
        if fy.end in q_ends:
            continue  # a discrete Q4 was filed; nothing to derive
        year_start = fy.end - timedelta(days=370)
        inside = q[(q["end"] > year_start) & (q["end"] < fy.end)]
        # A plain sum: pandas' .sum() would skip a NaN quarter and hide it.
        taken = sum(float(v) for v in inside["eps"])
        rows.append({"end": fy.end, "filed": fy.filed, "eps": float(fy.eps) - taken})
    if not rows:
        return _EMPTY.copy()
    return pd.DataFrame(rows, columns=["end", "filed", "eps"]).sort_values(
        "end"
    ).reset_index(drop=True)


# How far a period's own share count may be borrowed from a neighbouring one.
# A diluted count moves a percent or two a quarter, so it prices a one-off well
# inside the chart's approximation; a period further out stays unknown.
SHARES_REACH_DAYS = 200


def _nearest_count(shares: pd.DataFrame | None, end: date) -> float | None:
    """The diluted count of the closest period within `SHARES_REACH_DAYS`."""
    if shares is None or shares.empty:
        return None
    gap = [abs((e - end).days) for e in shares["end"]]
    best = min(range(len(gap)), key=gap.__getitem__)
    if gap[best] > SHARES_REACH_DAYS:
        return None
    n = float(shares["val"].iloc[best])
    return n if n > 0 else None


def one_off_per_share(
    one_offs: pd.DataFrame | None, shares: pd.DataFrame | None
) -> pd.DataFrame:
    """Per-share after-tax one-offs for each period, as reported.

    Columns end/filed/eps/kind. Negative, since it is the gains taken out:
    `recurring_quarters` adds it to GAAP EPS, which lowers the figure. A period
    with a one-off and no diluted share count within reach (old filings) gets
    NaN: its figure is unknown, so every trailing window that holds it is left
    blank rather than read as zero.
    """
    cols = ["end", "filed", "eps", "kind"]
    if one_offs is None or one_offs.empty:
        return pd.DataFrame(columns=cols)
    usd: dict[tuple[date, str], float] = {}
    filed: dict[tuple[date, str], str] = {}
    for sign, tags in FAMILIES:
        claimed: dict[tuple[date, str], tuple[float, str]] = {}
        for tag in tags:
            sub = one_offs[one_offs["tag"] == tag]
            for row in sub.to_dict("records"):
                key = (row["end"], row["kind"])
                if key not in claimed:
                    # Gains only: a loss on the same tag is part of the earnings
                    # the reader is pricing, and stays in.
                    claimed[key] = (max(float(row["val"]), 0.0), row["filed"])
        for key, (val, when) in claimed.items():
            usd[key] = usd.get(key, 0.0) + sign * val
            filed[key] = min(filed.get(key, when), when)

    count = {
        (row["end"], row["kind"]): float(row["val"])
        for row in shares.to_dict("records")
    } if shares is not None and not shares.empty else {}
    rows = []
    for key, total in sorted(usd.items()):
        if total == 0:
            continue
        n = count.get(key) or _nearest_count(shares, key[0])
        eps = total * (1 - TAX_RATE) / n if n and n > 0 else float("nan")
        rows.append(
            {"end": key[0], "filed": filed[key], "eps": eps, "kind": key[1]}
        )
    return pd.DataFrame(rows, columns=cols)


def recurring_quarters(
    eps_facts: pd.DataFrame,
    inputs: Mapping[str, pd.DataFrame],
    splits: Mapping | pd.Series,
) -> pd.DataFrame:
    """Split-adjusted quarterly recurring EPS, shaped like `discrete_quarters`.

    GAAP quarters minus discontinued-operations EPS plus the after-tax one-offs
    per share. A quarter whose one-offs have no share count is NaN, and
    `reconstruct_ttm_eps` drops the windows it sits in. An empty frame when
    there is no GAAP EPS to start from.
    """
    if eps_facts is None or eps_facts.empty:
        return _EMPTY.copy()
    ends = sorted(set(eps_facts["end"]))
    for frame in (inputs.get("disc_ps"), inputs.get("one_offs")):
        if frame is not None and not frame.empty:
            ends = sorted(set(ends) | set(frame["end"]))
    factors = split_factors(splits, ends)

    gaap = discrete_quarters(eps_facts, factors).set_index("end")

    disc = inputs.get("disc_ps")
    disc_q = _EMPTY.copy()
    if disc is not None and not disc.empty:
        disc_facts = pd.DataFrame({
            "end": disc["end"], "filed": disc["filed"],
            "eps": disc["val"], "kind": disc["kind"],
        })
        disc_q = _quarters_zero_filled(disc_facts, factors)

    per_share = one_off_per_share(inputs.get("one_offs"), inputs.get("shares"))
    adj_q = _EMPTY.copy()
    if not per_share.empty:
        adj_q = _quarters_zero_filled(per_share, factors)

    # fill_value covers quarters a frame does not list (no such item that
    # quarter); a NaN the frame carries stays NaN, since it marks an unknown.
    out = gaap.copy()
    empty = pd.Series(dtype=float)
    disc_by_end = disc_q.set_index("end")["eps"] if not disc_q.empty else empty
    adj_by_end = adj_q.set_index("end")["eps"] if not adj_q.empty else empty
    out["eps"] = (
        out["eps"]
        - disc_by_end.reindex(out.index, fill_value=0.0)
        + adj_by_end.reindex(out.index, fill_value=0.0)
    )
    return out.reset_index()[["end", "filed", "eps"]]
