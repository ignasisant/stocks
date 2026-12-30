"""Germany — Abgeltungsteuer on capital income from securities.

Scope: realized gains/losses on securities for a private investor holding them
outside a business. NOT tax advice — a planning aid. Rules encoded:

* **Flat rate.** 25% Abgeltungsteuer (§32d EStG), plus the 5.5% solidarity
  surcharge *on the tax* (25% × 1.055 = 26.375%), plus church tax at 8% or 9%
  of the tax where the filer pays it. Church tax is deductible, which §32d(1)
  settles inside the assessment (`e / (4 + k)`), so the all-in rate is 27.82%
  at 8% and 27.99% at 9% — not 25% × 1.135/1.145.
* **FIFO.** §20(4) S.7 EStG matches the oldest lots first, which is what
  positions.py already does — no matching mode needed, and no wash-sale rule
  exists here, so a repurchase never blocks a loss.
* **Two loss circles (§20(6) EStG).** Losses on *shares* may only be set
  against gains on shares; everything else (funds, certificates, bonds) offsets
  capital income generally — including share gains. Both carry forward
  indefinitely, and the two carryforwards stay separate. They come off before
  the Sparer-Pauschbetrag, which only covers what they leave (§20(9) S.4).
* **Crypto is no capital income** but a private sale (§23 EStG): free after a
  year, gain and loss alike. Within the year the gain is taxed on the
  progressive scale (§32a) over the other income, unless the year's net is
  under €1,000 (€600 up to 2023): a Freigrenze, so at the line all of it is
  taxed. Its losses only offset the same kind of gain, later years included,
  and come off after that test. The solidarity surcharge falls on that tax
  only above its own Freigrenze (§3(3) SolZG), and eases in (§4 S.2); church
  tax is its rate of the tax. Both are what the gain adds to the filer's bill.
* **Teilfreistellung (§20 InvStG).** 30% of an equity fund's gain is exempt —
  and so is 30% of its loss, which is the half people forget. Applied to the
  tickers the caller classified as funds (`TaxSettings.fund_tickers`); with no
  classification the figures are computed without it and say so.
* **Sparer-Pauschbetrag.** €1,000 a year, €2,000 for a joint return, against
  the net positive capital income.

Not modelled: the Vorabpauschale on accumulating funds (it needs each fund's
year-end NAV and the Basiszins, neither of which is in a broker statement), the
Günstigerprüfung of capital income against the progressive scale, and any
Werbungskosten beyond the commissions already in the lots.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from math import floor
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
    flag,
    open_period,
    sales_in,
    set_off,
    shift_months,
    total,
)

CODE = "DE"
CURRENCY = "EUR"
# The tax year is the calendar year here.
YEAR_START = (1, 1)

FILING_STATUSES = ("single", "joint")
DEFAULT_STATUS = "single"

ABGELTUNGSTEUER = 0.25
SOLI_SURCHARGE = 0.055  # of the tax, not of the income
CHURCH_TAX_RATES = (0.0, 0.08, 0.09)  # 8% in BY/BW, 9% elsewhere

# Sparer-Pauschbetrag (§20(9) EStG), per year.
ALLOWANCE = {"single": 1_000.0, "joint": 2_000.0}

# Equity-fund partial exemption (§20 InvStG): applies to gains AND losses.
TEILFREISTELLUNG = 0.30

# Freigrenze on private sales (§23(3) S.5 EStG), by the first year of each.
PRIVATE_LIMIT: dict[int, float] = {2009: 600.0, 2024: 1_000.0}

# §32a(1) EStG by year: the basic allowance, the top of the first and second
# zones, each zone's coefficient, the second's constant, and what comes off
# the 42% and the 45% of the two flat ones.
TARIFF: dict[int, tuple[float, ...]] = {
    2024: (11_784, 17_005, 66_760, 954.80, 181.19, 991.21, 10_636.31, 18_971.06),
    2025: (12_096, 17_443, 68_480, 932.30, 176.64, 1_015.13, 10_911.92, 19_246.67),
    2026: (12_348, 17_799, 69_878, 914.51, 173.10, 1_034.87, 11_135.63, 19_470.38),
}
TOP_ZONE = 277_825.0

# §3(3) SolZG: assessed income tax up to this pays no surcharge (twice if
# joint), and past it no more than 11.9% of the excess (§4 S.2).
SOLI_FREE: dict[int, float] = {
    2021: 16_956.0, 2023: 17_543.0, 2024: 18_130.0, 2025: 19_950.0, 2026: 20_350.0,
}
SOLI_EASING = 0.119

# Any position held at a non-German broker: no Abgeltungsteuer was withheld at
# source, so the income belongs in Anlage KAP (KAP-INV for funds). A duty at
# any amount, hence a zero threshold rather than a value test.
ANLAGE_KAP_THRESHOLD = 0.0
# AWV/Bundesbank statistical reporting of securities held abroad (§67 AWV).
AWV_THRESHOLD = 5_000_000.0


def _status(settings: TaxSettings | None) -> str:
    s = (settings.filing_status if settings else DEFAULT_STATUS) or DEFAULT_STATUS
    s = s.lower()
    return s if s in FILING_STATUSES else DEFAULT_STATUS


def _church_rate(settings: TaxSettings | None) -> float:
    rate = float(settings.church_tax_rate if settings else 0.0)
    return rate if rate in CHURCH_TAX_RATES else 0.0


def tax_on_capital_income(
    income: float, church_tax_rate: float = 0.0
) -> float:
    """Abgeltungsteuer + solidarity surcharge (+ church tax) on `income`.

    Church tax is itself deductible, and §32d(1) EStG compensates for that in
    the assessment rather than in a separate deduction: the tax is `e / (4 + k)`
    where k is the church-tax rate. At k=0 that is plainly 25%; at k=0.09 it is
    24.45%, which is why the all-in rate lands at ~27.99% and not at
    25% × 1.145. Getting this wrong overstates the bill by ~0.6 points.
    """
    if income <= 0:
        return 0.0
    base = income / (4 + church_tax_rate)
    return base * (1 + SOLI_SURCHARGE + church_tax_rate)


def _latest(table: dict, year: int):
    """`year`'s entry, or the closest earlier one on file."""
    earlier = [y for y in table if y <= year]
    return table[max(earlier) if earlier else min(table)]


