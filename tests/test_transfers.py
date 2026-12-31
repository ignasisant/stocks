"""Shares moving between brokers: netting, custody, and pairing the legs."""

from dataclasses import replace
from datetime import date

from stocks.portfolio import custody, positions, transfers
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult
from stocks.portfolio.validate import validate

# No FX anywhere in here: every leg of a transfer is in the security's own
# currency, and a converter would only obscure which number came from where.
NO_FX = lambda amount, currency, day: amount  # noqa: E731

BUY = Transaction("2025-07-18", "ASML", "buy", 1, 633.9, "EUR", 4.9, "degiro ASML")
OUT = Transaction("2026-08-06", "ASML", "transfer_out", 1, 1465.8, "EUR", 0,
                  "degiro ASML")
IN = Transaction("2026-09-14", "ASML", "transfer_in", 1, 633.9, "EUR", 0, "ibkr snapshot")


def test_a_matched_pair_realizes_nothing_and_keeps_the_original_basis():
    open_lots, realized = positions.build([BUY, OUT, IN], to_base=NO_FX)
    assert realized == []
    assert [(p.ticker, p.quantity, round(p.cost, 2)) for p in open_lots] == [
        ("ASML", 1.0, 638.8)
    ]


def test_a_matched_pair_keeps_the_acquisition_date_the_shares_were_bought_on():
    """The holding period does not restart: the lot is still the 2025 lot."""
    open_lots, _ = positions.build([BUY, OUT, IN], to_base=NO_FX)
    sold = Transaction("2026-10-01", "ASML", "sell", 1, 1400, "EUR", 0, "ibkr")
    _, realized = positions.build([BUY, OUT, IN, sold], to_base=NO_FX)
    assert [s.buy_date for s in realized] == ["2025-07-18"]
    assert round(realized[0].gain, 2) == round(1400 - 638.8, 2)


def test_every_matching_rule_agrees_a_transfer_is_not_a_disposal():
    for rule in positions.MATCHING_MODES:
        open_lots, realized = positions.build(
            [BUY, OUT, IN], to_base=NO_FX, matching=rule
        )
        assert realized == [], rule
        assert [round(p.cost, 2) for p in open_lots] == [638.8], rule


def test_an_arrival_nothing_departed_opens_the_position_at_its_reported_basis():
    open_lots, realized = positions.build([IN], to_base=NO_FX)
    assert realized == []
    assert [(p.ticker, p.quantity, p.cost) for p in open_lots] == [("ASML", 1.0, 633.9)]


def test_a_departure_with_no_arrival_leaves_the_lot_open():
    """The shares are at a broker whose statements are not imported yet —
    gone from the book would be a loss the account never took."""
    open_lots, realized = positions.build([BUY, OUT], to_base=NO_FX)
    assert realized == []
    assert [(p.ticker, p.quantity) for p in open_lots] == [("ASML", 1.0)]


def test_a_partly_covered_arrival_opens_only_the_shares_nothing_sent():
    """Six arrive, four were sent: two of them are an opening balance."""
    buy = replace(BUY, quantity=4, price=100, fee=0)
    out = replace(OUT, quantity=4)
    arrive = replace(IN, quantity=6, price=100)
    open_lots, realized = positions.build([buy, out, arrive], to_base=NO_FX)
    assert realized == []
    assert [(p.ticker, p.quantity, p.cost) for p in open_lots] == [("ASML", 6.0, 600.0)]


def test_order_of_import_does_not_change_the_answer():
    """Destination statements are routinely imported before source ones."""
    forward, _ = positions.build([BUY, OUT, IN], to_base=NO_FX)
    reversed_, _ = positions.build([IN, OUT, BUY], to_base=NO_FX)
    assert [(p.ticker, p.quantity, p.cost) for p in forward] == [
        (p.ticker, p.quantity, p.cost) for p in reversed_
    ]


# Shares that were here before the book starts, and later left for a broker
# whose statements were never imported: an opening balance, then a departure.
_HERE = Transaction("2020-01-10", "ASML", "transfer_in", 10, 50, "EUR", 0,
                    "ibkr snapshot")
_GONE = Transaction("2024-03-01", "ASML", "transfer_out", 10, 90, "EUR", 0, "ibkr ASML")


