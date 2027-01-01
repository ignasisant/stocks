"""Validation-layer tests — pure, no network, no real ledger DB."""

from datetime import date

import pytest

from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.validate import SPLIT_BOOKED, resolve_splits, validate

TODAY = date(2026, 8, 2)
KNOWN = {"AAPL", "SEZL", "GOOG"}


def _buy(ticker="AAPL", day="2025-01-03", qty=5.0, price=100.0):
    return Transaction(date=day, ticker=ticker, action="buy", quantity=qty, price=price)


def _sell(ticker="AAPL", day="2025-06-01", qty=2.0, price=150.0):
    return Transaction(date=day, ticker=ticker, action="sell", quantity=qty, price=price)


def _result(txs, skipped=None):
    return ParseResult(transactions=list(txs), skipped=list(skipped or []))


def test_clean_batch_is_importable():
    v = validate(_result([_buy(), _sell()]), [], known=KNOWN, today=TODAY)
    assert len(v.importable) == 2
    assert not v.rejected and not v.flagged


def test_future_and_ancient_dates_rejected():
    v = validate(
        _result([_buy(day="2026-12-31"), _buy(day="1985-01-01", ticker="GOOG")]),
        [],
        known=KNOWN,
        today=TODAY,
    )
    msgs = [i.message for c in v.rejected for i in c.errors]
    assert any("future" in m for m in msgs)
    assert any("too old" in m for m in msgs)
    assert v.importable == []


def test_a_trade_never_carries_a_negative_count_or_price():
    v = validate(
        _result([_buy(price=-5.0), _buy(ticker="GOOG", qty=-3.0), _sell(price=-1.0)]),
        [_buy(qty=10.0, day="2024-01-02")],
        known=KNOWN,
        today=TODAY,
    )
    keys = sorted(i.key for c in v.rejected for i in c.errors)
    assert keys == [
        "validate.negative_price",
        "validate.negative_price",
        "validate.negative_quantity",
    ]
    assert v.importable == []


def test_zero_stays_a_price_and_other_actions_keep_their_sign():
    fee = Transaction(date="2025-02-01", ticker="AAPL", action="fee",
                      quantity=0, price=-2.5)
    v = validate(_result([_buy(price=0.0), fee]), [], known=KNOWN, today=TODAY)
    assert not any(
        i.key.startswith("validate.negative_") for c in v.checked for i in c.issues
    )


def test_today_is_a_trade_day_and_tomorrow_is_not():
    v = validate(
        _result([_buy(day="2026-08-02"), _buy(day="2026-08-03", ticker="GOOG")]),
        [],
        known=KNOWN,
        today=TODAY,
    )
    assert [t.ticker for t in v.importable] == ["AAPL"]
    assert [i.key for c in v.rejected for i in c.errors] == ["validate.future_date"]


def test_unknown_ticker_warns_but_imports():
    v = validate(_result([_buy(ticker="DHER")]), [], known=KNOWN, today=TODAY)
    assert len(v.importable) == 1
    assert len(v.flagged) == 1
    assert "DHER" in v.flagged[0].warnings[0].message


def test_lookup_rescues_unknown_ticker():
    v = validate(
        _result([_buy(ticker="RMS.PA")]),
        [],
        known=set(KNOWN),
        lookup=lambda t: True,
        today=TODAY,
    )
    assert not v.flagged and len(v.importable) == 1


def test_malformed_ticker_rejected():
    v = validate(_result([_buy(ticker="TOOLONGSYM")]), [], known=KNOWN, today=TODAY)
    assert len(v.rejected) == 1
    assert "look like a ticker" in v.rejected[0].errors[0].message


def test_oversell_rejected_including_prior_ledger():
    prior = [_buy(qty=3)]
    v = validate(
        _result([_sell(qty=5, day="2025-06-01")]), prior, known=KNOWN, today=TODAY
    )
    assert len(v.rejected) == 1
    assert "were held" in v.rejected[0].errors[0].message


