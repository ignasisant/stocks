"""Whose tax was withheld from a dividend, and how much of it Spain credits.

Two questions the double-taxation credit (art. 80 LIRPF) turns on:

* The issuer's country. A Spanish payer's withholding prepays the IRPF, so it
  is no foreign tax; and a share is not from where it trades: Airbus,
  ArcelorMittal and Ferrovial are quoted in Madrid and withhold abroad.
* What Spain's treaty with that country lets it keep. Only that much is
  creditable, and the excess is the source country's to refund. With no treaty
  nothing caps the source, so all of it is creditable and none refundable.

`country` answers None when nothing says; an unknown country is not one
without a treaty, and is given the usual 15% cap. Local reads only.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from stocks.data import profiles
from stocks.data.symbols import isin_for_symbol
from stocks.portfolio.ledger import Transaction

HOME = "ES"
# What most of Spain's treaties allow on a portfolio dividend.
USUAL_CAP = 0.15

# The general (portfolio) dividend rate of every treaty in force, percent, and
# the country as Yahoo names it. Source: Agencia Tributaria, Manual de
# tributación de no residentes, Anexo III "Límites de imposición en los
# convenios" (page dated 2026-12-15). Where a cell lists several rates it is
# the one for an individual's listed shares: Japan 5 (10 is for deductible
# distributions), Mexico, China and Paraguay 10 and Romania 5 (0 is for pension
# funds or parents), Russia 15. The UK's is 15, not 10: its ordinary dividends
# carry no withholding, and what does, a REIT's distribution, has the 15 limit.
_TREATIES: dict[str, tuple[float, str]] = {
    "AL": (10, "Albania"), "DE": (15, "Germany"), "AD": (15, "Andorra"),
    "SA": (5, "Saudi Arabia"), "DZ": (15, "Algeria"), "AR": (15, "Argentina"),
    "AM": (10, "Armenia"), "AU": (15, "Australia"), "AT": (15, "Austria"),
    "AZ": (10, "Azerbaijan"), "BB": (5, "Barbados"), "BE": (15, "Belgium"),
    "BY": (10, "Belarus"), "BO": (15, "Bolivia"),
    "BA": (10, "Bosnia and Herzegovina"), "BR": (15, "Brazil"),
    "BG": (15, "Bulgaria"), "CV": (10, "Cape Verde"), "CA": (15, "Canada"),
    "QA": (5, "Qatar"), "CZ": (15, "Czech Republic"), "CY": (5, "Cyprus"),
    "CL": (10, "Chile"), "CN": (10, "China"), "CO": (5, "Colombia"),
    "KR": (15, "South Korea"), "CR": (12, "Costa Rica"), "HR": (15, "Croatia"),
    "CU": (15, "Cuba"), "DO": (10, "Dominican Republic"), "EC": (15, "Ecuador"),
    "EG": (12, "Egypt"), "AE": (15, "United Arab Emirates"),
    "SK": (15, "Slovakia"), "SI": (15, "Slovenia"), "US": (15, "United States"),
    "EE": (15, "Estonia"), "PH": (15, "Philippines"), "FI": (15, "Finland"),
    "FR": (15, "France"), "GE": (10, "Georgia"), "GR": (10, "Greece"),
    "HK": (10, "Hong Kong"), "HU": (15, "Hungary"), "IN": (15, "India"),
    "ID": (15, "Indonesia"), "IR": (10, "Iran"), "IE": (15, "Ireland"),
    "IS": (15, "Iceland"), "IL": (10, "Israel"), "IT": (15, "Italy"),
    "JM": (10, "Jamaica"), "JP": (5, "Japan"), "KZ": (15, "Kazakhstan"),
    "KW": (5, "Kuwait"), "LV": (10, "Latvia"), "LT": (15, "Lithuania"),
    "LU": (15, "Luxembourg"), "MK": (15, "North Macedonia"),
    "MY": (5, "Malaysia"), "MT": (5, "Malta"), "MA": (15, "Morocco"),
    "MX": (10, "Mexico"), "MD": (10, "Moldova"), "NG": (10, "Nigeria"),
    "NO": (15, "Norway"), "NZ": (15, "New Zealand"), "OM": (10, "Oman"),
    "NL": (15, "Netherlands"), "PK": (10, "Pakistan"), "PA": (10, "Panama"),
    "PY": (10, "Paraguay"), "PL": (15, "Poland"), "PT": (15, "Portugal"),
    "GB": (15, "United Kingdom"), "RO": (5, "Romania"), "RU": (15, "Russia"),
    "SV": (12, "El Salvador"), "SN": (10, "Senegal"), "RS": (10, "Serbia"),
    "SG": (5, "Singapore"), "ZA": (15, "South Africa"), "SE": (15, "Sweden"),
    "CH": (15, "Switzerland"), "TH": (10, "Thailand"),
    "TT": (10, "Trinidad and Tobago"), "TN": (15, "Tunisia"),
    "TR": (15, "Turkey"), "UY": (5, "Uruguay"), "UZ": (10, "Uzbekistan"),
    "VE": (10, "Venezuela"), "VN": (15, "Vietnam"),
}  # fmt: skip
# Countries whose companies trade and that are not in that table. Denmark is
# printed in it, with the note that it denounced the treaty from 1 January 2009.
_NO_TREATY: dict[str, str] = {
    "DK": "Denmark", "TW": "Taiwan", "KY": "Cayman Islands", "BM": "Bermuda",
    "PE": "Peru", "JE": "Jersey", "GG": "Guernsey", "IM": "Isle of Man",
    "MC": "Monaco", "LI": "Liechtenstein", "VG": "British Virgin Islands",
}  # fmt: skip

_BY_NAME = {
    HOME: HOME,
    "Spain": HOME,
    **{name: code for code, (_, name) in _TREATIES.items()},
    **{name: code for code, name in _NO_TREATY.items()},
}
_KNOWN = frozenset(_BY_NAME.values())

# Lines whose symbol misleads: (from this day on, country), latest last.
_ALWAYS = ""
_LINES: dict[str, list[tuple[str, str]]] = {
    # Quoted in Madrid, incorporated and withholding elsewhere.
    "AIR.MC": [(_ALWAYS, "NL")],
    "MTS.MC": [(_ALWAYS, "LU")],
    "APAM.MC": [(_ALWAYS, "LU")],
    "CCEP.MC": [(_ALWAYS, "GB")],
    # Spanish until Ferrovial, S.A. merged into its Dutch company.
    "FER.MC": [(_ALWAYS, "ES"), ("2023-06-16", "NL")],
    # Spanish, quoted in London too and run from there.
    "IAG.L": [(_ALWAYS, "ES")],
}
# Receipts traded in dollars, whose ISIN is American and whose issuer is not:
# the Spanish ones, and those whose country's cap is not the usual one.
_RECEIPTS: dict[str, str] = {
    **dict.fromkeys(("SAN", "BBVA", "TEF", "GRFS"), "ES"),
    "NVO": "DK",
    **dict.fromkeys(("TSM", "UMC", "ASX", "CHT"), "TW"),
    **dict.fromkeys(("TM", "SONY", "HMC", "MUFG", "SMFG", "MFG", "TAK"), "JP"),
}
# The venue's country, for a line nothing else describes.
_VENUES: dict[str, str] = {
    "MC": "ES", "DE": "DE", "PA": "FR", "AS": "NL", "MI": "IT", "BR": "BE",
    "LS": "PT", "SW": "CH", "VI": "AT", "L": "GB", "IR": "IE", "CO": "DK",
    "ST": "SE", "OL": "NO", "HE": "FI", "WA": "PL", "AT": "GR", "PR": "CZ",
    "T": "JP", "HK": "HK", "SS": "CN", "SZ": "CN", "KS": "KR", "KQ": "KR",
    "TW": "TW", "TWO": "TW", "SI": "SG", "AX": "AU", "NZ": "NZ", "TO": "CA",
    "V": "CA", "MX": "MX", "SA": "BR", "SN": "CL", "NS": "IN", "BO": "IN",
    "JO": "ZA", "TA": "IL", "KL": "MY", "JK": "ID", "BK": "TH",
}  # fmt: skip

_ISIN = re.compile(r"([A-Z]{2})[A-Z0-9]{9}[0-9]")
# What a Spanish payer withholds.
_HOME_RATE = 0.19

# A broker's code -> (its Yahoo symbol, the ISIN an import tied to that symbol).
Resolver = Callable[[str], tuple[str, str]]


def line(ticker: str) -> tuple[str, str]:
    """The Yahoo symbol a broker's code stands for (itself when unmapped) and
    its ISIN when one is known. It reads the alias and ISIN maps, so a pass
    over many rows caches it."""
    from stocks.data.fetch import resolve

    try:
        symbol = resolve(ticker).upper()
    except Exception:  # noqa: BLE001 - an unreadable alias file maps nothing
        symbol = ticker.upper()
    return symbol, isin_for_symbol(symbol) or ""


def _isin_country(text: str) -> str | None:
    """The first ISIN's country in `text`, when it is one listed above."""
    for word in text.upper().split():
        found = _ISIN.fullmatch(word)
        if found and found[1] in _KNOWN:
            return found[1]
    return None