def test_a_departure_years_after_an_arrival_does_not_cancel_it():
    """Shares cannot arrive before they leave: the two are not one move, so
    the lot stays open at its basis, exactly as it does for shares bought
    here that later left (`test_a_departure_with_no_arrival_leaves_the_lot_open`)."""
    open_lots, realized = positions.build([_HERE, _GONE], to_base=NO_FX)
    assert realized == []
    assert [(p.ticker, p.quantity, p.cost) for p in open_lots] == [("ASML", 10.0, 500.0)]
    assert transfers.unmatched_arrivals([_GONE, _HERE]) == {"ASML": 10.0}


def test_what_left_after_a_sale_is_still_held_not_gone():
    """Ten arrive, five are sold, five leave: five held, five sold once."""
    sold = Transaction("2022-03-01", "ASML", "sell", 5, 70, "EUR", 0, "ibkr ASML")
    open_lots, realized = positions.build(
        [_HERE, sold, replace(_GONE, quantity=5)], to_base=NO_FX
    )
    assert [(p.ticker, p.quantity, p.cost) for p in open_lots] == [("ASML", 5.0, 250.0)]
    assert [(r.quantity, r.proceeds) for r in realized] == [(5.0, 350.0)]


def test_a_departure_covers_an_arrival_however_much_later():
    """The shares may have sat for years at a broker the book never saw."""
    late = replace(IN, date="2031-02-01")
    assert _lots(BUY, OUT, late) == _lots(BUY)


def test_legs_dated_by_the_ids_they_were_imported_under_answer_the_same():
    """Only the rows' days decide, never the order they entered the book in."""
    one = [replace(_HERE, id=1), replace(_GONE, id=2)]
    other = [replace(_GONE, id=1), replace(_HERE, id=2)]
    assert _lots(*one) == _lots(*other) == [("ASML", 10.0, 500.0)]


def test_two_brokers_dating_one_move_a_few_days_out_of_order_is_one_move():
    """The receiving broker booked the arrival before the sending one booked
    the exit: still the same shares, not a second lot."""
    early = replace(IN, date="2026-08-03")
    assert _lots(BUY, OUT, early) == _lots(BUY)


def test_one_broker_printing_an_arrival_then_a_departure_is_not_a_move():
    """Days apart or years, the same broker says they came and then went."""
    came = replace(_HERE, date="2024-02-27")
    assert _lots(came, _GONE) == [("ASML", 10.0, 500.0)]


def test_hand_entered_legs_a_few_days_out_of_order_are_still_one_move():
    """Rows typed by hand name no broker, so they are not known to share one."""
    out = replace(OUT, note="")
    early = replace(IN, date="2026-08-03", note="")
    assert _lots(BUY, out, early) == _lots(BUY)


def test_validation_counts_the_same_shares_the_replay_holds():
    """The import check and the book share one rule: selling what arrived
    and never left is no oversell once a later departure is in the book."""
    sale = Transaction("2025-01-10", "ASML", "sell", 10, 95, "EUR", 0, "ibkr ASML")
    result = validate(
        ParseResult(transactions=[sale]), [_HERE, _GONE], known={"ASML"}, today=TODAY
    )
    assert result.rejected == []


def _lots(*rows):
    open_lots, _ = positions.build(list(rows), to_base=NO_FX)
    return [(p.ticker, p.quantity, p.cost) for p in open_lots]


# A split that lands while the shares are on their way: four leave, the
# company splits 4:1, sixteen arrive. One move of the same shares.
_FOUR = replace(BUY, quantity=4, price=100, fee=0)
_LEFT = replace(OUT, quantity=4)
_SPLIT = Transaction("2026-08-20", "ASML", "split", 4, 0, "EUR", 0, "split 4:1")
_LANDED = replace(IN, quantity=16, price=25)


def _held(*rows):
    open_lots, realized = positions.build(list(rows), to_base=NO_FX)
    assert realized == []
    return [(p.ticker, p.quantity, p.cost) for p in open_lots]


def test_a_split_between_the_legs_is_still_one_move_of_the_same_shares():
    """Ten out and forty in read as thirty new shares on top of the forty the
    split already made: 70 shares at 1,750 where 16 at 400 are held."""
    assert _held(_FOUR, _LEFT, _SPLIT, _LANDED) == [("ASML", 16.0, 400.0)]
    assert _held(_LANDED, _SPLIT, _LEFT, _FOUR) == [("ASML", 16.0, 400.0)]


