"""Ireland — CGT on shares, and the exit tax on funds.

Scope: disposals by an Irish-resident, ordinarily resident and domiciled
individual. NOT tax advice — a planning aid. Rules encoded:

* **CGT** at 33% on the net chargeable gain, **31% on disposals from 7 October
  2026**, after the **personal exemption of €1,270** (s.601 TCA 1997). In a
  year with both rates, losses and the exemption come off the gains at the
  higher one first (s.546(6), s.601(3)). The exemption is per person, cannot be
  transferred to a spouse and cannot be carried forward — an unused one is
  simply gone.
* **FIFO matching** (s.580 TCA 1997), which is what positions.py does by
  default.
* **The four-week rule** (s.581): a loss on shares reacquired within four
  weeks *after* the disposal is not available generally — only against a gain
  on the disposal of those reacquired shares. The window is forward-only,
  unlike Spain's two months or the US 30 days either side, so this module
  uses `days_after_window`. The loss is deferred, not lost, and comes back as
  the replacement shares are themselves sold.
* **Funds are a different regime.** Irish and EU-domiciled UCITS (ETFs
  included) sit in gross roll-up: gains are charged at **exit tax, 41% up to
  2025 and 38% from 2026**, with no annual exemption, and a loss on them is
  **not allowable against anything** — plus a deemed disposal every eight
  years. Applied to the tickers the
  caller classified as funds (`TaxSettings.fund_tickers`); with no
  classification everything is treated as shares and the tab says so.
* **Losses** carry forward indefinitely, against chargeable gains only. They
  must be used before the exemption, earlier years' included, even where that
  wastes it.

Not modelled: the deemed disposal itself (it needs each fund's NAV on the
eighth anniversary), the four-week rule's *matching* leg (shares bought and
sold inside four weeks are matched against each other before FIFO), whether a
particular ETF is EU/Irish-domiciled — a US-domiciled one is CGT, not exit tax
— development-land rules, and PRSA/PRSI interactions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from stocks.portfolio.positions import RealizedSale
from stocks.portfolio.tax.base import (
    Acquisitions,
    Carried,
    Kpi,
    Note,
    ReportingFlag,
    TaxPeriod,
    TaxSettings,
    carry_on,
    days_after_window,
    open_period,
    repurchases,
    sales_in,
    set_off,
    total,
)

CODE = "IE"
CURRENCY = "EUR"
# The tax year is the calendar year here.
YEAR_START = (1, 1)

CGT_RATE = 0.33
# The standard rate on disposals from this day on (Revenue, October 2026).
REDUCED_CGT_FROM = "2026-10-07"
REDUCED_CGT_RATE = 0.31
# Irish/EU funds in gross roll-up (s.739 / s.747), by first year of each rate.
EXIT_TAX_RATES: dict[int, float] = {2014: 0.41, 2026: 0.38}
PERSONAL_EXEMPTION = 1_270.0
DEEMED_DISPOSAL_YEARS = 8

# Four weeks *after* the disposal (s.581). Forward-only, and 28 days exactly.
WINDOW = days_after_window(28)


def cgt(net_gain: float, reduced_gain: float = 0.0) -> float:
    """CGT on a positive net chargeable gain (after losses and exemption).

    `reduced_gain` is the gross gain the lower rate reaches. What came off the
    year came off the higher-rate gains first, so as much of the net as there
    is of it is still taxed at the lower rate.
    """
    net = max(0.0, net_gain)
    reduced = min(net, reduced_gain)
    return (net - reduced) * CGT_RATE + reduced * REDUCED_CGT_RATE


def exit_tax_rate(year: int) -> float:
    earlier = [y for y in EXIT_TAX_RATES if y <= year]
    return EXIT_TAX_RATES[max(earlier) if earlier else min(EXIT_TAX_RATES)]


def exit_tax(fund_gain: float, year: int) -> float:
    """Exit tax on a positive fund gain. Fund losses relieve nothing."""
    return max(0.0, fund_gain) * exit_tax_rate(year)


@dataclass
class IeTaxPeriod(TaxPeriod):
    """One calendar year, split across the two regimes.

    The base fields carry the whole book so the shared period chart still
    shows it, with one wrinkle: `disallowed_loss` holds both the four-week
    restrictions *and* every fund loss, because a fund loss is not allowable
    against anything either. The notes say which is which.
    """

    carries_balance: ClassVar[bool] = True

    share_gain: float = 0.0
    reduced_gain: float = 0.0  # of `share_gain`, taxed at the lower rate
    share_loss: float = 0.0
    share_disallowed: float = 0.0  # blocked by the four-week rule
    fund_gain: float = 0.0
    fund_loss: float = 0.0
    funds_classified: bool = True
    settings: TaxSettings = field(default_factory=TaxSettings)

    # ------------------------------------------------------------- netting
    @property
    def share_net(self) -> float:
        """Chargeable gains less allowable losses, before the exemption."""
        return self.share_gain - (
            self.share_loss - self.share_disallowed
        ) - self.recovered_loss

    @property
    def _set_off(self) -> tuple[float, Carried]:
        """Earlier losses, taken before the exemption as Form CG1 has it."""
        return set_off(self.brought.get("losses", ()), self.share_net, self.year)

    @property
    def brought_forward(self) -> float:
        return self._set_off[0]

    @property
    def left_over(self) -> dict[str, Carried]:
        return {"losses": carry_on(self._set_off[1], self.year, -self.share_net)}

    @property
    def _chargeable(self) -> float:
        return max(0.0, self.share_net - self.brought_forward)

    @property
    def exemption(self) -> float:
        """Personal exemption actually used — capped by the net gain."""
        if self.is_month:
            return 0.0
        return min(PERSONAL_EXEMPTION, self._chargeable)

    @property
    def wasted_exemption(self) -> float:
        """Exemption left unused. It cannot be carried or transferred."""
        return max(0.0, PERSONAL_EXEMPTION - self.exemption)

    @property
    def share_taxable(self) -> float:
        return self._chargeable - self.exemption

    @property
    def fund_net(self) -> float:
        """Fund result. Only the positive half is ever taxed."""
        return self.fund_gain - self.fund_loss

    @property
    def net_taxable(self) -> float:
        """Everything the two rates are applied to this year."""
        if self.is_month:
            return self.result
        return self.share_taxable + max(0.0, self.fund_gain)

    @property
    def estimated_tax(self) -> float:
        return cgt(self.share_taxable, self.reduced_gain) + exit_tax(
            self.fund_gain, self.year
        )

    @property
    def open_gains(self) -> float:
        """Only the gains on shares: no loss reaches a fund's."""
        return self.share_taxable if self.share_net > 0 else self.share_net

    @property
    def carryforward_loss(self) -> float:
        """Unused share losses. Fund losses are not allowable at all."""
        return total(self.left_over["losses"])

    # ---------------------------------------------------------- UI surface
    def kpis(self) -> list[Kpi]:
        return [
            Kpi("net_taxable", self.net_taxable, "net_taxable_help"),
            Kpi("estimated_tax", self.estimated_tax, "estimated_tax_help"),
            Kpi("exemption", self.exemption, "exemption_help"),
            Kpi("fund_net", self.fund_net, "fund_net_help"),
            Kpi("carryforward_loss", self.carryforward_loss,
                "carryforward_loss_help"),
        ]

    def notes(self) -> list[Note]:
        out: list[Note] = []
        if self.exemption:
            out.append(Note("exemption_note", {"used": round(self.exemption)}))
        out += self.brought_notes()
        if self.wasted_exemption and self.share_gain:
            out.append(
                Note("wasted_exemption_note",
                     {"wasted": round(self.wasted_exemption)})
            )
        if self.share_disallowed:
            out.append(
                Note("four_week_note",
                     {"deferred": round(self.share_disallowed)})
            )
        if self.recovered_loss:
            out.append(
                Note("recovered_note", {"recovered": round(self.recovered_loss)})
            )
        if self.fund_gain:
            out.append(Note(
                "fund_note",
                {
                    "gain": round(self.fund_gain),
                    "rate": f"{exit_tax_rate(self.year) * 100:.0f}",
                },
            ))
        if self.fund_loss:
            out.append(Note("fund_loss_note", {"loss": round(self.fund_loss)}))
        elif not self.funds_classified:
            out.append(Note("funds_unclassified_note"))
        if self.carryforward_loss:
            out.append(Note("carryforward_note"))
        out.append(Note("payment_note"))
        return out


