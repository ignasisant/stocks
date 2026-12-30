"""Italy — imposta sostitutiva on plusvalenze from securities.

Scope: realized gains and losses on listed shares and funds held by an
Italian-resident individual outside a business. NOT tax advice — a planning
aid. Rules encoded:

* **Flat 26% substitute tax** on the net capital gain (art. 5 D.Lgs. 461/1997).
  Equities and funds alike; the 12.5% rate for white-list government bonds is
  out of scope here.
* **A fund's gain is not a capital gain.** Selling an ETF at a profit is
  *reddito di capitale* (art. 44 c. 1 g TUIR), which no loss may reduce, while
  selling it at a loss is a *reddito diverso* (art. 67 c. 1 c-ter) that offsets
  gains on shares. So ETF gains pay the 26% in full whatever else the year
  lost. Applied to the tickers the caller classified as funds
  (`TaxSettings.fund_tickers`); with none, the tab says so. An ETC or an ETN
  is not a fund, and its gain does take losses.
* **Crypto** (art. 67 c. 1 c-sexies) is a third pool: its losses only offset
  its own gains, four years. 26% up to 2025 and **33% from 2026** (L.
  207/2024); in 2023 and 2024 the first 2,000 € of net gain were free, and only
  the part of a loss above the same 2,000 € carried (circolare 30/E 2023). A
  euro stablecoin keeps the 26% in 2026, which is not modelled.
* **LIFO matching** (art. 67 c. 1-bis TUIR): the shares disposed of are the
  most recently acquired ones. That is `build(matching="lifo")`, and in a
  rising market it books a *smaller* gain than FIFO on identical trades — the
  reason this app cannot just reuse its default replay for an Italian filer.
* **Losses** (minusvalenze) offset gains of the same nature and carry forward
  **four years** (art. 68 c. 5 TUIR). They never touch other income, and an
  unused fourth-year loss simply expires.
* **No annual allowance**: the first euro of net gain is taxed.
* **Quadro RW** monitors assets held abroad and is where **IVAFE** — 0.2% a
  year of their value — is assessed. A duty at any amount for securities,
  hence a flag with no threshold to cross.

Not modelled: the difference between the three regimes (in *risparmio
amministrato* or *gestito* the broker withholds and nets your losses for you,
so nothing reaches quadro RT; only the *dichiarativo* regime makes you compute
this yourself), the imposta di bollo on Italian custody statements, and the
special rules for qualified holdings and non-white-list jurisdictions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from stocks.data.crypto import is_crypto
from stocks.portfolio.positions import RealizedSale
from stocks.portfolio.tax.base import (
    Acquisitions,
    Carried,
    Note,
    ReportingFlag,
    TaxPeriod,
    TaxSettings,
    carry_on,
    open_period,
    sales_in,
    set_off,
    total,
)

CODE = "IT"
CURRENCY = "EUR"
# The tax year is the calendar year here.
YEAR_START = (1, 1)

SUBSTITUTE_RATE = 0.26  # imposta sostitutiva
CARRYFORWARD_YEARS = 4

# On crypto, by the first year each rate applied to.
CRYPTO_RATES: dict[int, float] = {2023: 0.26, 2026: 0.33}
CRYPTO_REGIME = min(CRYPTO_RATES)  # its losses before this one do not cross
# Net crypto gain free of tax, in the years that had it.
CRYPTO_FREE: dict[int, float] = {2023: 2_000.0, 2024: 2_000.0}

# IVAFE on foreign financial assets, assessed through quadro RW.
IVAFE_RATE = 0.002
QUADRO_RW_THRESHOLD = 0.0  # securities abroad: declarable at any value


def substitute_tax(net_gain: float) -> float:
    """26% on a positive net gain. 0 on a net loss."""
    return max(0.0, net_gain) * SUBSTITUTE_RATE


def crypto_rate(year: int) -> float:
    earlier = [y for y in CRYPTO_RATES if y <= year]
    return CRYPTO_RATES[max(earlier) if earlier else min(CRYPTO_RATES)]


@dataclass
class ItTaxPeriod(TaxPeriod):
    """One calendar year of plusvalenze for quadro RT.

    The base fields carry the whole year so the shared chart and the summary
    line work unchanged; these are the parts the three pools need.
    """

    carries_balance: ClassVar[bool] = True

    fund_gain: float = 0.0  # reddito di capitale: no loss reduces it
    crypto_gain: float = 0.0
    crypto_loss: float = 0.0
    funds_classified: bool = True

    # ------------------------------------------------------------- netting
    @property
    def share_net(self) -> float:
        """Redditi diversi: gains on shares less every loss but crypto's."""
        gains = self.realized_gain - self.fund_gain - self.crypto_gain
        return gains - (self.realized_loss - self.crypto_loss)

    @property
    def crypto_net(self) -> float:
        return self.crypto_gain - self.crypto_loss

    @property
    def _crypto_free(self) -> float:
        return CRYPTO_FREE.get(self.year, 0.0)

    def _set_off(self, pool: str, room: float) -> tuple[float, Carried]:
        return set_off(
            self.brought.get(pool, ()), room, self.year, CARRYFORWARD_YEARS
        )

    @property
    def _share_off(self) -> tuple[float, Carried]:
        return self._set_off("shares", self.share_net)

    @property
    def _crypto_off(self) -> tuple[float, Carried]:
        return self._set_off("crypto", self.crypto_net - self._crypto_free)

    @property
    def brought_forward(self) -> float:
        return self._share_off[0] + self._crypto_off[0]

    @property
    def left_over(self) -> dict[str, Carried]:
        lost = -self.crypto_net - self._crypto_free
        if self.year < CRYPTO_REGIME:
            lost = 0.0
        return {
            "shares": carry_on(
                self._share_off[1], self.year, -self.share_net, CARRYFORWARD_YEARS
            ),
            "crypto": carry_on(
                self._crypto_off[1], self.year, lost, CARRYFORWARD_YEARS
            ),
        }

    @property
    def share_taxable(self) -> float:
        return max(0.0, self.share_net - self._share_off[0])

    @property
    def crypto_taxable(self) -> float:
        net = self.crypto_net - self._crypto_free
        return max(0.0, net - self._crypto_off[0])

    @property
    def net_taxable(self) -> float:
        """What is taxed, or the net loss of a year with no gain in it."""
        if self.is_month:
            return self.result
        if self.share_net <= 0 and self.crypto_net <= 0 and not self.fund_gain:
            return self.share_net + self.crypto_net
        return self.share_taxable + self.fund_gain + self.crypto_taxable

    @property
    def open_gains(self) -> float:
        """Only the gains on shares: no loss reaches the other two pools."""
        return self.share_taxable if self.share_net > 0 else self.share_net

    @property
    def estimated_tax(self) -> float:
        return substitute_tax(
            self.share_taxable + self.fund_gain
        ) + self.crypto_taxable * crypto_rate(self.year)

    @property
    def carryforward_loss(self) -> float:
        """Losses still open at the year's end; the two pools stay apart."""
        return sum(total(left) for left in self.left_over.values())

    def notes(self) -> list[Note]:
        out: list[Note] = [Note("lifo_note"), *self.brought_notes()]
        if self.fund_gain:
            out.append(Note("fund_note", {"gain": round(self.fund_gain)}))
        elif (
            not self.funds_classified
            and self.share_net + self.realized_loss > 0
            and (self.realized_loss or self.brought_forward)
        ):
            # Only where it could move the bill: a gain that took a loss.
            out.append(Note("funds_unclassified_note"))
        if self.crypto_gain or self.crypto_loss:
            out.append(
                Note(
                    "crypto_note",
                    {
                        "net": round(self.crypto_net),
                        "rate": f"{crypto_rate(self.year) * 100:.0f}",
                    },
                )
            )
        if self.carryforward_loss:
            out.append(
                Note("carryforward_note",
                     {"carry": round(self.carryforward_loss)})
            )
        out.append(Note("regime_note"))
        return out