def test_a_reverse_split_between_the_legs_is_the_same_move():
    merged = replace(_SPLIT, quantity=0.25)
    assert _held(_FOUR, _LEFT, merged, replace(IN, quantity=1, price=400)) == [
        ("ASML", 1.0, 400.0)
    ]


def test_a_split_on_the_arrival_day_lands_before_the_arrival():
    same_day = replace(_SPLIT, date=_LANDED.date)
    assert _held(_FOUR, _LEFT, same_day, _LANDED) == [("ASML", 16.0, 400.0)]


def test_a_split_outside_the_move_changes_nothing_about_the_pairing():
    before = replace(_SPLIT, date="2026-01-10")
    after = replace(_SPLIT, date="2026-10-01")
    assert _held(_FOUR, before, replace(_LEFT, quantity=16), _LANDED) == [
        ("ASML", 16.0, 400.0)
    ]
    assert _held(_FOUR, _LEFT, replace(IN, quantity=4, price=100), after) == [
        ("ASML", 16.0, 400.0)
    ]


def test_a_split_between_the_legs_opens_only_what_nothing_sent():
    """Twenty arrive post-split, sixteen of them the four that left: the other
    four open at the basis the broker reports, in their own shares."""
    arrive = replace(_LANDED, quantity=20)
    assert _held(_FOUR, _LEFT, _SPLIT, arrive) == [("ASML", 20.0, 500.0)]


def test_an_unpaired_arrival_before_a_split_still_splits():
    later = replace(_SPLIT, date="2026-10-01")
    assert _held(replace(IN, quantity=4, price=100), later) == [("ASML", 16.0, 400.0)]


def test_custody_splits_the_shares_that_are_on_their_way():
    where = custody.by_position([_FOUR, _LEFT, _SPLIT, _LANDED], to_base=NO_FX)
    assert {b: (c.quantity, round(c.cost, 2)) for b, c in where["ASML"].items()} == {
        "ibkr": (16.0, 400.0)
    }


def test_selling_what_a_split_in_transit_made_is_not_an_oversell():
    sell = Transaction("2026-09-20", "ASML", "sell", 16, 30, "EUR", 0, "ibkr")
    result = _validated(_FOUR, _LEFT, _SPLIT, _LANDED, sell)
    assert result.rejected == []
    over = replace(sell, quantity=17)
    refused = _validated(_FOUR, _LEFT, _SPLIT, _LANDED, over).rejected
    assert [c.tx.quantity for c in refused] == [17]


def test_custody_moves_the_shares_and_the_basis_to_the_receiving_broker():
    where = custody.by_position([BUY, OUT, IN], to_base=NO_FX)
    assert {b: (c.quantity, round(c.cost, 2)) for b, c in where["ASML"].items()} == {
        "ibkr": (1.0, 638.8)
    }


def test_custody_carries_the_basis_across_rather_than_restating_it():
    """The receiving broker rounds its average cost; the money did not change."""
    arrive = replace(IN, price=999.0)
    where = custody.by_position([BUY, OUT, arrive], to_base=NO_FX)
    assert round(where["ASML"]["ibkr"].cost, 2) == 638.8


def test_custody_opens_an_unpaired_arrival_at_the_reported_basis():
    where = custody.by_position([IN], to_base=NO_FX)
    assert {b: c.quantity for b, c in where["ASML"].items()} == {"ibkr": 1.0}
    assert round(where["ASML"]["ibkr"].cost, 2) == 633.9


def test_a_transfer_moves_no_cash_so_the_return_is_untouched():
    from stocks.analysis.portfolio import flow_series

    moved = flow_series([BUY, OUT, IN], to_base=NO_FX)
    traded = flow_series([BUY], to_base=NO_FX)
    assert list(moved.items()) == list(traded.items())


def test_shares_held_do_not_dip_while_the_shares_are_in_transit():
    from stocks.analysis.portfolio import shares_frame

    frame = shares_frame([BUY, OUT, IN], end="2026-09-20")
    assert frame["ASML"].min() == 1.0


