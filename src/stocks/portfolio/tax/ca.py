"""Canada — taxable capital gains on securities.

Scope: dispositions of listed securities in a non-registered account by a
Canadian-resident individual. NOT tax advice — a planning aid. Rules encoded:

* **Adjusted cost base.** Identical properties are one holding at one average
  cost (ITA s.47), recomputed on every purchase — `build(matching="average")`.
  A Canadian basis is therefore never a specific lot's price, which is exactly
  what people get wrong when they reuse a FIFO report.
* **50% inclusion rate.** Half the net capital gain is taxable income (ITA
  s.38); the other half is never taxed. The 2024 proposal to raise the rate to
  two thirds above $250,000 was cancelled in March 2025, so one rate applies.
* **Marginal rates.** The taxable half stacks on the other income you set in
  Profile, at the federal brackets below, plus a flat provincial rate you give
  (`TaxSettings.subnational_rate`) — provincial tax is roughly half the bill
  and no federal-only estimate is worth reading without it.
* **Superficial loss** (s.40(2)(g)(i)): a loss is denied when identical
  property is bought within 30 days before or after the disposition and still
  held at the end of that window. The part denied is the CRA's `min(S, P, B) /
  S`: shares sold, bought in the window, and left when it closes. It is not
  lost — it is added to the ACB (s.53(1)(f)), and since the ACB is one average
  it comes back with every later sale, in proportion to the shares sold. See
  `superficial_losses`.
* **Losses** offset capital gains only — never ordinary income — and carry
  forward indefinitely (a three-year carryback exists; it is a note here).

Not modelled: purchases by a spouse or in a registered account, which deny a
loss too, provincial surtaxes and progressivity behind the single rate you
supply, the alternative minimum tax, RRSP/TFSA/FHSA accounts (nothing in them
is taxable), and foreign-exchange gains on the cash itself. Federal rates are
the 2025 tables.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from math import inf
from typing import ClassVar

from stocks.portfolio.positions import RealizedSale
from stocks.portfolio.tax.base import (
    Acquisitions,
    Carried,
    Kpi,
    Note,
    ReportingFlag,
    Split,
    TaxPeriod,
    TaxSettings,
    carry_on,
    days_window,
    flag,
    open_period,
    progressive_tax,
    sales_in,
    set_off,
    total,
)

CODE = "CA"
CURRENCY = "CAD"
# The tax year is the calendar year here.
YEAR_START = (1, 1)

INCLUSION_RATE = 0.50  # ITA s.38(a)

# Federal brackets (upper bound CAD, marginal rate). 2025's lowest rate is the
# 14.5% blend the CRA publishes for the mid-year cut from 15% to 14%.
FEDERAL_BRACKETS: dict[int, list[tuple[float, float]]] = {
    2025: [
        (57_375.0, 0.145),
        (114_750.0, 0.205),
        (177_882.0, 0.26),
        (253_414.0, 0.29),
        (float("inf"), 0.33),
    ],
}
BRACKET_YEARS = sorted(FEDERAL_BRACKETS)

# Superficial loss: 30 days either side of the disposition.
WINDOW_DAYS = 30
WINDOW = days_window(WINDOW_DAYS)

# T1135: total *cost* of specified foreign property above this needs the form.
T1135_THRESHOLD = 100_000.0


def brackets_for(year: int) -> list[tuple[float, float]]:
    """`year`'s federal brackets, falling back to the closest year on file."""
    if year in FEDERAL_BRACKETS:
        return FEDERAL_BRACKETS[year]
    earlier = [y for y in FEDERAL_BRACKETS if y <= year]
    return FEDERAL_BRACKETS[max(earlier) if earlier else min(FEDERAL_BRACKETS)]


def federal_tax(taxable_income: float, year: int) -> float:
    return progressive_tax(taxable_income, brackets_for(year))


@dataclass(frozen=True)
class Superficial:
    """What the superficial-loss rule does to one sale."""

    denied: float = 0.0  # of its own loss, moved into the ACB
    restored: float = 0.0  # earlier denied losses its cost already carried


