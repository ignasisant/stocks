"""Spain — IRPF savings base (base del ahorro) on securities.

Scope: capital gains/losses on securities, plus the dividends that share the
base with them. NOT tax advice — a planning aid.
Key rules encoded:

* Progressive savings-base brackets (2023-2025 scale).
* FIFO matching lives in positions.py (art. 37 LIRPF).
* Art. 33.5.f "regla de los dos meses": a loss on listed securities is NOT
  deductible in the year if identical securities were (re)bought within the two
  months before or after the sale. The loss is deferred, not lost — it becomes
  computable as the replacement shares are later sold, which the shared
  `repurchases` machinery re-integrates. Only as many shares as were bought
  back are blocked: a partial buy-back defers that proportion of the loss.
* Losses offset gains within the savings base; any excess is set off against
  the next 4 years as far as each allows (art. 49), oldest first.
* Dividends (rendimientos del capital mobiliario) join the same base, gross.
  The two halves net separately: a net capital loss offsets at most 25% of
  the year's dividends (art. 49.1 LIRPF), and the rest of it carries forward.
  Custody charges come off the dividends (art. 26.1.a). Foreign withholding is
  a credit against the tax, not a lower base (art. 80).
* Modelo 720 / foreign-asset reporting flag (> 50.000 EUR held abroad).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

from stocks.portfolio.positions import RealizedSale
from stocks.portfolio.tax.base import (
    CENT,
    Acquisitions,
    Carried,
    Kpi,
    Note,
    Payment,
    ReportingFlag,
    TaxPeriod,
    TaxSettings,
    flag,
    months_window,
    open_period,
    progressive_tax,
    repurchases,
    sales_in,
    securities_only,
)

CODE = "ES"
CURRENCY = "EUR"
# The tax year is the calendar year here.
YEAR_START = (1, 1)

# Base del ahorro — marginal brackets (upper bound EUR, rate), by the first
# year each scale applied: 26% over 200k from 2021 (Ley 11/2020), 27/28% over
# 200k/300k from 2023 (Ley 31/2022), 30% over 300k from 2025 (Ley 7/2024).
SAVINGS_BRACKETS_BY_YEAR: dict[int, list[tuple[float, float]]] = {
    2016: [(6_000, 0.19), (50_000, 0.21), (float("inf"), 0.23)],
    2021: [(6_000, 0.19), (50_000, 0.21), (200_000, 0.23), (float("inf"), 0.26)],
    2023: [
        (6_000, 0.19),
        (50_000, 0.21),
        (200_000, 0.23),
        (300_000, 0.27),
        (float("inf"), 0.28),
    ],
    2025: [
        (6_000, 0.19),
        (50_000, 0.21),
        (200_000, 0.23),
        (300_000, 0.27),
        (float("inf"), 0.30),
    ],
}

MODELO_720_THRESHOLD_EUR = 50_000.0
CARRYFORWARD_YEARS = 4
# Share of the year's dividends a net capital loss may offset (art. 49.1 LIRPF).
CROSS_OFFSET = 0.25

# Two calendar months either side of the sale (art. 33.5.f).
WINDOW = months_window(2)
# Which assets it reaches: "valores o participaciones homogéneos", so not a
# crypto coin (DGT V0525-25: not a security).
REACHES = securities_only
# A coin likely falls under art. 33.5.e instead — any other asset bought back
# within the year *after* the sale — as DGT V1613-25 applies it to foreign
# currency. No ruling says so for crypto, so it is warned about and never
# applied in the replay.
CRYPTO_WINDOW = "1y"


def brackets_for(year: int) -> list[tuple[float, float]]:
    """The savings scale in force in `year`: the latest one at or before it."""
    earlier = [y for y in SAVINGS_BRACKETS_BY_YEAR if y <= year]
    return SAVINGS_BRACKETS_BY_YEAR[
        max(earlier) if earlier else min(SAVINGS_BRACKETS_BY_YEAR)
    ]


def tax_on_savings_base(base: float, year: int) -> float:
    """Progressive IRPF tax on a positive savings-base amount (EUR) in `year`."""
    return progressive_tax(base, brackets_for(year))


@dataclass(frozen=True)
class Settlement:
    """One ejercicio's savings base once every loss has been set off."""

    # What is left to tax of each half.
    gains_base: float
    income_base: float
    # Losses on sales, this year's and earlier ones, taken off the dividends.
    cross_offset: float
    # Earlier years' losses used this year, whichever half they came off.
    brought: float
    # Still open for the years ahead: losses on sales, and dividend shortfalls.
    gains_left: Carried
    income_left: Carried

    @property
    def base(self) -> float:
        return self.gains_base + self.income_base


