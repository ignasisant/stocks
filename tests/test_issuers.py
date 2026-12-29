"""Which country taxed a dividend, and what Spain credits of it."""

import pytest

from stocks.portfolio import dividends, issuers
from stocks.portfolio.ledger import Transaction


def paid(ticker, withheld, currency="EUR", note="", day="2026-05-10", gross=100.0):
    return Transaction(date=day, ticker=ticker, action="dividend", price=gross,
                       fee=withheld, currency=currency, note=note)


def bare(ticker):
    return ticker.upper(), ""


@pytest.fixture(autouse=True)
def unmapped(monkeypatch):
    """No alias, ISIN map or profile on disk decides an answer here."""
    seen: dict[str, dict] = {}
    monkeypatch.setattr(issuers, "line", bare)
    monkeypatch.setattr(issuers.profiles, "known", seen.get)
    return seen


def where(tx):
    return issuers.country(tx, bare)


@pytest.mark.parametrize("tx, country", [
    (paid("SAN.MC", 19), "ES"),
    (paid("SAN", 19), "ES"),  # a broker's bare code, at Spain's rate
    (paid("SAN", 12.31, gross=64.65), "ES"),  # rounded lot by lot
    (paid("SAN", 25), None),  # Sanofi's rate: not to be called Spanish
    (paid("SAN", 19, "USD"), "ES"),  # the New York receipt
    (paid("TEF", 19, note="ibkr ES0178430E18"), "ES"),
    (paid("FER.MC", 15), "NL"),
    (paid("FER.MC", 19, day="2023-05-10"), "ES"),  # before it moved
    (paid("MTS.MC", 15), "LU"),
    (paid("AIR.MC", 15), "NL"),
    (paid("IAG.MC", 19), "ES"),
    (paid("IAG.L", 19), "ES"),
    (paid("NOVO-B.CO", 27, "DKK"), "DK"),
    (paid("NVO", 27, "USD", "US6701002056"), "DK"),  # an American ISIN
    (paid("TSM", 21, "USD", "US8740391003"), "TW"),
    (paid("NL0010273215", 15), "NL"),
    (paid("KO", 15, "USD", "US1912161007"), "US"),
    (paid("KO", 15, "USD"), None),
])
def test_the_issuer_s_country(tx, country):
    assert where(tx) == country


def test_the_isin_an_import_tied_to_the_symbol_counts():
    tx = paid("XVALO.MC", 15)
    assert issuers.country(tx, lambda t: (t, "BRVALEACNOR0")) == "BR"


def test_a_foreign_head_office_does_not_make_a_madrid_payer_foreign(unmapped):
    unmapped["IAG.MC"] = {"country": "United Kingdom"}
    assert where(paid("IAG.MC", 19)) == "ES"


def test_the_profile_places_a_receipt_and_a_foreign_line(unmapped):
    unmapped["ERIC"] = {"country": "Sweden"}
    unmapped["TSFA.DE"] = {"country": "Taiwan"}
    assert where(paid("ERIC", 30, "USD", "US2948216088")) == "SE"
    assert where(paid("TSFA.DE", 21)) == "TW"


def test_a_bare_euro_code_is_not_read_off_its_new_york_namesake(unmapped):
    unmapped["SAN"] = {"country": "Spain"}
    assert where(paid("SAN", 25)) is None


@pytest.mark.parametrize("ticker, currency, withheld, credit, refund", [
    ("SAN.MC", "EUR", 19, 0, 0),  # a prepayment of the IRPF
    ("SAN", "EUR", 19, 0, 0),
    ("FER.MC", "EUR", 15, 15, 0),
    ("RMS.PA", "EUR", 25, 15, 10),
    ("NOVO-B.CO", "DKK", 27, 27, 0),  # no treaty: nothing to refund
    ("7203.T", "JPY", 15.315, 5, 10.315),
    ("NOBODY", "EUR", 30, 15, 15),  # unknown is not "no treaty"
    ("KO", "USD", 0, 0, 0),
])
def test_what_is_credited_and_refunded(ticker, currency, withheld, credit, refund):
    got = issuers.relief(paid(ticker, withheld, currency), bare)
    assert got == (pytest.approx(credit), pytest.approx(refund))


def test_the_dividends_tab_and_the_tax_bill_credit_the_same():
    """Dividends said 438 EUR was creditable where Taxes credited 138."""
    rows = [paid(t, w) for t, w in (
        ("SAN.MC", 19), ("SAN", 19), ("FER.MC", 15), ("NOVO-B.CO", 27),
        ("RMS.PA", 25), ("7203.T", 15))]

    def same(amount, *_):
        return amount

    year = dividends.by_year(rows, to_base=same)[2026]
    taxed = sum(p.foreign_tax for p in dividends.payments(rows, to_base=same))
    assert year.creditable == pytest.approx(taxed) == pytest.approx(15 + 27 + 15 + 5)
    assert year.reclaimable == pytest.approx(10 + 10)
    assert year.withheld == pytest.approx(120)


def test_every_country_has_one_name_and_one_answer():
    names = [n for _, n in issuers._TREATIES.values()] + list(issuers._NO_TREATY.values())
    assert len(names) == len(set(names))
    assert not issuers._TREATIES.keys() & issuers._NO_TREATY.keys()
    assert {*issuers._VENUES.values(), *issuers._RECEIPTS.values()} <= issuers._KNOWN
    assert issuers.treaty_cap(None) == issuers.USUAL_CAP