# --------------------------------------------------------------- validation


TODAY = date(2026, 10, 1)


def _validated(*txs):
    return validate(ParseResult(transactions=list(txs)), [], known={"ASML"}, today=TODAY)


def test_selling_shares_that_arrived_by_transfer_is_not_an_oversell():
    sell = Transaction("2026-09-20", "ASML", "sell", 1, 1400, "EUR", 0, "ibkr")
    result = _validated(IN, sell)
    assert [t.action for t in result.importable] == ["transfer_in", "sell"]


def test_selling_more_than_arrived_is_still_an_oversell():
    """The netting is not a licence to sell shares the book never held."""
    sell = Transaction("2026-09-20", "ASML", "sell", 3, 1400, "EUR", 0, "ibkr")
    result = _validated(BUY, OUT, IN, sell)
    assert [c.tx.quantity for c in result.rejected] == [3]


# ------------------------------------------------------------------ pairing


def _ledger(*txs):
    return [replace(t, id=i + 1) for i, t in enumerate(txs)]


def test_pairing_reads_a_carried_over_basis_as_the_transfer_it_is():
    """DEGIRO books the departure as a sale at the market price; IBKR reports
    the basis the shares already had. That mismatch is the whole evidence."""
    sold = Transaction("2026-08-06", "NL0010273215", "sell", 1, 1465.8, "EUR", 0,
                       "degiro ASML HOLDING N.V.")
    arrived = Transaction("2026-09-14", "ASML", "transfer_in", 1, 633.9, "EUR", 0,
                          "ibkr snapshot NL0010273215")
    buy = replace(BUY, ticker="NL0010273215")
    [move] = transfers.propose(_ledger(buy, sold, arrived))
    assert (move.ticker_out, move.ticker_in) == ("NL0010273215", "ASML")
    assert (move.broker_out, move.broker_in) == ("degiro", "ibkr")
    assert move.quantity == 1 and move.rekey
    assert round(move.phantom_gain, 2) == 827.0


def test_pairing_leaves_a_real_sale_and_repurchase_alone():
    """Sold at 587 and bought back at 587: the new basis is the repurchase
    price, which is exactly what a transfer would not report."""
    sold = Transaction("2026-08-03", "US30303M1027", "sell", 8, 587.0, "USD", 0,
                       "degiro META PLATFORMS")
    bought = Transaction("2026-09-14", "META", "transfer_in", 8, 587.125, "USD", 0,
                         "ibkr snapshot US30303M1027")
    buy = Transaction("2025-01-02", "US30303M1027", "buy", 8, 581.8, "USD", 0, "degiro")
    assert transfers.propose(_ledger(buy, sold, bought)) == []


def test_pairing_needs_the_basis_to_be_distinguishable_at_all():
    """Sold at what the shares cost: neither reading is ruled out, so nothing
    is proposed rather than a coin flip."""
    buy = Transaction("2025-01-02", "US1234567890", "buy", 5, 100.0, "USD", 0, "degiro")
    sold = Transaction("2026-01-02", "US1234567890", "sell", 5, 100.5, "USD", 0, "degiro")
    arrived = Transaction("2026-01-05", "XYZ", "transfer_in", 5, 100.0, "USD", 0,
                          "ibkr snapshot US1234567890")
    assert transfers.propose(_ledger(buy, sold, arrived)) == []


def test_pairing_uses_fifo_because_that_is_what_the_broker_reports():
    """The oldest lots were sold off; the basis left behind is nothing like
    the position's lifetime average, and the receiving broker agrees."""
    old = Transaction("2024-01-02", "US1234567890", "buy", 2, 318.33, "USD", 0, "degiro")
    new = Transaction("2025-01-02", "US1234567890", "buy", 10, 261.93, "USD", 0, "degiro")
    sold_old = Transaction("2026-07-20", "US1234567890", "sell", 2, 422.31, "USD", 0,
                           "degiro")
    left = Transaction("2026-08-06", "US1234567890", "sell", 10, 412.75, "USD", 0,
                       "degiro")
    arrived = Transaction("2026-09-14", "UNH", "transfer_in", 10, 261.929, "USD", 0,
                          "ibkr snapshot US1234567890")
    [move] = transfers.propose(_ledger(old, new, sold_old, left, arrived))
    assert move.quantity == 10 and round(move.basis_out, 2) == 261.93