def test_sell_covered_by_prior_ledger_passes():
    prior = [_buy(qty=10)]
    v = validate(_result([_sell(qty=5)]), prior, known=KNOWN, today=TODAY)
    assert not v.rejected


def test_duplicate_against_ledger_warns():
    prior = [_buy()]
    v = validate(_result([_buy()]), prior, known=KNOWN, today=TODAY)
    assert len(v.flagged) == 1
    assert "already in your portfolio" in v.flagged[0].warnings[0].message
    # Importable as ever — but named, so a caller can leave it out.
    assert len(v.importable) == 1
    assert v.fresh == []
    assert len(v.duplicates) == 1


def test_buy_already_booked_as_a_transfer_in_is_a_duplicate():
    """The destination broker prints a transferred-in position as a buy; once
    the book holds it as the in leg, the same statement must not add it again
    — even at the broker's own price, which is never the departure's."""
    arrival = _buy(qty=15, price=178.59)
    arrival.action = "transfer_in"
    v = validate(_result([_buy(qty=15, price=178.59)]), [arrival],
                 known=KNOWN, today=TODAY)
    assert v.fresh == []
    assert len(v.duplicates) == 1


def test_buy_beside_a_transfer_in_of_another_size_is_new():
    arrival = _buy(qty=15)
    arrival.action = "transfer_in"
    v = validate(_result([_buy(qty=4)]), [arrival], known=KNOWN, today=TODAY)
    assert len(v.fresh) == 1


def test_dividend_with_its_tax_paired_is_the_gross_already_booked():
    paid = Transaction(date="2025-06-01", ticker="AAPL", action="dividend",
                       price=2.0, currency="EUR", note="ibkr")
    again = Transaction(date="2025-06-01", ticker="AAPL", action="dividend",
                        price=2.0, fee=0.3, currency="EUR", note="ibkr")
    v = validate(_result([again]), [paid], known=KNOWN, today=TODAY)
    assert v.fresh == []


def test_bare_ibkr_symbol_takes_the_listing_the_book_holds():
    held = _buy(ticker="AAPL.DE")
    row = _buy(ticker="AAPL", qty=3, day="2025-07-01")
    row.note = "ibkr"
    v = validate(_result([row]), [held], known=KNOWN | {"AAPL.DE"}, today=TODAY)
    assert [t.ticker for t in v.fresh] == ["AAPL.DE"]


def test_two_listings_in_the_book_leave_a_bare_symbol_alone():
    held = [_buy(ticker="AAPL.DE"), _buy(ticker="AAPL.L")]
    row = _buy(ticker="AAPL", qty=3, day="2025-07-01")
    row.note = "ibkr"
    v = validate(_result([row]), held, known=KNOWN | {"AAPL.DE"}, today=TODAY)
    assert [t.ticker for t in v.fresh] == ["AAPL"]


def test_same_trade_at_a_different_price_is_a_near_duplicate():
    """A re-read of one statement prices the same trade off whichever column
    the mapping picked that time; the exact key misses it."""
    v = validate(_result([_buy(price=100.5)]), [_buy(price=100.0)],
                 known=KNOWN, today=TODAY)
    assert len(v.duplicates) == 1
    assert "read twice" in v.duplicates[0].warnings[0].message


def test_a_batch_repeating_itself_flags_its_own_repeat():
    v = validate(_result([_buy(), _buy()]), [], known=KNOWN, today=TODAY)
    assert len(v.fresh) == 1
    assert len(v.duplicates) == 1


def test_partial_fills_of_one_order_survive_the_duplicate_check():
    """Two 1-share fills a minute apart price the same order differently, so
    the loose key calls the second a near-duplicate. Dropping it leaves the
    later sale short, which is the proof it was a real fill."""
    v = validate(
        _result([
            _buy(qty=1.0, price=248.645),
            _buy(qty=1.0, price=248.445),
            _sell(qty=2.0),
        ]),
        [],
        known=KNOWN,
        today=TODAY,
    )
    assert not v.duplicates
    assert not v.rejected
    assert len(v.fresh) == 3


