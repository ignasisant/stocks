"""One company whose broker changed its ticker between two statements.

Every row here is invented: OLDX is the ticker of the first statement, NEWX the
one the second prints for the same trades.
"""

from dataclasses import replace
from datetime import date

import pytest

from stocks import i18n
from stocks.chat import book
from stocks.portfolio import doctor, edits, ledger, positions
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.validate import validate

TODAY = date(2026, 8, 2)
KNOWN = {"OLDX", "NEWX", "OTHR"}

BUY = Transaction("2025-02-03", "OLDX", "buy", 7.654321, 12.34, "USD", 1.0, "revolut")
SELL = Transaction("2025-05-06", "OLDX", "sell", 7.654321, 9.87, "USD", 1.0, "revolut")


def _as(ticker, *txs):
    """`txs` as another statement prints them: its ticker, its row numbers."""
    return [
        replace(t, ticker=ticker, id=None, ref=f"r{i}", line=f"l{i}")
        for i, t in enumerate(txs)
    ]


def _booked(*txs):
    return [replace(t, id=i + 1) for i, t in enumerate(txs)]


def _check(rows, prior):
    return validate(ParseResult(transactions=list(rows)), prior, known=KNOWN, today=TODAY)


def _keys(c):
    return [i.key for i in c.issues]


# ------------------------------------------------------------------ the import


def test_trades_booked_under_the_old_ticker_are_possible_duplicates():
    v = _check(_as("NEWX", BUY, SELL), _booked(BUY, SELL))
    assert [_keys(c) for c in v.checked] == [["validate.renamed_duplicate"]] * 2
    assert v.fresh == [] and len(v.importable) == 2 and not v.rejected
    text = v.checked[0].issues[0].message
    assert "OLDX" in text and "NEWX" in text


def test_only_the_repeated_rows_are_left_out():
    later = replace(BUY, date="2025-09-01", quantity=1.234567)
    v = _check(_as("NEWX", BUY, SELL, later), _booked(BUY, SELL))
    assert [t.date for t in v.fresh] == ["2025-09-01"]


def test_a_proven_rename_covers_its_whole_shares_and_dividends():
    whole = replace(BUY, date="2025-02-10", quantity=3.0)
    paid = Transaction("2025-03-03", "OLDX", "dividend", 0, 2.5, "USD", 0.0, "revolut")
    v = _check(_as("NEWX", BUY, whole, paid), _booked(BUY, whole, paid))
    assert v.fresh == []


def test_round_trades_in_two_companies_are_not_a_rename():
    for quantity in (10.0, 2.5, 0.25):
        a = replace(BUY, quantity=quantity, price=100.0)
        v = _check(_as("NEWX", a), _booked(a))
        assert len(v.fresh) == 1 and _keys(v.checked[0]) == []


def test_any_figure_that_differs_makes_it_another_trade():
    for other in (
        {"date": "2025-02-04"},
        {"action": "sell"},
        {"quantity": 7.654322},
        {"price": 12.35},
        {"currency": "EUR"},
        {"fee": 1.5},
    ):
        [row] = _as("NEWX", replace(BUY, **other))
        [checked] = _check([row], _booked(BUY)).checked
        assert "validate.renamed_duplicate" not in _keys(checked), other


def test_a_statement_that_still_prints_the_old_ticker_renamed_nothing():
    v = _check(_as("OLDX", BUY) + _as("NEWX", BUY), _booked(BUY))
    assert [t.ticker for t in v.fresh] == ["NEWX"]


def test_one_file_with_the_same_fill_in_two_companies_books_both():
    v = _check(_as("NEWX", BUY) + _as("OTHR", BUY), [])
    assert len(v.fresh) == 2


def test_two_coins_at_one_price_are_two_coins():
    """Two dollar coins bought with the same money on one day agree on it all."""
    coin = replace(BUY, ticker="USDC-EUR", price=0.92, currency="EUR")
    v = _check(_as("USDT-EUR", coin), _booked(coin))
    assert len(v.fresh) == 1


def test_each_booked_row_answers_for_one():
    v = _check(_as("NEWX", BUY, BUY, BUY), _booked(BUY, BUY))
    assert len(v.fresh) == 1


def test_a_later_sale_brings_the_history_back_and_says_so():
    """The sale is new and only NEWX's own rows can cover it: they go in, all of
    them, and the reader is told the old ticker still has its copy."""
    part = replace(SELL, date="2025-04-01", quantity=2.111111)
    rest = replace(SELL, date="2025-06-01", quantity=5.54321)
    v = _check(_as("NEWX", BUY, part, rest), _booked(BUY, part))
    assert not v.rejected and len(v.fresh) == 3
    assert [_keys(c) for c in v.checked] == [
        ["validate.renamed_needed"], ["validate.renamed_needed"], [],
    ]