def test_pairing_refuses_a_partial_move():
    """33 left and 30 arrived: something else happened to the other three."""
    buy = Transaction("2025-01-02", "US1234567890", "buy", 33, 96.0, "USD", 0, "degiro")
    left = Transaction("2026-08-14", "US1234567890", "sell", 33, 127.25, "USD", 0,
                       "degiro")
    arrived = Transaction("2026-09-14", "NOW", "transfer_in", 30, 96.17, "USD", 0,
                          "ibkr snapshot US1234567890")
    assert transfers.propose(_ledger(buy, left, arrived)) == []


def test_pairing_refuses_two_rows_at_the_same_broker():
    buy = Transaction("2025-01-02", "AAA", "buy", 5, 10.0, "USD", 0, "degiro")
    left = Transaction("2026-01-02", "AAA", "sell", 5, 50.0, "USD", 0, "degiro")
    arrived = Transaction("2026-01-03", "AAA", "transfer_in", 5, 10.0, "USD", 0,
                          "degiro snapshot")
    assert transfers.propose(_ledger(buy, left, arrived)) == []


def test_pairing_refuses_an_arrival_half_a_year_later():
    buy = Transaction("2025-01-02", "AAA", "buy", 5, 10.0, "USD", 0, "degiro")
    left = Transaction("2026-01-02", "AAA", "sell", 5, 50.0, "USD", 0, "degiro")
    arrived = Transaction("2026-12-30", "AAA", "transfer_in", 5, 10.0, "USD", 0,
                          "ibkr snapshot")
    assert transfers.propose(_ledger(buy, left, arrived)) == []


def test_security_id_reads_the_isin_wherever_the_importer_left_it(monkeypatch):
    # The checkout's own watchlist.yaml may alias ASML to a listing; this is
    # about the ISIN, not whatever this machine's aliases say.
    from stocks.data import fetch

    monkeypatch.setattr(fetch, "ticker_aliases", lambda: {})
    assert transfers.security_id(replace(IN, note="ibkr snapshot NL0010273215")) == (
        "NL0010273215"
    )
    assert transfers.security_id(replace(IN, ticker="NL0010273215")) == "NL0010273215"
    assert transfers.security_id(replace(IN, note="ibkr snapshot")) == "ASML"


def _isin_map(**pairs):
    """An ISIN -> symbol lookup that records what it was asked."""
    asked: list[str] = []

    def resolve(isin: str) -> str:
        asked.append(isin)
        return pairs.get(isin, "")

    return resolve, asked


def test_pairing_joins_a_book_imported_before_any_of_this_existed():
    """The production case: DEGIRO history under the ISIN, an IBKR balance
    already committed as a plain buy under the symbol, nothing linking them."""
    buy = replace(BUY, ticker="NL0010273215")
    sold = Transaction("2026-08-06", "NL0010273215", "sell", 1, 1465.8, "EUR", 0,
                       "degiro ASML HOLDING N.V.")
    arrived = Transaction("2026-09-14", "ASML", "buy", 1, 633.9, "EUR", 0,
                          "ibkr snapshot")
    resolve, _ = _isin_map(NL0010273215="ASML")
    [move] = transfers.propose(_ledger(buy, sold, arrived), resolve=resolve)
    assert (move.ticker_out, move.ticker_in) == ("NL0010273215", "ASML")
    assert move.rekey and round(move.phantom_gain, 2) == 827.0


def test_two_labels_that_are_not_the_same_company_are_not_joined():
    buy = replace(BUY, ticker="NL0010273215")
    sold = Transaction("2026-08-06", "NL0010273215", "sell", 1, 1465.8, "EUR", 0,
                       "degiro ASML HOLDING N.V.")
    arrived = Transaction("2026-09-14", "SAP", "buy", 1, 633.9, "EUR", 0,
                          "ibkr snapshot")
    resolve, _ = _isin_map(NL0010273215="ASML")
    assert transfers.propose(_ledger(buy, sold, arrived), resolve=resolve) == []