def income_tax(income: float, year: int, joint: bool = False) -> float:
    """§32a EStG on a taxable income; twice the tax on half of it if joint."""
    if joint:
        return 2 * income_tax(income / 2, year)
    free, first, second, a1, a2, c2, off3, off4 = _latest(TARIFF, year)
    x = float(floor(max(0.0, income)))
    if x <= free:
        return 0.0
    if x <= first:
        y = (x - free) / 10_000
        return (a1 * y + 1_400) * y
    if x <= second:
        z = (x - first) / 10_000
        return (a2 * z + 2_397) * z + c2
    return 0.42 * x - off3 if x <= TOP_ZONE else 0.45 * x - off4


def assessed_tax(
    income: float, year: int, joint: bool = False, church_tax_rate: float = 0.0
) -> float:
    """Income tax with the solidarity surcharge and church tax it brings."""
    due = income_tax(income, year, joint)
    over = max(0.0, due - _latest(SOLI_FREE, year) * (2 if joint else 1))
    soli = min(due * SOLI_SURCHARGE, over * SOLI_EASING)
    return due * (1 + church_tax_rate) + soli


@dataclass
class DeTaxPeriod(TaxPeriod):
    """One year of German capital income from securities.

    The base fields carry the combined totals (so the shared period chart and
    the summary line work unchanged); the fields below carry the split the two
    loss circles need. Fund figures are stored *after* Teilfreistellung —
    that exemption is a property of the income, not of the netting.
    """

    carries_balance: ClassVar[bool] = True

    share_gain: float = 0.0
    share_loss: float = 0.0
    # Funds and everything else: one general loss circle.
    general_gain: float = 0.0
    general_loss: float = 0.0
    # How much of the general figures came from funds, and what the partial
    # exemption took off them — surfaced as a note, not a separate bucket.
    fund_exempt: float = 0.0
    # Crypto sold within the year, and the net result of what was held longer,
    # which is in none of the other figures.
    private_gain: float = 0.0
    private_loss: float = 0.0
    private_exempt: float = 0.0
    funds_classified: bool = True
    settings: TaxSettings = field(default_factory=TaxSettings)

    # ------------------------------------------------------------- netting
    @property
    def share_net(self) -> float:
        """Net result inside the restricted share circle."""
        return self.share_gain - self.share_loss

    @property
    def general_net(self) -> float:
        """Net result of everything that offsets capital income generally."""
        return self.general_gain - self.general_loss

    @property
    def _capital(self) -> tuple[float, float]:
        """(share, general) gains once the year's own losses are set off."""
        share = max(0.0, self.share_net)
        general = self.general_net
        if general < 0:  # a general loss may offset shares
            return max(0.0, share + general), 0.0
        return share, general

    @property
    def _share_off(self) -> tuple[float, Carried]:
        """Earlier share losses first: they have nothing else to come off."""
        return set_off(self.brought.get("shares", ()), self._capital[0], self.year)

    @property
    def _general_off(self) -> tuple[float, Carried]:
        room = sum(self._capital) - self._share_off[0]
        return set_off(self.brought.get("general", ()), room, self.year)

    @property
    def _taxable_before_allowance(self) -> float:
        """Capital income left once every loss, earlier years' too, is off."""
        used = self._share_off[0] + self._general_off[0]
        return max(0.0, sum(self._capital) - used)

    @property
    def private_net(self) -> float:
        return self.private_gain - self.private_loss

    @property
    def _private_room(self) -> float:
        """The year's private gain, or 0 under the Freigrenze."""
        net = self.private_net
        return net if net >= _latest(PRIVATE_LIMIT, self.year) else 0.0

    @property
    def _private_off(self) -> tuple[float, Carried]:
        return set_off(self.brought.get("private", ()), self._private_room, self.year)

    @property
    def private_taxable(self) -> float:
        return max(0.0, self._private_room - self._private_off[0])

    @property
    def private_tax(self) -> float:
        """The progressive scale on the crypto gain, over the other income."""
        other = max(0.0, self.settings.other_income)
        joint = _status(self.settings) == "joint"
        church = _church_rate(self.settings)
        return assessed_tax(
            other + self.private_taxable, self.year, joint, church
        ) - assessed_tax(other, self.year, joint, church)

    @property
    def brought_forward(self) -> float:
        return self._share_off[0] + self._general_off[0] + self._private_off[0]

    @property
    def left_over(self) -> dict[str, Carried]:
        general = -self.general_net - max(0.0, self.share_net)
        return {
            "shares": carry_on(self._share_off[1], self.year, -self.share_net),
            "general": carry_on(self._general_off[1], self.year, general),
            "private": carry_on(self._private_off[1], self.year, -self.private_net),
        }

    @property
    def allowance(self) -> float:
        """Sparer-Pauschbetrag actually used this year."""
        if self.is_month:
            return 0.0
        cap = ALLOWANCE[_status(self.settings)]
        return min(cap, self._taxable_before_allowance)

    @property
    def capital_taxable(self) -> float:
        """Capital income after netting and the Sparer-Pauschbetrag."""
        return max(0.0, self._taxable_before_allowance - self.allowance)

    @property
    def net_taxable(self) -> float:
        """What the flat rate taxes, plus the crypto the scale does."""
        if self.is_month:
            return self.result
        return self.capital_taxable + self.private_taxable

    @property
    def open_gains(self) -> float:
        """A further loss on shares does not reach the crypto gain."""
        return self.capital_taxable

    @property
    def estimated_tax(self) -> float:
        return (
            tax_on_capital_income(self.capital_taxable, _church_rate(self.settings))
            + self.private_tax
        )

    @property
    def share_carryforward(self) -> float:
        """Unused share losses — deductible only against later share gains."""
        return total(self.left_over["shares"])

    @property
    def general_carryforward(self) -> float:
        """Unused general losses, after they offset any share gains."""
        return total(self.left_over["general"])

    @property
    def carryforward_loss(self) -> float:
        """Every pool's carryforward. Indefinite, but they stay separate."""
        return sum(total(left) for left in self.left_over.values())

    # ----------------------------------------------------------- UI surface
    def kpis(self) -> list[Kpi]:
        return [
            Kpi("net_taxable", self.net_taxable, "net_taxable_help"),
            Kpi("estimated_tax", self.estimated_tax, "estimated_tax_help"),
            Kpi("share_net", self.share_net, "share_net_help"),
            Kpi("general_net", self.general_net, "general_net_help"),
            Kpi("carryforward_loss", self.carryforward_loss,
                "carryforward_loss_help"),
        ]

    def notes(self) -> list[Note]:
        out: list[Note] = []
        if self.allowance:
            out.append(Note("allowance_note", {"used": round(self.allowance)}))
        out += self.brought_notes()
        if self.private_gain or self.private_loss:
            out.append(Note("crypto_note", {"net": round(self.private_net)}))
            if self.private_taxable and self.settings.other_income <= 0:
                out.append(Note("crypto_income_note"))
            elif 0 < self.private_net and not self._private_room:
                out.append(Note("crypto_limit_note"))
        if self.private_exempt:
            out.append(
                Note("crypto_exempt_note", {"net": round(self.private_exempt)})
            )
        if self.fund_exempt:
            out.append(
                Note("teilfreistellung_note", {"exempt": round(self.fund_exempt)})
            )
        elif not self.funds_classified:
            out.append(Note("funds_unclassified_note"))
        if self.share_carryforward:
            out.append(
                Note(
                    "share_loss_note",
                    {"carry": round(self.share_carryforward)},
                )
            )
        if _church_rate(self.settings):
            out.append(
                Note(
                    "church_note",
                    {"rate": f"{_church_rate(self.settings) * 100:.0f}"},
                )
            )
        out.append(Note("vorabpauschale_note"))
        return out