def settle_year(
    year: int, gains: float, income: float, gains_in: Carried, income_in: Carried
) -> Settlement:
    """Set the year's losses off in the order art. 49 LIRPF gives.

    The two halves, sales and dividends, net apart. A negative one then takes
    at most `CROSS_OFFSET` of the other's positive balance. What earlier years
    left comes next in that same order: against its own half, then within
    whatever the one cap has left. Nothing may be saved for later: each step
    takes all it can. A loss is good for the `CARRYFORWARD_YEARS` after its own.
    """
    left = [max(gains, 0.0), max(income, 0.0)]
    # How much of each half the other's losses may still take.
    room = [CROSS_OFFSET * left[0], CROSS_OFFSET * left[1]]
    crossed = [0.0, 0.0]

    def across(loss: float, half: int) -> float:
        """Take `loss` off the other `half`, up to the cap; what remains."""
        used = min(loss, room[half], left[half])
        room[half] -= used
        left[half] -= used
        crossed[half] += used
        return loss - used

    fresh = [across(max(-gains, 0.0), 1), across(max(-income, 0.0), 0)]
    brought = 0.0
    kept: list[list[tuple[int, float]]] = [[], []]
    alive = [
        [(y, loss) for y, loss in carried if y < year <= y + CARRYFORWARD_YEARS]
        for carried in (gains_in, income_in)
    ]
    # Every balance meets its own half before any of them crosses over.
    for own, losses in enumerate(alive):
        for i, (y, loss) in enumerate(losses):
            used = min(loss, left[own])
            left[own] -= used
            brought += used
            losses[i] = (y, loss - used)
    for own, losses in enumerate(alive):
        for y, loss in losses:
            rest = across(loss, 1 - own)
            brought += loss - rest
            if rest > CENT and year < y + CARRYFORWARD_YEARS:
                kept[own].append((y, rest))
        if fresh[own] > CENT:
            kept[own].append((year, fresh[own]))
    return Settlement(
        gains_base=left[0],
        income_base=left[1],
        cross_offset=crossed[1],
        brought=brought,
        gains_left=tuple(kept[0]),
        income_left=tuple(kept[1]),
    )


@dataclass
class EsTaxPeriod(TaxPeriod):
    carries_balance: ClassVar[bool] = True

    # Custody and administration of the shares (art. 26.1.a LIRPF), which come
    # off the dividends before anything is set off.
    custody_costs: float = 0.0
    # Foreign tax the treaties let through, and the gross it was charged on.
    foreign_tax: float = 0.0
    foreign_income: float = 0.0
    # Open balances of earlier years, as they reach this one.
    gains_in: Carried = ()
    income_in: Carried = ()

    @property
    def gains_net(self) -> float:
        """The capital half of the base: gains less every deductible loss."""
        return self.realized_gain - self.deductible_loss - self.recovered_loss

    @property
    def income_net(self) -> float:
        """The dividend half: what was paid less what holding the shares cost."""
        return self.dividends - self.custody_costs

    @property
    def _full_year(self) -> bool:
        """A year only: a month is a breakdown of when the result was booked,
        not a base of its own, so no cap, balance or credit applies to it."""
        return len(self.period) == 4

    @property
    def settlement(self) -> Settlement:
        return settle_year(
            self.year, self.gains_net, self.income_net, self.gains_in, self.income_in
        )

    @property
    def cross_offset(self) -> float:
        """How much of its net capital losses the year's dividends absorb."""
        return self.settlement.cross_offset if self._full_year else 0.0

    @property
    def brought_forward(self) -> float:
        """Losses of earlier years set off in this one."""
        return self.settlement.brought if self._full_year else 0.0

    @property
    def net_taxable(self) -> float:
        """The savings base: capital result plus dividends, losses set off.

        A year with nothing positive in either half reads as the negative net
        it is; what is left of its losses is the carryforward.
        """
        plain = self.gains_net + self.income_net
        if not self._full_year:
            return plain
        if self.gains_net <= 0 and self.income_net <= 0:
            return plain
        return self.settlement.base

    @property
    def open_gains(self) -> float:
        """Without the dividends, which a loss only reaches in part."""
        if not self._full_year or self.gains_net <= 0:
            return self.gains_net
        return self.settlement.gains_base

    @property
    def carryforward_loss(self) -> float:
        """Losses still open at the year's end, earlier years' included."""
        if not self._full_year:
            return max(0.0, -self.net_taxable)
        settled = self.settlement
        return sum(left for _, left in (*settled.gains_left, *settled.income_left))

    @property
    def foreign_credit(self) -> float:
        """Double-taxation relief (art. 80 LIRPF): the foreign tax, or what
        that income is taxed at here if it is less.

        The Spanish side is the year's average savings rate on the part of the
        *base* that was taxed abroad, not on the gross: the foreign dividends'
        share of what costs and losses left of the dividends (TEAC 8643/2023).
        """
        base = self.net_taxable
        if not self._full_year or base <= 0 or self.foreign_tax <= 0:
            return 0.0
        rate = tax_on_savings_base(base, self.year) / base
        share = self.foreign_income / self.dividends
        return min(self.foreign_tax, rate * share * self.settlement.income_base)

    @property
    def estimated_tax(self) -> float:
        return tax_on_savings_base(self.net_taxable, self.year) - self.foreign_credit

    def kpis(self) -> list[Kpi]:
        out = super().kpis()
        if self.foreign_credit:
            out.insert(
                2, Kpi("foreign_credit", self.foreign_credit, "foreign_credit_help")
            )
        return out

    def notes(self) -> list[Note]:
        out: list[Note] = []
        if self.disallowed_loss:
            out.append(
                Note("deferred_note", {"deferred": round(self.disallowed_loss)})
            )
        if self.recovered_loss:
            out.append(
                Note("recovered_note", {"recovered": round(self.recovered_loss)})
            )
        if self.dividends:
            out.append(
                Note("dividends_note", {"dividends": round(self.dividends)})
            )
        if self.custody_costs:
            out.append(Note("custody_note", {"costs": round(self.custody_costs, 2)}))
        if self.brought_forward:
            out.append(
                Note("brought_note", {"brought": round(self.brought_forward)})
            )
        if self.cross_offset:
            out.append(
                Note("cross_offset_note", {"offset": round(self.cross_offset)})
            )
        return out