def test_a_lookup_that_cannot_answer_proposes_nothing():
    buy = replace(BUY, ticker="NL0010273215")
    sold = Transaction("2026-08-06", "NL0010273215", "sell", 1, 1465.8, "EUR", 0,
                       "degiro")
    arrived = Transaction("2026-09-14", "ASML", "buy", 1, 633.9, "EUR", 0,
                          "ibkr snapshot")

    def dead(isin: str) -> str:
        raise RuntimeError("Yahoo is down")

    assert transfers.propose(_ledger(buy, sold, arrived), resolve=dead) == []


def test_nothing_is_looked_up_for_a_book_with_nothing_to_repair():
    """The lookup costs a network round-trip the first time an ISIN is seen,
    so it is asked only about rows that already match on every other count."""
    resolve, asked = _isin_map(NL0010273215="ASML")
    transfers.propose(_ledger(replace(BUY, ticker="NL0010273215")), resolve=resolve)
    assert asked == []

    # A sale of the wrong size is not a move, and settles no identity question.
    sold = Transaction("2026-08-06", "NL0010273215", "sell", 1, 1465.8, "EUR", 0,
                       "degiro")
    arrived = Transaction("2026-09-14", "ASML", "buy", 5, 633.9, "EUR", 0,
                          "ibkr snapshot")
    transfers.propose(
        _ledger(replace(BUY, ticker="NL0010273215"), sold, arrived), resolve=resolve
    )
    assert asked == []


# ------------------------------------------- the moves the narrow rules missed
# The Grifols case from production: DEGIRO books under the ISIN, IBKR under its
# bare symbol, and the ISIN lookup answers with Yahoo's venue-suffixed one.

GRF_BUY = Transaction("2024-03-01", "ES0171996087", "buy", 100, 8.0, "EUR", 2.0,
                      "degiro GRIFOLS")
GRF_SOLD = Transaction("2026-08-06", "ES0171996087", "sell", 100, 12.0, "EUR", 0,
                       "degiro GRIFOLS")


def test_a_bare_broker_symbol_meets_the_venue_suffixed_one():
    arrived = Transaction("2026-08-20", "GRF", "buy", 100, 8.02, "EUR", 0, "ibkr")
    resolve, _ = _isin_map(ES0171996087="GRF.MC")
    [move] = transfers.propose(_ledger(GRF_BUY, GRF_SOLD, arrived), resolve=resolve)
    assert (move.ticker_out, move.ticker_in) == ("ES0171996087", "GRF")
    assert round(move.phantom_gain, 2) == 398.0


def test_an_ordinary_buy_that_paid_a_commission_is_a_purchase_not_an_arrival():
    arrived = Transaction("2026-08-20", "GRF.MC", "buy", 100, 8.02, "EUR", 3.0, "ibkr")
    resolve, _ = _isin_map(ES0171996087="GRF.MC")
    assert transfers.propose(_ledger(GRF_BUY, GRF_SOLD, arrived), resolve=resolve) == []


def test_two_legs_both_brokers_called_a_transfer_meet_across_labels():
    """No sale to tell apart from a move — only labels that never met, and a
    book that holds the shares twice until they do."""
    left = replace(GRF_SOLD, action="transfer_out", price=0.0)
    arrived = Transaction("2026-08-20", "GRF.MC", "transfer_in", 100, 9.5, "EUR", 0,
                          "ibkr")
    resolve, _ = _isin_map(ES0171996087="GRF.MC")
    [move] = transfers.propose(_ledger(GRF_BUY, left, arrived), resolve=resolve)
    assert move.rekey and move.ticker_in == "GRF.MC"


def test_legs_already_booked_as_one_move_are_not_offered_again():
    left = replace(GRF_SOLD, action="transfer_out")
    arrived = replace(left, date="2026-08-20", action="transfer_in", price=8.02,
                      note="ibkr")
    assert transfers.propose(_ledger(GRF_BUY, left, arrived)) == []


def test_two_labels_one_isin_already_booked_as_transfers_are_not_offered():
    """DEGIRO's transfer_out under the ISIN, IBKR's transfer_in under the
    symbol with the ISIN in its note: `relabel` already reads one position
    and no gain, so an offer would announce a phantom gain the book lacks."""
    left = replace(GRF_SOLD, action="transfer_out")
    arrived = Transaction("2026-08-20", "GRF.MC", "transfer_in", 100, 8.02, "EUR", 0,
                          "ibkr ES0171996087")
    assert transfers.propose(_ledger(GRF_BUY, left, arrived)) == []