def test_partial_fills_survive_when_the_book_ends_in_a_transfer_out():
    """A DEGIRO book moved whole to IBKR ends in transfers, not sales. The
    departure states how many shares the broker held, so it proves the
    second fill just as a later sale would."""
    out = Transaction(date="2025-02-03", ticker="AAPL", action="transfer_out",
                      quantity=2.0, price=412.75)
    v = validate(
        _result([
            _buy(qty=1.0, price=248.645),
            _buy(qty=1.0, price=248.445),
            out,
        ]),
        [],
        known=KNOWN,
        today=TODAY,
    )
    assert not v.duplicates
    assert not v.rejected
    assert len(v.fresh) == 3


def test_a_transfer_out_short_of_its_lots_is_not_an_oversell():
    """Shares bought before the statement's first row leave with the transfer
    all the same; the pairing rule keeps that lot open, so nothing is rejected."""
    out = Transaction(date="2025-02-03", ticker="AAPL", action="transfer_out",
                      quantity=5.0, price=412.75)
    v = validate(_result([_buy(qty=1.0), out]), [], known=KNOWN, today=TODAY)
    assert not v.rejected
    assert len(v.fresh) == 2


def test_a_true_repeat_is_still_dropped_when_the_book_closes_without_it():
    """The rescue is arithmetic, not amnesty: a repeat the sale does not need
    stays a duplicate."""
    v = validate(
        _result([_buy(qty=1.0, price=248.645), _buy(qty=1.0, price=248.445)]),
        [],
        known=KNOWN,
        today=TODAY,
    )
    assert len(v.duplicates) == 1
    assert len(v.fresh) == 1


def test_oversell_survives_a_dropped_duplicate_that_cannot_cover_it():
    """Restoring the duplicate still leaves the sale short, so the error stands."""
    v = validate(
        _result([_buy(qty=1.0, price=100.5), _buy(qty=1.0, price=100.0),
                 _sell(qty=9.0)]),
        [],
        known=KNOWN,
        today=TODAY,
    )
    assert len(v.rejected) == 1
    assert "were held" in v.rejected[0].errors[0].message


def test_two_same_day_dividends_are_not_duplicates():
    """No share count to key on, and a broker paying twice in a day is
    ordinary — only the exact check applies to these."""
    div = [
        Transaction(date="2025-03-01", ticker="AAPL", action="dividend",
                    quantity=0.0, price=12.0),
        Transaction(date="2025-03-01", ticker="AAPL", action="dividend",
                    quantity=0.0, price=4.5),
    ]
    v = validate(_result(div), [], known=KNOWN, today=TODAY)
    assert len(v.fresh) == 2
    assert not v.duplicates


def test_split_ratio_derived_from_held_quantity():
    # Real SEZL sequence: hold 6.20009223, split adds 31.00046115 -> exactly 6:1.
    txs = [
        _buy(ticker="SEZL", day="2025-02-24", qty=5.84960108, price=294.55),
        _sell(ticker="SEZL", day="2025-03-07", qty=5.84960108, price=220.99),
        _buy(ticker="SEZL", day="2025-03-28", qty=6.20009223, price=209.67),
    ]
    skipped = [
        {
            "row": 9, "type": "STOCK SPLIT", "reason": "stock split",
            "date": "2025-03-31", "ticker": "SEZL",
            "quantity": 31.00046115, "amount": 0.0, "currency": "USD",
        }
    ]
    result = _result(txs, skipped)
    v = validate(result, [], known=KNOWN, today=TODAY)
    splits = [t for t in v.importable if t.action == "split"]
    assert len(splits) == 1
    assert splits[0].quantity == 6.0
    assert splits[0].date == "2025-03-31"
    assert result.skipped == []  # resolved rows leave the skipped list