def _within_a_year(sale: RealizedSale) -> bool:
    """§23(1) Nr.2: no more than a year between buying and selling."""
    buy, sell = (date.fromisoformat(d) for d in (sale.buy_date, sale.sell_date))
    return sell <= shift_months(buy, 12)


def _is_fund(ticker: str, settings: TaxSettings) -> bool:
    return bool(settings.fund_tickers and ticker.upper() in settings.fund_tickers)


def fiscal_period(
    realized: list[RealizedSale],
    period: str,
    buy_dates: Acquisitions,
    settings: TaxSettings | None = None,
) -> DeTaxPeriod:
    """Summarize an ISO date prefix ("YYYY" or "YYYY-MM") for Anlage KAP.

    `buy_dates` is unused: Germany has no wash-sale rule, so a repurchase
    around a sale never blocks the loss. Kept for the shared signature.
    """
    cfg = settings or TaxSettings()
    out = open_period(
        DeTaxPeriod, CODE, CURRENCY, period,
        settings=cfg, funds_classified=cfg.fund_tickers is not None,
    )
    for s in sales_in(period, realized, YEAR_START):
        out.sales.append(s)
        gain = s.gain
        if is_crypto(s.ticker):
            if not _within_a_year(s):
                out.private_exempt += gain
                continue
            out.private_gain += max(0.0, gain)
            out.private_loss += max(0.0, -gain)
            out.realized_gain += max(0.0, gain)
            out.realized_loss += max(0.0, -gain)
            continue
        fund = _is_fund(s.ticker, cfg)
        if fund:
            # 30% of the fund's result — gain or loss — is out of scope.
            out.fund_exempt += abs(gain) * TEILFREISTELLUNG
            gain *= 1 - TEILFREISTELLUNG
        if gain >= 0:
            out.realized_gain += gain
            if fund:
                out.general_gain += gain
            else:
                out.share_gain += gain
            continue
        loss = -gain
        out.realized_loss += loss
        if fund:
            out.general_loss += loss
        else:
            out.share_loss += loss
    return out