def test_a_day_of_departures_one_per_lot_pairs_with_the_single_arrival():
    first = replace(GRF_BUY, quantity=60)
    second = replace(GRF_BUY, date="2024-06-01", quantity=40)
    out_a = replace(GRF_SOLD, quantity=60)
    out_b = replace(GRF_SOLD, quantity=40)
    arrived = Transaction("2026-08-20", "GRF.MC", "transfer_in", 100, 8.02, "EUR", 0,
                          "ibkr snapshot ES0171996087")
    [move] = transfers.propose(_ledger(first, second, out_a, out_b, arrived))
    assert move.out_ids == (3, 4) and move.quantity == 100


def test_without_a_lookup_an_isin_never_meets_a_symbol():
    arrived = Transaction("2026-08-20", "GRF.MC", "buy", 100, 8.02, "EUR", 0, "ibkr")
    assert transfers.propose(_ledger(GRF_BUY, GRF_SOLD, arrived)) == []


def test_accepting_a_move_is_journalled_and_can_be_undone(tmp_path):
    from stocks.portfolio import edits, ledger

    db = tmp_path / "portfolio.db"
    arrived = Transaction("2026-08-20", "GRF.MC", "buy", 100, 8.02, "EUR", 0, "ibkr")
    ledger.add_many([GRF_BUY, GRF_SOLD, arrived], db)
    before = ledger.all_transactions(db)
    resolve, _ = _isin_map(ES0171996087="GRF.MC")
    moves = transfers.propose(before, resolve=resolve)
    assert transfers.accept(moves, db) == 1
    after = ledger.all_transactions(db)
    assert {t.ticker for t in after} == {"GRF.MC"}
    assert [t.action for t in after] == ["buy", "transfer_out", "transfer_in"]
    [change] = edits.history(db)
    assert change.source == "import"
    edits.undo(change.id, path=db)
    assert ledger.all_transactions(db) == before


def test_income_under_a_bare_code_joins_the_listing_the_book_holds():
    """IBKR's Transaction History prints no exchange on a dividend."""
    held = Transaction("2026-01-02", "ASML.AS", "buy", 1, 600, "EUR", 0, "ibkr")
    paid = Transaction("2026-11-04", "ASML", "dividend", 0, 1.88, "EUR", 0.28, "ibkr")
    assert [t.ticker for t in transfers.relabel([held, paid])] == ["ASML.AS"] * 2


def test_income_keeps_its_code_when_the_listing_is_not_certain():
    paid = Transaction("2026-11-04", "ALV", "dividend", 0, 5, "USD", 0, "revolut")
    german = Transaction("2026-01-02", "ALV.DE", "buy", 1, 250, "EUR", 0, "clicktrade")
    us = Transaction("2026-01-02", "ALV", "buy", 1, 90, "USD", 0, "revolut")
    vienna = replace(german, ticker="ALV.VI")
    assert transfers.relabel([german, us, paid])[-1].ticker == "ALV"
    assert transfers.relabel([german, vienna, paid])[-1].ticker == "ALV"


def test_a_sale_between_the_departure_and_the_arrival_finds_its_shares():
    """DEGIRO books ServiceNow by ISIN, IBKR sells it as NOW before the
    holdings snapshot that names both."""
    isin = "US81762P1021"
    book = [
        Transaction("2026-02-09", isin, "buy", 33, 100, "USD", 0, "degiro", id=1),
        Transaction("2026-08-14", isin, "transfer_out", 33, 120, "USD", 0,
                    "degiro", id=2),
        Transaction("2026-09-14", "NOW", "transfer_in", 30, 100, "USD", 0,
                    f"ibkr snapshot {isin}", id=3),
    ]

    def checked(quantity):
        sold = Transaction("2026-08-24", "NOW", "sell", quantity, 128.86, "USD", 1,
                           "ibkr")
        result = validate(ParseResult(transactions=[sold]), book, known={"NOW"},
                          today=date(2026, 12, 23))
        return result.checked[0].errors

    assert not checked(3)
    assert checked(34)  # more than DEGIRO ever held is still refused