def test_underivable_split_stays_skipped():
    skipped = [
        {
            "row": 2, "type": "STOCK SPLIT", "reason": "stock split",
            "date": "2025-03-31", "ticker": "SEZL",
            "quantity": 10.0, "amount": 0.0, "currency": "USD",
        }
    ]
    result = _result([], skipped)  # nothing held -> no ratio
    assert resolve_splits(result, []) == []
    assert "underivable" in result.skipped[0]["reason"]


def test_a_hundred_to_one_etf_split_is_derived():
    """Revolut LYP5 (Amundi S&P 500 II): 15.1078 held, +1495.6718 added -> 100:1.
    The ratio table stopped at 50, so the row stayed skipped and the fund was
    valued on 91 shares instead of 1,587."""
    txs = [_buy(ticker="LYP5", day="2026-10-02", qty=15.10779592, price=498.56)]
    skipped = [
        {
            "row": 253, "type": "STOCK SPLIT", "reason": "stock split",
            "date": "2026-10-28", "ticker": "LYP5",
            "quantity": 1495.67179608, "amount": 0.0, "currency": "EUR",
        }
    ]
    result = _result(txs, skipped)
    splits = resolve_splits(result, [])
    assert [t.quantity for t in splits] == [100.0]
    assert result.skipped == []


def _reverse_split_row(quantity, ticker="XYZ", day="2025-07-25"):
    return {
        "row": 7, "type": "STOCK SPLIT", "reason": "stock split",
        "date": day, "ticker": ticker,
        "quantity": quantity, "amount": 0.0, "currency": "USD",
    }


def test_reverse_split_ratio_derived_from_the_shares_taken_away():
    """Revolut prints a 1:10 reverse split as the shares that went: 300 held,
    -270 on the split day, 30 left. Prod 2026-11-28 (VRCA) read only a positive
    count, so the row stayed skipped and the book kept ten times the shares."""
    txs = [_buy(ticker="XYZ", day="2024-10-14", qty=300.0, price=1.5)]
    result = _result(txs, [_reverse_split_row(-270.0)])
    v = validate(result, [], known=KNOWN | {"XYZ"}, today=TODAY)
    splits = [t for t in v.importable if t.action == "split"]
    assert [(t.date, t.quantity) for t in splits] == [("2025-07-25", 0.1)]
    assert "-270" in splits[0].note
    assert result.skipped == []


@pytest.mark.parametrize("day", ["2025-07-24", "2025-07-25", "2025-07-28"])
def test_a_derived_reverse_split_is_not_proposed_again_from_yahoo(day):
    """The row-derived 0.1 and Yahoo's own 0.1 are one split, even with the
    row a day or a weekend off Yahoo's date: the scan must not write a second,
    which would shrink the position again."""
    from stocks.portfolio.corporate import missing_splits

    txs = [_buy(ticker="XYZ", day="2024-10-14", qty=300.0, price=1.5)]
    result = _result(txs, [_reverse_split_row(-270.0, day=day)])
    book = list(txs) + resolve_splits(result, [])
    found = missing_splits(
        book,
        splits=lambda ticker: [("2025-07-25", 0.1)],
        close_on=lambda ticker, day: 15.0 if day == "2024-10-14" else None,
    )
    assert found == []


@pytest.mark.parametrize("day", ["2025-07-24", "2025-07-25", "2025-07-28"])
@pytest.mark.parametrize("with_buy", [True, False])
def test_a_split_row_for_a_split_the_book_already_holds_adds_nothing(day, with_buy):
    """The other order: the Yahoo scan wrote the 0.1 first (prod 11-28), and
    the same statement — or only its split row — comes in again, the row a
    day or a weekend off the ledger's date. No second split may land."""
    buy = _buy(ticker="XYZ", day="2024-10-14", qty=300.0, price=1.5)
    booked = Transaction(
        date="2025-07-25", ticker="XYZ", action="split", quantity=0.1, currency="USD"
    )
    result = _result([buy] if with_buy else [], [_reverse_split_row(-270.0, day=day)])
    v = validate(result, [buy, booked], known=KNOWN | {"XYZ"}, today=TODAY)
    assert not [t for t in v.importable if t.action == "split"]
    assert result.skipped[0]["reason"] == SPLIT_BOOKED