def reporting_flags(
    total_foreign_value: float, settings: TaxSettings | None = None
) -> list[ReportingFlag]:
    """What holding these positions abroad adds to the return.

    A German bank withholds the Abgeltungsteuer at source and the income never
    reaches the return; a foreign broker withholds nothing, so the same income
    has to be declared. That is a duty at any amount, which is why the first
    flag has no threshold to clear.
    """
    kap = (
        f"foreign-held securities ~{total_foreign_value:,.0f} EUR: no "
        "Abgeltungsteuer is withheld abroad, so the income goes in Anlage KAP "
        "(KAP-INV for funds)."
        if total_foreign_value > 0
        else "no foreign-held securities: a German broker withholds at source."
    )
    awv = (
        f"foreign securities ~{total_foreign_value:,.0f} EUR ≥ 5,000,000 EUR: "
        "AWV statistical reporting to the Bundesbank may apply."
        if total_foreign_value >= AWV_THRESHOLD
        else f"foreign securities ~{total_foreign_value:,.0f} EUR "
        "< 5,000,000 EUR AWV threshold."
    )
    return [
        # Built directly: `flag` reads a threshold as ">=", which at zero would
        # report a duty for a book with nothing abroad.
        ReportingFlag(
            "anlage_kap",
            total_foreign_value,
            ANLAGE_KAP_THRESHOLD,
            total_foreign_value > 0,
            kap,
        ),
        flag("awv", total_foreign_value, AWV_THRESHOLD, awv),
    ]