def _is_fund(ticker: str, settings: TaxSettings) -> bool:
    return bool(settings.fund_tickers and ticker.upper() in settings.fund_tickers)


def fiscal_period(
    realized: list[RealizedSale],
    period: str,
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> IeTaxPeriod:
    """Summarize an ISO date prefix ("YYYY" or "YYYY-MM") for the CG1/Form 11.

    `buy_dates` drives the four-week rule against reacquisitions in any year.
    The monthly slice is a breakdown of when a result was booked; the exemption
    and the losses settle over the whole year.
    """
    cfg = settings or TaxSettings()
    out = open_period(
        IeTaxPeriod, CODE, CURRENCY, period,
        settings=cfg, funds_classified=cfg.fund_tickers is not None,
    )
    blocks = repurchases(realized, buy_dates, WINDOW)
    for s in sales_in(period, realized, YEAR_START):
        out.sales.append(s)
        fund = _is_fund(s.ticker, cfg)
        gain = s.gain
        if gain >= 0:
            out.realized_gain += gain
            if fund:
                out.fund_gain += gain
            else:
                out.share_gain += gain
                if s.sell_date >= REDUCED_CGT_FROM:
                    out.reduced_gain += gain
            continue
        loss = -gain
        out.realized_loss += loss
        if fund:
            # No relief whatever: it never offsets a gain, here or later.
            out.fund_loss += loss
            out.disallowed_loss += loss
            continue
        out.share_loss += loss
        restricted = blocks.disallowed(s)
        out.share_disallowed += restricted
        out.disallowed_loss += restricted
    out.recovered_loss = blocks.recovered(
        period, blocked_filter=lambda s: not _is_fund(s.ticker, cfg)
    )
    return out


def deferrals(
    realized: list[RealizedSale],
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> dict[int, tuple[float, float]]:
    """id(sale) -> (loss restricted, earlier restricted loss it unlocks).

    Shares only. A fund's loss is no deferral: it is never allowed at all.
    """
    cfg = settings or TaxSettings()
    blocks = repurchases(realized, buy_dates, WINDOW)
    return {
        id(s): (blocks.disallowed(s), blocks.unlocked.get(id(s), 0.0))
        for s in realized
        if not _is_fund(s.ticker, cfg)
    }


def reporting_flags(
    total_foreign_value: float, settings: TaxSettings | None = None
) -> list[ReportingFlag]:
    """None: Ireland has no foreign-asset value threshold to cross.

    Foreign shares are chargeable assets like any other and go on the same
    return; there is no FBAR or Modelo 720 analogue. What does bite is the
    calendar — CGT on disposals from 1 January to 30 November is payable by 15
    December of the *same* year — and that is a period note, not a property of
    what is held.
    """
    return []
