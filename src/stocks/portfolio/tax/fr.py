"""France — plus-values de cession de valeurs mobilières under the PFU.

Scope: realized gains and losses on securities held directly (compte-titres
ordinaire) by a French-resident individual. NOT tax advice — a planning aid.
Rules encoded:

* **Prélèvement forfaitaire unique**, 31.4% all in: 12.8% income tax plus
  18.6% prélèvements sociaux (CSG 10.6, CRDS 0.5, prélèvement de solidarité
  7.5). The CSG was 9.2% and the whole 30% up to the income of 2024: the LFSS
  2026 (loi 2025-1403, art. 12) raised it for gains on securities from the
  income of 2025, a year before it reached dividends. The split matters — the
  two halves are assessed and paid differently — so both are shown rather than
  one blended rate.
* **Prix moyen pondéré d'acquisition** (CGI art. 150-0 D, 3): identical
  securities are one holding at one weighted-average cost, recomputed on every
  purchase. That is `build(matching="average")`, and it is why a French cost
  basis is nobody's individual purchase price.
* **Losses** offset gains of the same nature in the year and carry forward
  **10 years** (art. 150-0 D, 11). They can never touch other income.
* **Crypto is a category of its own** (art. 150 VH bis): same rate, but a loss
  only offsets crypto gains of the same year and never carries, and a year
  whose disposals total 305 € or less is exempt. The statutory gain is worked
  out over the whole crypto wallet; the one here is the coin's average cost.
* **No annual allowance**: the first euro of net gain is taxed.
* Foreign accounts must be declared (formulaire 3916/3916-bis) whatever they
  hold — a duty at any amount, hence a flag with no threshold to cross.

Not modelled: the option for the barème progressif (art. 200 A, 2 — it is a
whole-return, irrevocable choice covering every investment income of the year,
which this app cannot see), the abattement for securities acquired before 2018
that goes with it, the CEHR on high incomes (3%/4%, surfaced as a note), the
PEA and assurance-vie wrappers, and the 500,000 € apport-cession regimes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from stocks.data.crypto import is_crypto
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
    open_period,
    sales_in,
    set_off,
    total,
)

CODE = "FR"
CURRENCY = "EUR"
# The tax year is the calendar year here.
YEAR_START = (1, 1)

INCOME_TAX_RATE = 0.128  # impôt sur le revenu, taux forfaitaire
# Prélèvements sociaux, by the first year of income each rate applied to.
SOCIAL_RATES: dict[int, float] = {2018: 0.172, 2025: 0.186}
# Crypto disposals of a year up to this total are exempt (art. 150 VH bis).
CRYPTO_EXEMPT_PROCEEDS = 305.0

CARRYFORWARD_YEARS = 10

# Contribution exceptionnelle sur les hauts revenus: 3% above this revenu
# fiscal de référence, 4% above 500.000 €. Not computed — the RFR is a
# whole-household figure — but worth saying when the result is this big.
CEHR_THRESHOLD = 250_000.0

# Déclaration 3916: any account opened, held or closed abroad, at any value.
FORM_3916_THRESHOLD = 0.0


def social_rate(year: int) -> float:
    """The prélèvements sociaux on a gain realized in `year`."""
    earlier = [y for y in SOCIAL_RATES if y <= year]
    return SOCIAL_RATES[max(earlier) if earlier else min(SOCIAL_RATES)]


def pfu_rate(year: int) -> float:
    """Both halves of the flat tax: 30%, 31.4% since the income of 2025."""
    return INCOME_TAX_RATE + social_rate(year)


def pfu(net_gain: float, year: int) -> float:
    """The flat tax on a positive net gain. 0 on a net loss."""
    return max(0.0, net_gain) * pfu_rate(year)


@dataclass
class FrTaxPeriod(TaxPeriod):
    """One calendar year of plus-values, taxed at the PFU."""

    carries_balance: ClassVar[bool] = True

    # Of the totals above, what came from crypto.
    crypto_gain: float = 0.0
    crypto_loss: float = 0.0
    crypto_proceeds: float = 0.0

    @property
    def crypto_net(self) -> float:
        return self.crypto_gain - self.crypto_loss

    @property
    def share_net(self) -> float:
        """The year's result on securities, crypto apart."""
        return self.realized_gain - self.realized_loss - self.crypto_net

    @property
    def crypto_taxable(self) -> float:
        if self.crypto_proceeds <= CRYPTO_EXEMPT_PROCEEDS:
            return 0.0
        return max(0.0, self.crypto_net)

    @property
    def _set_off(self) -> tuple[float, Carried]:
        return set_off(
            self.brought.get("losses", ()), self.share_net, self.year,
            CARRYFORWARD_YEARS,
        )

    @property
    def brought_forward(self) -> float:
        return self._set_off[0]

    @property
    def left_over(self) -> dict[str, Carried]:
        return {
            "losses": carry_on(
                self._set_off[1], self.year, -self.share_net, CARRYFORWARD_YEARS
            )
        }

    @property
    def share_taxable(self) -> float:
        return max(0.0, self.share_net - self.brought_forward)

    @property
    def taxable(self) -> float:
        """Net gain actually taxed — a net loss taxes nothing and carries on."""
        return self.share_taxable + self.crypto_taxable

    @property
    def net_taxable(self) -> float:
        """What is taxed, or the net loss of a year with no gain in it."""
        if self.is_month:
            return self.result
        if self.share_net <= 0 and self.crypto_net <= 0:
            return self.share_net + self.crypto_net
        return self.taxable

    @property
    def open_gains(self) -> float:
        """A further loss on shares cancels gains on shares, not crypto's."""
        return self.share_taxable if self.share_net > 0 else self.share_net

    @property
    def carryforward_loss(self) -> float:
        """Losses on securities still open at the year's end."""
        return total(self.left_over["losses"])

    @property
    def income_tax(self) -> float:
        return self.taxable * INCOME_TAX_RATE

    @property
    def social_charges(self) -> float:
        return self.taxable * social_rate(self.year)

    @property
    def estimated_tax(self) -> float:
        return self.income_tax + self.social_charges

    def kpis(self) -> list[Kpi]:
        return [
            Kpi("net_taxable", self.net_taxable, "net_taxable_help"),
            Kpi("estimated_tax", self.estimated_tax, "estimated_tax_help"),
            Kpi("income_tax", self.income_tax, "income_tax_help"),
            Kpi("social_charges", self.social_charges, "social_charges_help"),
            Kpi("carryforward_loss", self.carryforward_loss,
                "carryforward_loss_help"),
        ]

    def notes(self) -> list[Note]:
        out: list[Note] = [
            # Two texts, not a rate in a slot: the decimal mark is the reader's.
            Note("pfu_note" if self.year >= max(SOCIAL_RATES) else "pfu_2024_note")
        ]
        out += self.brought_notes()
        if self.crypto_gain or self.crypto_loss:
            out.append(Note("crypto_note", {"net": round(self.crypto_net)}))
        if self.carryforward_loss:
            out.append(
                Note("carryforward_note",
                     {"carry": round(self.carryforward_loss)})
            )
        if self.taxable >= CEHR_THRESHOLD:
            out.append(Note("cehr_note"))
        out.append(Note("pea_note"))
        return out