@pytest.mark.parametrize("taken", [-50.0, -300.0, -400.0])
def test_a_reverse_split_row_no_ratio_explains_stays_skipped(taken):
    """-50 of 300 is 5:6, no split; -300 leaves nothing (a delisting, not a
    split); -400 takes more than was held. All three are left to the reader,
    and the reason prints the sign."""
    txs = [_buy(ticker="XYZ", day="2024-10-14", qty=300.0, price=1.5)]
    result = _result(txs, [_reverse_split_row(taken)])
    assert resolve_splits(result, []) == []
    assert f"{taken:+.4f} added" in result.skipped[0]["reason"]


def test_sell_after_derived_split_not_flagged_as_oversell():
    txs = [
        _buy(ticker="SEZL", day="2025-03-28", qty=6.20009223, price=209.67),
        _sell(ticker="SEZL", day="2025-05-07", qty=20.0, price=100.59),
    ]
    skipped = [
        {
            "row": 5, "type": "STOCK SPLIT", "reason": "stock split",
            "date": "2025-03-31", "ticker": "SEZL",
            "quantity": 31.00046115, "amount": 0.0, "currency": "USD",
        }
    ]
    v = validate(_result(txs, skipped), [], known=KNOWN, today=TODAY)
    assert not v.rejected  # 6.2 held × 6 = 37.2 covers the 20-share sell


# ---------------------------------------------------------------- market splits
def _amzn_splits(ticker):
    return [("1999-09-02", 2.0), ("2022-06-06", 20.0)]


def test_oversell_rescued_by_a_market_split():
    """The statement prints the pre-split buy and the post-split sell and no
    corporate action between them — Yahoo's split is what closes the gap."""
    batch = [
        _buy(ticker="AMZN", day="2022-05-24", qty=1, price=2050),
        _sell(ticker="AMZN", day="2024-12-31", qty=20, price=221),
    ]
    v = validate(
        _result(batch), [], known={"AMZN"}, splits=_amzn_splits, today=TODAY
    )
    assert not v.rejected
    added = [c for c in v.checked if c.tx.action == "split"]
    assert len(added) == 1
    assert (added[0].tx.date, added[0].tx.quantity) == ("2022-06-06", 20.0)
    # It travels with the batch: the ledger needs it too, or positions.py
    # replays the same shortfall after the commit.
    assert added[0].tx in v.fresh
    assert "2022-06-06" in added[0].warnings[0].message


def test_split_outside_the_held_window_is_not_applied():
    """A split that predates the first buy changed nothing the user holds."""
    batch = [
        _buy(ticker="AMZN", day="2023-01-03", qty=1, price=100),
        _sell(ticker="AMZN", day="2023-06-01", qty=20, price=120),
    ]
    v = validate(
        _result(batch), [], known={"AMZN"}, splits=_amzn_splits, today=TODAY
    )
    assert len(v.rejected) == 1
    assert "were held" in v.rejected[0].errors[0].message
    assert not [c for c in v.checked if c.tx.action == "split"]


def test_split_already_in_the_ledger_is_not_added_twice():
    prior = [
        Transaction(date="2022-05-24", ticker="AMZN", action="buy",
                    quantity=1, price=2050),
        Transaction(date="2022-06-06", ticker="AMZN", action="split",
                    quantity=20),
    ]
    v = validate(
        _result([_sell(ticker="AMZN", day="2024-12-31", qty=20, price=221)]),
        prior,
        known={"AMZN"},
        splits=_amzn_splits,
        today=TODAY,
    )
    assert not v.rejected
    assert not [c for c in v.checked if c.tx.action == "split"]