def _profile_country(symbol: str) -> str | None:
    return _BY_NAME.get((profiles.known(symbol) or {}).get("country", ""))


def country(tx: Transaction, resolve: Resolver = line) -> str | None:
    """ISO code of the country that taxes `tx`'s issuer; None when unknown."""
    symbol, mapped = resolve(tx.ticker)
    dollars = tx.currency.upper() == "USD"
    if moves := _LINES.get(symbol):
        return [code for since, code in moves if since <= tx.date][-1]
    if dollars and symbol in _RECEIPTS:
        return _RECEIPTS[symbol]
    isin = _isin_country(f"{tx.ticker} {tx.note} {mapped}")
    # A US ISIN may be a receipt's, so it only stands if the profile agrees.
    if isin and isin != "US":
        return isin
    _, dot, venue = symbol.rpartition(".")
    if dot:
        # Not Yahoo's word in Madrid: it goes by the head office, and a foreign
        # one would turn a Spanish prepayment into a foreign credit.
        if venue == "MC":
            return HOME
        return _profile_country(symbol) or _VENUES.get(venue)
    if dollars:
        return _profile_country(symbol) or isin
    if isin:
        return isin
    # A bare broker code nothing places ("SAN": Santander or Sanofi). Its bare
    # Yahoo namesake is a New York line, so only the rate can tell.
    if tx.currency.upper() == "EUR" and _at_home_rate(tx):
        return HOME
    return None


def _at_home_rate(tx: Transaction) -> bool:
    """Whether what was withheld is Spain's 19%, give or take the cents a
    payment made in several lots loses to rounding."""
    slack = max(0.011, 0.003 * tx.price)
    return tx.fee > 0.05 and abs(tx.fee - _HOME_RATE * tx.price) <= slack


def treaty_cap(code: str | None) -> float:
    """Share of a dividend that may be credited in Spain as tax of `code`."""
    if code == HOME:
        return 0.0
    if code in _NO_TREATY:
        return 1.0
    if code in _TREATIES:
        return _TREATIES[code][0] / 100
    return USUAL_CAP


def relief(tx: Transaction, resolve: Resolver = line) -> tuple[float, float]:
    """(creditable in Spain, refundable by the source) of a dividend's
    withholding, in the row's currency. Neither for a Spanish payer: there the
    withholding is already a payment on account of the IRPF."""
    if tx.fee <= 0:
        return 0.0, 0.0
    code = country(tx, resolve)
    if code == HOME:
        return 0.0, 0.0
    creditable = min(tx.fee, treaty_cap(code) * tx.price)
    return creditable, tx.fee - creditable