def settle(
    out: TaxPeriod,
    realized: list[RealizedSale],
    buy_dates: Acquisitions,
    payments: Sequence[Payment],
) -> None:
    """Give a period its custody costs, foreign tax and earlier years' losses.

    The balances are replayed from the first year the book knows, because each
    year decides what it leaves the next. Losses from before the book, or
    declared elsewhere, are not in it.
    """
    assert isinstance(out, EsTaxPeriod)
    own = [p for p in payments if p.date.startswith(out.period)]
    out.custody_costs = sum(p.cost for p in own)
    out.foreign_tax = sum(p.foreign_tax for p in own)
    out.foreign_income = sum(p.gross for p in own if p.foreign_tax > 0)
    if len(out.period) > 4:
        return
    days = [s.sell_date for s in realized] + [p.date for p in payments]
    earlier = sorted({int(d[:4]) for d in days if int(d[:4]) < out.year})
    if not earlier:
        return
    blocks = repurchases(realized, buy_dates, WINDOW, REACHES)
    gains = dict.fromkeys(earlier, 0.0)
    income = dict.fromkeys(earlier, 0.0)
    for s in realized:
        if (year := int(s.sell_date[:4])) in gains:
            gains[year] += s.gain + blocks.disallowed(s)
    for p in payments:
        if (year := int(p.date[:4])) in income:
            income[year] += p.gross - p.cost
    for year in earlier:
        settled = settle_year(
            year,
            gains[year] - blocks.recovered(str(year)),
            income[year],
            out.gains_in,
            out.income_in,
        )
        out.gains_in, out.income_in = settled.gains_left, settled.income_left


def fiscal_period(
    realized: list[RealizedSale],
    period: str,
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> EsTaxPeriod:
    """Summarize an ISO date prefix ("YYYY" or "YYYY-MM") for the savings base.

    `buy_dates` maps ticker -> every acquisition in the ledger (see
    `tax.buy_dates`), used to apply the 2-month rule against replacement
    purchases in any year. The monthly slice is a breakdown, not a taxable
    base — IRPF nets the savings base over the whole ejercicio.
    """
    out = open_period(EsTaxPeriod, CODE, CURRENCY, period)
    blocks = repurchases(realized, buy_dates, WINDOW, REACHES)
    for s in sales_in(period, realized, YEAR_START):
        out.sales.append(s)
        gain = s.gain
        if gain >= 0:
            out.realized_gain += gain
            continue
        loss = -gain
        out.realized_loss += loss
        out.disallowed_loss += blocks.disallowed(s)
    out.recovered_loss = blocks.recovered(period)
    return out


def reporting_flags(
    total_foreign_value: float, settings: TaxSettings | None = None
) -> list[ReportingFlag]:
    """Modelo 720: the >50.000 EUR foreign-asset informative declaration.

    Applies to assets *held abroad* (e.g. via a non-Spanish broker/custodian).
    If your broker is Spanish-domiciled, securities are reported by the broker
    and 720 generally does not apply — hence a flag, not a verdict.
    """
    msg = (
        f"foreign holdings ~{total_foreign_value:,.0f} EUR "
        + (
            "≥ 50.000 EUR: Modelo 720 may apply if held via a non-Spanish broker."
            if total_foreign_value >= MODELO_720_THRESHOLD_EUR
            else "< 50.000 EUR threshold."
        )
    )
    return [
        flag("modelo_720", total_foreign_value, MODELO_720_THRESHOLD_EUR, msg)
    ]