def test_split_lookup_that_cannot_answer_leaves_the_error_standing():
    def boom(ticker):
        raise RuntimeError("yahoo said no")

    v = validate(
        _result([_sell(qty=5)]), [_buy(qty=1)], known=KNOWN, splits=boom,
        today=TODAY,
    )
    assert len(v.rejected) == 1
    assert "were held" in v.rejected[0].errors[0].message


def test_issues_carry_a_catalog_key_and_its_parameters():
    """The web app translates key/params; `message` is the English fallback."""
    v = validate(
        _result([_sell(qty=5)]), [_buy(qty=1)], known=KNOWN, today=TODAY
    )
    issue = v.rejected[0].errors[0]
    assert issue.key == "validate.oversell"
    assert issue.params["quantity"] == "5" and issue.params["held"] == "1.0000"


# --------------------------------------------------------------- crypto pairs

def test_a_long_coin_pair_is_not_a_malformed_ticker():
    """CHILLGUY-EUR is eight characters of coin; the symbol rule stops at six."""
    result = ParseResult(transactions=[
        Transaction(date="2025-05-08", ticker="CHILLGUY-EUR", action="buy",
                    quantity=9302.5, price=0.05, currency="EUR"),
    ])
    checked = validate(result, [], known=set())
    assert not checked.rejected
    assert [tx.ticker for tx in checked.importable] == ["CHILLGUY-EUR"]


def test_a_fund_nav_line_is_not_a_malformed_ticker():
    """A fund's Morningstar id runs to ten characters before its feed; a name
    with spaces is still no ticker."""
    result = ParseResult(transactions=[
        Transaction(date="2025-05-08", ticker="0P0001CJXS.F", action="buy",
                    quantity=12.5, price=8.01, currency="EUR"),
        Transaction(date="2025-05-08", ticker="CABK SMART RV EMER FI",
                    action="buy", quantity=12.5, price=8.01, currency="EUR"),
    ])
    checked = validate(result, [], known=set())
    assert [tx.ticker for tx in checked.importable] == ["0P0001CJXS.F"]
    assert [c.tx.ticker for c in checked.rejected] == ["CABK SMART RV EMER FI"]


def test_a_curated_coin_needs_no_watchlist_entry():
    result = ParseResult(transactions=[
        Transaction(date="2025-02-03", ticker="SOL-EUR", action="buy",
                    quantity=5.14, price=194.37, currency="EUR"),
    ])
    checked = validate(result, [], known=set())
    assert not checked.flagged  # no "unknown ticker": crypto is never in EDGAR


def test_a_revolut_crypto_buy_booked_gross_is_the_same_buy_reimported_net():
    """Older imports booked a Revolut crypto buy with the fee's coins still in
    its quantity; the statement re-read now books the coins that arrived. One
    buy at two quantities — matched by day, coin and fee, one for one."""
    note = "revolut crypto SOL"
    gross = Transaction("2025-02-03", "SOL-EUR", "buy", 5.144921, 194.37, "EUR", 9.9,
                        note)
    net = Transaction("2025-02-03", "SOL-EUR", "buy", 5.093986, 194.3664, "EUR", 9.9,
                      note + " net")
    again = Transaction("2025-02-03", "SOL-EUR", "buy", 5.082114, 194.82, "EUR", 9.9,
                        note + " net")
    v = validate(_result([net, again]), [gross], known={"SOL-EUR"}, today=TODAY)
    # A second 1,000 € buy that day, a minute later, is a buy of its own.
    assert len(v.duplicates) == 1 and v.fresh == [again]
    # Another broker's buy of the coin the same day is not Revolut's.
    other = Transaction("2025-02-03", "SOL-EUR", "buy", 5.0, 194.0, "EUR", 9.9, "kraken")
    assert validate(_result([other]), [gross], known={"SOL-EUR"},
                    today=TODAY).fresh == [other]