def superficial_losses(
    realized: list[RealizedSale], buy_dates: Acquisitions
) -> dict[int, Superficial]:
    """The rule applied over the whole book, by `id(sale)`.

    Not `base.repurchases`: that one waits for the replacement *lot* to be
    sold, and an averaged holding has no lots, so nothing ever came back.
    Here the denied loss joins the holding's cost, and each later sale carries
    away its share of it. A sale that ends in a loss because of that cost can
    be superficial in turn, and passes on what it could not deduct.
    """
    by_ticker: dict[str, list[RealizedSale]] = defaultdict(list)
    for s in realized:
        by_ticker[s.ticker].append(s)
    out: dict[int, Superficial] = {}
    for ticker, sales in by_ticker.items():
        if any(s.gain < 0 for s in sales):
            _superficial(sales, buy_dates.get(ticker, ()), out)
    return out


def deferrals(
    realized: list[RealizedSale],
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> dict[int, tuple[float, float]]:
    """id(sale) -> (loss denied, earlier denied loss its cost carried)."""
    return {
        key: (effect.denied, effect.restored)
        for key, effect in superficial_losses(realized, buy_dates).items()
    }


def _superficial(sales: list[RealizedSale], entries, out: dict) -> None:
    """`superficial_losses` for one security."""
    splits = [e for e in entries if isinstance(e, Split) and e.ratio > 0]

    def units(quantity: float, on: str) -> float:
        """Shares held on `on`, in the book's current units."""
        for sp in splits:
            if sp.date > on:
                quantity *= sp.ratio
        return quantity

    # A bare date is a purchase of unknown size: it covers any sale.
    bought = sorted(
        (e, inf) if isinstance(e, str) else (e.date, units(e.quantity, e.date))
        for e in entries
        if not isinstance(e, Split)
    )
    free = [size for _, size in bought]  # not yet matched to an earlier loss
    sales = sorted(sales, key=lambda s: s.sell_date)
    sold = [units(s.quantity, s.sell_date) for s in sales]

    def held(on: str, before: int | None = None) -> float:
        """Shares left at the close of `on`, or going into sale `before`."""
        gone = sum(
            q for i, q in enumerate(sold)
            if (sales[i].sell_date <= on if before is None else i < before)
        )
        return max(0.0, sum(q for d, q in bought if d <= on) - gone)

    # (day it joined the holding's cost, denied loss), and what is in it now.
    waiting: list[tuple[str, float]] = []
    in_cost = 0.0
    for i, s in enumerate(sales):
        in_cost += sum(x for d, x in waiting if d <= s.sell_date)
        waiting = [(d, x) for d, x in waiting if d > s.sell_date]
        holding = held(s.sell_date, i)
        whole = holding == inf or sold[i] >= holding - 1e-9
        freed = in_cost if whole else in_cost * sold[i] / holding
        in_cost -= freed
        loss = freed - s.gain
        if loss <= 0 or sold[i] <= 0:
            out[id(s)] = Superficial(restored=freed)
            continue
        day = date.fromisoformat(s.sell_date)
        opens = (day - timedelta(days=WINDOW_DAYS)).isoformat()
        closes = (day + timedelta(days=WINDOW_DAYS)).isoformat()
        want = min(sold[i], held(closes))
        denied = 0.0
        for n, (d, _) in enumerate(bought):
            take = min(want - denied, free[n]) if opens <= d <= closes else 0.0
            if take > 1e-9:
                free[n] -= take
                denied += take
                waiting.append((max(d, s.sell_date), loss * take / sold[i]))
        share = denied / sold[i]
        own = max(0.0, -s.gain) * share
        # What it could not deduct of an older denied loss stays denied: it
        # was not restored here, only handed on.
        out[id(s)] = Superficial(own, freed - (loss * share - own))


@dataclass
class CaTaxPeriod(TaxPeriod):
    """One calendar year of dispositions, for Schedule 3."""

    carries_balance: ClassVar[bool] = True

    settings: TaxSettings = field(default_factory=TaxSettings)

    @property
    def _net(self) -> float:
        """The year's own result, before earlier years' losses."""
        return self.realized_gain - self.deductible_loss - self.recovered_loss

    @property
    def _set_off(self) -> tuple[float, Carried]:
        return set_off(self.brought.get("losses", ()), self._net, self.year)

    @property
    def brought_forward(self) -> float:
        return self._set_off[0]

    @property
    def left_over(self) -> dict[str, Carried]:
        return {"losses": carry_on(self._set_off[1], self.year, -self._net)}

    @property
    def net_taxable(self) -> float:
        """Net capital gain after earlier years' losses, or the net loss."""
        return self._net - self.brought_forward

    @property
    def carryforward_loss(self) -> float:
        """Net capital losses still open at the year's end."""
        return total(self.left_over["losses"])

    @property
    def net_gain(self) -> float:
        """Net capital gain after allowable losses. Negative = net loss."""
        return self.net_taxable

    @property
    def taxable_gain(self) -> float:
        """The half that reaches taxable income (line 12700)."""
        return max(0.0, self.net_taxable) * INCLUSION_RATE

    @property
    def federal_tax(self) -> float:
        """Marginal federal tax on the taxable half, stacked on other income."""
        base = max(0.0, self.settings.other_income)
        return federal_tax(base + self.taxable_gain, self.year) - federal_tax(
            base, self.year
        )

    @property
    def provincial_tax(self) -> float:
        """The flat provincial rate you supplied, on the taxable half."""
        return self.taxable_gain * max(0.0, self.settings.subnational_rate)

    @property
    def estimated_tax(self) -> float:
        return self.federal_tax + self.provincial_tax

    def kpis(self) -> list[Kpi]:
        return [
            Kpi("net_taxable", self.net_taxable, "net_taxable_help"),
            Kpi("estimated_tax", self.estimated_tax, "estimated_tax_help"),
            Kpi("taxable_gain", self.taxable_gain, "taxable_gain_help"),
            Kpi("carryforward_loss", self.carryforward_loss,
                "carryforward_loss_help"),
        ]

    def notes(self) -> list[Note]:
        out: list[Note] = [Note("inclusion_note")]
        if self.disallowed_loss:
            out.append(
                Note("superficial_loss_note",
                     {"denied": round(self.disallowed_loss)})
            )
        if self.recovered_loss:
            out.append(
                Note("recovered_note", {"recovered": round(self.recovered_loss)})
            )
        out += self.brought_notes()
        rate = max(0.0, self.settings.subnational_rate)
        out.append(
            Note("provincial_note", {"rate": f"{rate * 100:.1f}"})
            if rate
            else Note("no_provincial_note")
        )
        if self.carryforward_loss:
            out.append(Note("carryback_note"))
        if self.year not in FEDERAL_BRACKETS:
            out.append(Note("bracket_year_note", {"year": f"{max(BRACKET_YEARS)}"}))
        return out


def fiscal_period(
    realized: list[RealizedSale],
    period: str,
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> CaTaxPeriod:
    """Summarize an ISO date prefix ("YYYY" or "YYYY-MM") for Schedule 3.

    `buy_dates` drives the superficial-loss test against repurchases in any
    year. The monthly slice is a breakdown of when a result was booked, not a
    taxable base — the losses net over the whole year.
    """
    cfg = settings or TaxSettings()
    out = open_period(CaTaxPeriod, CODE, CURRENCY, period, settings=cfg)
    rule = superficial_losses(realized, buy_dates)
    for s in sales_in(period, realized, YEAR_START):
        out.sales.append(s)
        effect = rule.get(id(s), Superficial())
        out.disallowed_loss += effect.denied
        out.recovered_loss += effect.restored
        if s.gain >= 0:
            out.realized_gain += s.gain
            continue
        out.realized_loss += -s.gain
    return out


def reporting_flags(
    total_foreign_value: float, settings: TaxSettings | None = None
) -> list[ReportingFlag]:
    """T1135, the foreign income verification statement.

    The test is the total **cost** of specified foreign property, above
    CAD 100,000 at any point in the year; the figure here is market value, so
    it can flag a book whose cost is below the line (and, after a bad year,
    miss one whose cost is above it). Shares of a foreign company held in a
    Canadian brokerage account still count — the account's location does not
    save you — which is the opposite of the US rules.
    """
    held = f"foreign property ~CA${total_foreign_value:,.0f} (market value)"
    msg = (
        f"{held} ≥ CA$100,000: T1135 may apply — the real test is total cost, "
        "and the $2,500 late-filing penalty makes it worth checking."
        if total_foreign_value >= T1135_THRESHOLD
        else f"{held} < CA$100,000 T1135 threshold (measured on cost)."
    )
    return [flag("t1135", total_foreign_value, T1135_THRESHOLD, msg)]