def fiscal_period(
    realized: list[RealizedSale],
    period: str,
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> FrTaxPeriod:
    """Summarize an ISO date prefix ("YYYY" or "YYYY-MM") for the 2074.

    `buy_dates` is unused: France has no repurchase rule blocking a loss — a
    buy-back simply re-averages the holding, which the replay already did.
    """
    out = open_period(FrTaxPeriod, CODE, CURRENCY, period)
    for s in sales_in(period, realized, YEAR_START):
        out.sales.append(s)
        if is_crypto(s.ticker):
            out.crypto_gain += max(0.0, s.gain)
            out.crypto_loss += max(0.0, -s.gain)
            out.crypto_proceeds += s.proceeds
        if s.gain >= 0:
            out.realized_gain += s.gain
        else:
            out.realized_loss += -s.gain
    return out


def reporting_flags(
    total_foreign_value: float, settings: TaxSettings | None = None
) -> list[ReportingFlag]:
    """Formulaire 3916: foreign accounts, declared at any value.

    There is no threshold to argue about — a compte-titres held abroad is
    declarable even if empty, and the penalty for omitting it is a fixed fine
    per account per year. Whether your broker counts as "abroad" is the part
    the ledger cannot know, so this stays a flag.
    """
    held = f"securities held abroad ~{total_foreign_value:,.0f} EUR"
    msg = (
        f"{held}: a foreign account is declarable on formulaire 3916/3916-bis "
        "whatever it holds, and the gains go on the 2074."
        if total_foreign_value > 0
        else "nothing held abroad: your broker's IFU covers the declaration."
    )
    return [
        # Built directly: `flag` reads a threshold as ">=", which at zero would
        # report a duty for a book with nothing abroad.
        ReportingFlag(
            "formulaire_3916",
            total_foreign_value,
            FORM_3916_THRESHOLD,
            total_foreign_value > 0,
            msg,
        )
    ]