def test_a_net_dividend_is_a_duplicate_of_its_grossed_up_row():
    """Revolut prints what arrived; once the withholding is put back the book
    holds 10.00 gross less 1.50 withheld. Uploading the statement again must
    not book the same 8.50 a second time."""
    booked = Transaction(date="2025-03-01", ticker="AAPL", action="dividend",
                         quantity=0.0, price=10.0, fee=1.5, note="revolut")
    again = Transaction(date="2025-03-01", ticker="AAPL", action="dividend",
                        quantity=0.0, price=8.5, note="revolut")
    v = validate(_result([again]), [booked], known=KNOWN, today=TODAY)
    assert v.fresh == []
    assert len(v.duplicates) == 1


def test_an_fx_conversion_is_not_a_security_and_never_reaches_yahoo():
    # Prod 2026-11-27: an IBKR export read by the model carried its currency
    # conversions as EUR.USD / USD.AED rows; validation asked Yahoo for them
    # (yahoo.unlisted, which pages the owner) and a bought pair would sit in
    # the book as a holding that never prices.
    asked: list[str] = []

    def lookup(t):
        asked.append(t)
        return False

    fee = Transaction(date="2025-01-03", ticker="USD.AED", action="fee", fee=2.0)
    v = validate(
        _result([_buy(ticker="EUR.USD", qty=1000.0, price=1.08), fee]),
        [],
        known=KNOWN,
        lookup=lookup,
        today=TODAY,
    )
    assert asked == []
    assert [i.key for c in v.rejected for i in c.errors] == ["validate.currency_pair"]
    assert [i.key for c in v.flagged for i in c.warnings] == ["validate.currency_pair"]


def test_a_listed_share_with_a_suffix_is_still_looked_up():
    asked: list[str] = []
    v = validate(
        _result([_buy(ticker="RMS.PA")]),
        [],
        known=KNOWN,
        lookup=lambda t: asked.append(t) or True,
        today=TODAY,
    )
    assert asked == ["RMS.PA"] and len(v.importable) == 1


def _snapshot(ticker="AAPL", day="2026-01-02", qty=5.0):
    # What stocks.portfolio.ibkr books for a holdings line of an open-positions block.
    return Transaction(
        date=day, ticker=ticker, action="transfer_in", quantity=qty, price=100.0,
        note="ibkr snapshot US0378331005",
    )


def test_a_holdings_line_the_book_already_holds_is_not_imported_again():
    prior = [_buy(qty=5.0, day="2025-02-09")]
    v = validate(_result([_snapshot(qty=5.0)]), prior, known=KNOWN, today=TODAY)
    assert v.fresh == []
    assert [c.issues[0].key for c in v.duplicates] == ["validate.snapshot_duplicate"]


def test_a_holdings_line_with_a_different_count_is_left_out_and_named():
    # The shape of the Pol miss: IBKR lists 30 while the book bought 33 earlier.
    prior = [_buy(qty=9.0, day="2025-02-09"), _buy(qty=24.0, day="2025-04-10")]
    v = validate(_result([_snapshot(qty=30.0)]), prior, known=KNOWN, today=TODAY)
    assert v.fresh == []
    issue = v.duplicates[0].issues[0]
    assert issue.key == "validate.snapshot_overlap"
    assert issue.params["held"] == "33"
    assert "holds 33 AAPL" in issue.message


def test_a_holdings_line_for_shares_the_book_does_not_hold_is_a_new_arrival():
    v = validate(_result([_snapshot(qty=5.0)]), [], known=KNOWN, today=TODAY)
    assert v.fresh == [v.checked[0].tx]
    assert v.duplicates == []


def test_a_holding_booked_under_its_isin_still_counts_against_the_statement():
    # DEGIRO books the share under the ISIN; the holdings line names it as NOW.
    isin = "US81762P1021"
    prior = [_buy(ticker=isin, qty=33.0, day="2025-02-09")]
    snap = _snapshot(ticker="NOW", qty=30.0)
    snap = Transaction(
        date=snap.date, ticker="NOW", action="transfer_in", quantity=30.0,
        price=100.0, note=f"ibkr snapshot {isin}",
    )
    v = validate(_result([snap]), prior, known={"NOW"}, today=TODAY)
    assert v.fresh == []
    issue = v.duplicates[0].issues[0]
    assert issue.key == "validate.snapshot_overlap"
    assert issue.params["held"] == "33"