# ------------------------------------------------------------------ the doctor


def _realized(rows):
    return sum(s.gain for s in positions.build(rows)[1])


def test_the_doctor_finds_a_book_already_doubled_and_undoes_it(tmp_path):
    db = tmp_path / "portfolio.db"
    ledger.add_many([BUY, SELL, *_as("NEWX", BUY, SELL)], db)
    rows = ledger.all_transactions(db)
    [finding] = doctor.fixable(rows)
    assert finding.kind == "duplicate" and finding.ticker == "NEWX"
    assert finding.detail["labels"] == ["OLDX", "NEWX"]
    assert finding.detail["copies"] == 2

    planned = edits.plan(finding.fix, db)
    assert planned.ok
    edits.commit(finding.fix, planned.token, source="api", path=db)
    after = ledger.all_transactions(db)
    assert {t.ticker for t in after} == {"NEWX"} and len(after) == 2
    assert round(_realized(after) * 2, 6) == round(_realized(rows), 6)
    assert doctor.scan(after) == []


def test_the_doctor_keeps_what_only_one_ticker_has(tmp_path):
    """A half-overlap: the first statement ends before the last sale."""
    db = tmp_path / "portfolio.db"
    part = replace(SELL, date="2025-04-01", quantity=2.111111)
    rest = replace(SELL, date="2025-06-01", quantity=5.54321)
    first = replace(BUY, date="2025-01-07", quantity=1.0)
    ledger.add_many([first, BUY, part, *_as("NEWX", BUY, part, rest)], db)
    [finding] = doctor.fixable(ledger.all_transactions(db))
    planned = edits.plan(finding.fix, db)
    assert planned.ok
    edits.commit(finding.fix, planned.token, source="api", path=db)
    after = ledger.all_transactions(db)
    assert sorted(t.date for t in after) == [
        "2025-01-07", "2025-02-03", "2025-04-01", "2025-06-01"]
    assert {t.ticker for t in after} == {"NEWX"}


def test_the_newer_ticker_stays_whichever_was_imported_first():
    later = replace(BUY, ticker="NEWX", date="2025-09-01")
    rows = _booked(*_as("NEWX", BUY, SELL), later, BUY, SELL)
    [finding] = doctor.fixable(rows)
    assert finding.ticker == "NEWX"


def test_one_coincidence_is_no_rename_to_the_doctor():
    """Two names of one savings plan can fill at one price on one day."""
    assert doctor.scan(_booked(BUY, *_as("NEWX", BUY))) == []


def test_round_trades_are_no_rename_to_the_doctor():
    a, b = replace(BUY, quantity=10.0), replace(SELL, quantity=10.0)
    assert doctor.scan(_booked(a, b, *_as("NEWX", a, b))) == []


def test_a_lookup_that_joins_the_labels_still_removes_the_copies():
    """Merging the two labels alone would leave every trade in twice."""
    rows = _booked(BUY, SELL, *_as("NEWX", BUY, SELL))
    [finding] = doctor.scan(rows, lambda _label: "NEWX")
    assert finding.kind == "duplicate"


def test_a_ticker_is_kept_over_an_isin():
    rows = _booked(BUY, SELL, *_as("US0000000001", BUY, SELL))
    [finding] = doctor.fixable(rows)
    assert finding.ticker == "OLDX"


def test_one_shared_buy_is_warned_at_import_and_left_to_the_reader():
    """The new sale needs the buy, so it goes in warned; a single shared trade
    is too little for the doctor to call the two tickers one company."""
    v = _check(_as("NEWX", BUY, SELL), _booked(BUY))
    assert [_keys(c) for c in v.checked] == [["validate.renamed_needed"], []]
    assert not v.rejected
    assert doctor.scan(_booked(BUY, *v.fresh)) == []


@pytest.mark.parametrize("lang", ["en", "es", "it"])
def test_the_chat_names_both_tickers(lang, tmp_path):
    ctx = book._Ctx(
        db=tmp_path / "portfolio.db", resolve=None, today="2026-08-02", currency="EUR",
        tr=lambda key, **kw: i18n.translate(key, lang, **kw),
    )
    [finding] = doctor.scan(_booked(BUY, SELL, *_as("NEWX", BUY, SELL)))
    for text in (book._finding_line(finding, ctx), book._finding_summary(finding, ctx)):
        assert "OLDX" in text and "NEWX" in text and "2" in text
        assert "{" not in text and "chat." not in text