def fiscal_period(
    realized: list[RealizedSale],
    period: str,
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> ItTaxPeriod:
    """Summarize an ISO date prefix ("YYYY" or "YYYY-MM") for quadro RT.

    `buy_dates` is unused: Italy has no repurchase rule, so buying back after
    a loss changes nothing about that loss (only which lot a later sale takes,
    which the LIFO replay already settled).
    """
    cfg = settings or TaxSettings()
    funds = cfg.fund_tickers or frozenset()
    out = open_period(
        ItTaxPeriod, CODE, CURRENCY, period, funds_classified=bool(funds)
    )
    for s in sales_in(period, realized, YEAR_START):
        out.sales.append(s)
        if is_crypto(s.ticker):
            out.crypto_gain += max(0.0, s.gain)
            out.crypto_loss += max(0.0, -s.gain)
        elif s.ticker.upper() in funds:
            out.fund_gain += max(0.0, s.gain)
        if s.gain >= 0:
            out.realized_gain += s.gain
        else:
            out.realized_loss += -s.gain
    return out


def reporting_flags(
    total_foreign_value: float, settings: TaxSettings | None = None
) -> list[ReportingFlag]:
    """Quadro RW: monitoring of assets abroad, and the IVAFE assessed on them.

    The €15,000 exemption people remember covers bank accounts, not securities:
    shares and funds held abroad go in RW at any value. IVAFE then takes 0.2%
    of that value — a wealth tax, not part of the gains estimate above.
    """
    ivafe = total_foreign_value * IVAFE_RATE
    msg = (
        f"securities held abroad ~{total_foreign_value:,.0f} EUR: quadro RW "
        f"applies at any value, and IVAFE at 0.2% is about {ivafe:,.0f} EUR "
        "a year on top of the tax on gains."
        if total_foreign_value > 0
        else "nothing held abroad: no quadro RW, no IVAFE."
    )
    return [
        # Built directly: `flag` reads a threshold as ">=", which at zero would
        # report a duty for a book with nothing abroad.
        ReportingFlag(
            "quadro_rw",
            total_foreign_value,
            QUADRO_RW_THRESHOLD,
            total_foreign_value > 0,
            msg,
        )
    ]