def test_a_split_ratio_past_the_table_is_still_derived_when_it_is_whole():
    from stocks.portfolio.validate import _snap_ratio

    assert _snap_ratio(1234.0001) == 1234.0
    assert _snap_ratio(1234.5) is None  # not a whole multiple: stays for the reader
    assert _snap_ratio(1 / 1234.0) == pytest.approx(1 / 1234.0)


def _lyp5_book(split_qty):
    txs = [_buy(ticker="LYP5", day="2026-10-02", qty=15.0, price=498.56)]
    skipped = [
        {
            "row": 9, "type": "STOCK SPLIT", "reason": "stock split",
            "date": "2026-10-28", "ticker": "LYP5",
            "quantity": split_qty, "amount": 0.0, "currency": "EUR",
        }
    ]
    return _result(txs, skipped)


def _keys(v):
    return [i.key for c in v.checked for i in c.issues]


def test_a_split_left_unapplied_is_a_warning_not_a_silent_skip():
    result = _lyp5_book(1234.5)  # 83.3:1 — not a whole ratio, stays skipped
    result.holdings = {"LYP5": 1249.5}
    v = validate(result, [], known=KNOWN | {"LYP5"}, today=TODAY)
    assert "validate.split_unresolved" in _keys(v)
    assert "validate.holdings_mismatch" in _keys(v)


def test_trades_that_match_the_statements_holdings_raise_nothing():
    result = _lyp5_book(1485.0)  # 100:1 on 15 held
    result.holdings = {"LYP5": 1500.0}
    v = validate(result, [], known=KNOWN | {"LYP5"}, today=TODAY)
    assert not {"validate.split_unresolved", "validate.holdings_mismatch"} & set(_keys(v))


def test_a_share_class_on_a_foreign_venue_is_a_ticker():
    """Rogers class B in Toronto, Volvo B in Stockholm: a class and a venue."""
    txs = [_buy(ticker="RCI-B.TO"), _buy(ticker="VOLV-B.ST"), _buy(ticker="BRK-B")]
    v = validate(_result(txs), [], known={"RCI-B.TO", "VOLV-B.ST", "BRK-B"},
                 today=TODAY)
    assert len(v.importable) == 3


def test_a_hong_kong_number_booked_short_is_the_padded_row():
    """A book imported before the reader padded Hong Kong numbers holds
    700.HK; the same statement read again writes 0700.HK, the same trade."""
    held = [_buy(ticker="700.HK")]
    v = validate(_result([_buy(ticker="0700.HK")]), held,
                 known={"0700.HK"}, today=TODAY)
    assert len(v.duplicates) == 1


@pytest.mark.parametrize("stated,warns", [(30.0, False), (12.0, True)])
def test_holdings_are_compared_with_a_booked_split_applied(stated, warns):
    """The statement prints the split row, the book already holds the split:
    the row is left out of the batch and its shares still count."""
    buy = _buy(day="2025-01-03", qty=5.0)
    split = Transaction(
        date="2025-03-31", ticker="AAPL", action="split", quantity=6.0,
        currency="USD",
    )
    result = _result(
        [buy],
        [{"row": 3, "type": "STOCK SPLIT", "reason": "stock split",
          "date": "2025-03-31", "ticker": "AAPL", "quantity": 25.0}],
    )
    result.holdings = {"AAPL": stated}
    v = validate(result, [buy, split], known={"AAPL"}, today=date(2025, 6, 1))
    assert result.skipped[0]["reason"] == SPLIT_BOOKED
    keys = [i.key for c in v.checked for i in c.issues]
    assert ("validate.holdings_mismatch" in keys) is warns
