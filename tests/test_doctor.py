"""What looks wrong in a book: found, explained, and fixed by an undoable edit."""

from dataclasses import replace

import pytest

from stocks.portfolio import doctor, edits, ledger
from stocks.portfolio.ledger import Transaction

GRF_BUY = Transaction("2024-03-01", "ES0171996087", "buy", 100, 8.0, "EUR", 2.0,
                      "degiro GRIFOLS")
GRF_SOLD = Transaction("2026-08-06", "ES0171996087", "sell", 100, 12.0, "EUR", 0,
                       "degiro GRIFOLS")
GRF_IN = Transaction("2026-08-20", "GRF", "buy", 100, 8.02, "EUR", 0, "ibkr")

SYMBOLS = {"ES0171996087": "GRF.MC", "GRF": "GRF.MC", "SAN": "SAN.MC",
           "SAN.MC": "SAN.MC", "SAN.PA": "SAN.PA", "AAPL": "AAPL"}


def resolve(label: str) -> str:
    return SYMBOLS.get(label, label)


def _ledger(*txs):
    return [replace(t, id=i + 1) for i, t in enumerate(txs)]


def test_the_grifols_book_is_found_and_the_fix_leaves_one_holding_and_no_gain(tmp_path):
    db = tmp_path / "portfolio.db"
    ledger.add_many([GRF_BUY, GRF_SOLD, GRF_IN], db)
    [finding] = doctor.scan(ledger.all_transactions(db), resolve)
    assert finding.kind == "transfer"
    assert finding.detail["phantom_gain"] == 398.0
    assert finding.detail["broker_out"] == "degiro"
    assert finding.key == "transfer:2-3"

    planned = edits.plan(finding.fix, db)
    assert planned.ok
    (gain,) = [e for e in planned.effects if e.realized_before]
    assert gain.realized_before == {"2026": 398.0} and gain.realized_after == {}
    edits.commit(finding.fix, planned.token, source="chat", path=db)
    assert doctor.scan(ledger.all_transactions(db), resolve) == []


def test_one_company_under_two_labels_is_joined_under_the_symbol():
    rows = _ledger(
        Transaction("2025-01-02", "SAN", "buy", 10, 3.0, "EUR", 1, "revolut"),
        Transaction("2025-02-02", "SAN.MC", "buy", 5, 3.5, "EUR", 1, "ibkr"),
    )
    [finding] = doctor.scan(rows, resolve)
    assert finding.kind == "two_labels" and finding.ticker == "SAN.MC"
    assert finding.fix == [{"op": "relabel", "ids": [1], "to": "SAN.MC"}]


def test_a_shared_root_is_never_reason_enough_to_join_two_companies():
    rows = _ledger(
        Transaction("2025-01-02", "SAN.MC", "buy", 10, 3.0, "EUR", 1, "revolut"),
        Transaction("2025-02-02", "SAN.PA", "buy", 5, 90.0, "EUR", 1, "ibkr"),
    )
    assert doctor.scan(rows, resolve) == []


def test_without_a_lookup_labels_are_left_as_they_are():
    rows = _ledger(
        Transaction("2025-01-02", "SAN", "buy", 10, 3.0, "EUR", 1, "revolut"),
        Transaction("2025-02-02", "SAN.MC", "buy", 5, 3.5, "EUR", 1, "ibkr"),
    )
    assert doctor.scan(rows) == []


def test_the_same_trade_from_two_exports_keeps_the_first_copy():
    trade = Transaction("2025-03-03", "AAPL", "buy", 4, 170.0, "USD", 1, "revolut")
    rows = _ledger(trade, replace(trade, price=170.4, note="ibkr"))
    [finding] = doctor.scan(rows)
    assert finding.kind == "duplicate"
    assert finding.fix == [{"op": "delete", "ids": [2]}]
    assert finding.detail["broker_dropped"] == "ibkr"


def test_two_fills_at_one_broker_are_two_trades():
    trade = Transaction("2025-03-03", "AAPL", "buy", 4, 170.0, "USD", 1, "revolut")
    assert doctor.scan(_ledger(trade, trade)) == []


def test_a_sale_of_shares_that_never_arrived_has_no_fix_to_offer():
    rows = _ledger(
        Transaction("2025-01-02", "AAPL", "buy", 1, 150.0, "USD", 0, "revolut"),
        Transaction("2025-06-02", "AAPL", "sell", 3, 190.0, "USD", 0, "revolut"),
    )
    [finding] = doctor.scan(rows)
    assert finding.kind == "oversold" and finding.fix == []
    assert "exceeds held" in finding.detail["message"]


def test_an_oversell_a_transfer_explains_is_reported_once_as_the_transfer():
    """The IBKR sale of Grifols oversells the bare label until the move joins
    the two — the move is the finding, not a second one about the symptom."""
    later = Transaction("2026-09-01", "GRF", "sell", 100, 9.0, "EUR", 0, "ibkr")
    rows = _ledger(GRF_BUY, replace(GRF_SOLD, action="transfer_out", price=0.0),
                   replace(GRF_IN, action="transfer_in"), later)
    kinds = [f.kind for f in doctor.scan(rows, resolve)]
    assert kinds == ["transfer"]


def test_a_healthy_book_has_nothing_to_say():
    rows = _ledger(GRF_BUY, replace(GRF_SOLD, quantity=40))
    assert doctor.scan(rows, resolve) == []


def test_a_key_still_names_its_finding_on_a_rescan():
    rows = _ledger(GRF_BUY, GRF_SOLD, GRF_IN)
    [finding] = doctor.scan(rows, resolve)
    assert doctor.by_key(rows, finding.key, resolve) == finding
    assert doctor.by_key(rows, "transfer:9-9", resolve) is None


# ------------------------------------------- Revolut crypto: fee left in coins
#
# Revolut's crypto export prints a buy's Quantity before the fee comes out;
# older imports booked it as printed. Rows below are the owner's book.

CAT = [
    Transaction("2025-05-10", "CAT-EUR", "buy", 44471331.2889, 1.1243198382163106e-05,
                "EUR", 4.95, "revolut crypto CAT"),
    Transaction("2026-06-18", "CAT-EUR", "sell", 44031065.1091, 1.13e-06, "EUR", 0,
                "revolut crypto CAT"),
]
CHILLGUY = [
    Transaction("2025-05-08", "CHILLGUY-EUR", "buy", 9302.54766102, 0.05, "EUR", 4.94,
                "revolut crypto CHILLGUY"),
    Transaction("2025-05-10", "CHILLGUY-EUR", "sell", 9210.45243918, 0.07, "EUR", 6.15,
                "revolut crypto CHILLGUY"),
    Transaction("2025-05-12", "CHILLGUY-EUR", "buy", 5332.18434205, 0.09, "EUR", 4.95,
                "revolut crypto CHILLGUY"),
    Transaction("2026-03-23", "CHILLGUY-EUR", "sell", 5279.39571706, 0.01, "EUR", 0,
                "revolut crypto CHILLGUY"),
]
METIS = Transaction("2025-05-10", "METIS-EUR", "buy", 25.60141493, 19.53, "EUR", 4.95,
                    "revolut crypto METIS")


def test_the_coins_a_sale_leaves_behind_are_the_fees(tmp_path):
    db = tmp_path / "portfolio.db"
    ledger.add_many([*CAT, *CHILLGUY, METIS], db)
    [finding] = doctor.scan(ledger.all_transactions(db))
    assert finding.kind == "fee_in_coins" and finding.ticker == "CAT-EUR"
    assert finding.detail["closed"] == ["CAT-EUR", "CHILLGUY-EUR"]
    assert finding.detail["buys"] == 4
    fields = {op["id"]: op["fields"] for op in finding.fix}
    # Emptied: each buy keeps what its sale sold, at fee / fee's coins — the
    # price the rounded 0.05 € column stood for (500 € / 9,302.55), within
    # the cent the Fees column was cut by.
    assert fields[1]["quantity"] == CAT[1].quantity
    assert fields[3]["quantity"] == CHILLGUY[1].quantity
    assert fields[3]["price"] == pytest.approx(500 / 9302.54766102, rel=3e-3)
    assert fields[5]["quantity"] == CHILLGUY[3].quantity
    # Still held: the fee's worth at the booked price, to the printed decimals.
    assert fields[7]["quantity"] == round(25.60141493 - 4.95 / 19.53, 8)
    assert fields[7]["price"] == 19.53 and fields[7]["note"].endswith(" net")

    planned = edits.plan(finding.fix, db)
    assert planned.ok and planned.positions_after == 1
    metis = next(e for e in planned.effects if e.ticker == "METIS-EUR")
    assert metis.cost_after == pytest.approx(500.0, abs=0.01)  # what was paid
    edits.commit(finding.fix, planned.token, source="chat", path=db)
    assert doctor.scan(ledger.all_transactions(db)) == []


def test_a_book_imported_net_or_already_cleaned_up_has_nothing_to_fix():
    net = _ledger(replace(CAT[0], quantity=CAT[1].quantity,
                          note="revolut crypto CAT net"), CAT[1])
    assert doctor.scan(net) == []
    # The dust was sold by hand: nothing left, nothing to say.
    swept = _ledger(*CAT, Transaction("2026-06-19", "CAT-EUR", "sell", 440266.1798,
                                      1e-6, "EUR", 0, "revolut crypto CAT"))
    assert doctor.scan(swept) == []


def test_a_partial_sale_is_not_read_as_emptying_the_position():
    rows = _ledger(METIS, Transaction("2025-06-01", "METIS-EUR", "sell", 20, 25.0,
                                      "EUR", 1, "revolut crypto METIS"))
    [finding] = doctor.scan(rows)
    assert finding.detail["closed"] == []
    assert finding.fix[0]["fields"]["quantity"] == round(25.60141493 - 4.95 / 19.53, 8)


def test_other_brokers_crypto_is_left_alone():
    assert doctor.scan(_ledger(*(replace(t, note="kraken CAT") for t in CAT))) == []


# ------------------------------------------------------------ the break trace


def _oversold(*txs):
    [finding] = doctor.scan(_ledger(*txs), resolve)
    assert finding.kind == "oversold"
    return finding


def test_a_sale_twice_over_is_traced_to_a_duplicate_import():
    f = _oversold(
        Transaction("2025-01-02", "AAPL", "buy", 10, 100.0, "USD", 0, "revolut"),
        Transaction("2025-03-02", "AAPL", "sell", 10, 120.0, "USD", 0, "revolut"),
        Transaction("2025-03-02", "AAPL", "sell", 10, 120.0, "USD", 0, "revolut"),
    )
    assert f.cause == "duplicate" and f.detail["cause"] == "duplicate"


def test_a_gap_equal_to_a_fee_in_units_is_traced_to_the_fee():
    # 10 bought, fee 1.0 at 100.0 = 0.01 shares; the broker sold all 10.01.
    f = _oversold(
        Transaction("2025-01-02", "AAPL", "buy", 10, 100.0, "USD", 1.0, "ibkr"),
        Transaction("2025-03-02", "AAPL", "sell", 10.01, 120.0, "USD", 0, "ibkr"),
    )
    assert f.cause == "fee" and f.detail["fee"] == 1.0


def test_a_sale_a_clean_factor_over_the_holding_is_traced_to_a_split():
    f = _oversold(
        Transaction("2025-01-02", "NVDA", "buy", 10, 100.0, "USD", 0, "ibkr"),
        Transaction("2025-03-02", "NVDA", "sell", 40, 30.0, "USD", 0, "ibkr"),
    )
    assert f.cause == "split"
    assert f.detail["factor"] == 4 and f.detail["known"] is False


def test_a_split_row_dated_after_the_sale_is_a_known_split():
    f = _oversold(
        Transaction("2025-01-02", "NVDA", "buy", 10, 100.0, "USD", 0, "ibkr"),
        Transaction("2025-03-02", "NVDA", "sell", 100, 30.0, "USD", 0, "ibkr"),
        Transaction("2025-03-09", "NVDA", "split", 10, 0, "USD", 0, "ibkr"),
    )
    assert f.cause == "split" and f.detail["known"] is True


def test_shares_sold_at_another_broker_are_traced_to_a_move():
    f = _oversold(
        Transaction("2025-01-02", "AAPL", "buy", 10, 100.0, "USD", 0, "degiro"),
        Transaction("2025-03-02", "AAPL", "sell", 10, 120.0, "USD", 0, "degiro"),
        Transaction("2025-04-02", "AAPL", "sell", 10, 125.0, "USD", 0, "ibkr"),
    )
    assert f.cause == "transfer"
    assert f.detail["broker_from"] == "degiro" and f.detail["broker_to"] == "ibkr"


def test_a_gap_nothing_accounts_for_is_unexplained():
    f = _oversold(
        Transaction("2025-01-02", "AAPL", "buy", 10, 100.0, "USD", 0, "ibkr"),
        Transaction("2025-03-02", "AAPL", "sell", 17, 120.0, "USD", 0, "ibkr"),
    )
    assert f.cause == "unexplained" and f.detail["short"] == 7


def test_the_other_findings_carry_the_cause_they_already_are():
    rows = _ledger(GRF_BUY, GRF_SOLD, GRF_IN)
    [finding] = doctor.scan(rows, resolve)
    assert finding.cause == "transfer"
    dup = _ledger(
        Transaction("2025-03-02", "AAPL", "buy", 5, 100.0, "USD", 0, "revolut"),
        Transaction("2025-03-02", "AAPL", "buy", 5, 100.0, "USD", 0, "ibkr"),
    )
    [finding] = doctor.scan(dup, resolve)
    assert finding.cause == "duplicate"


def test_a_snapshot_that_restates_shares_already_held_is_found_and_deleted(tmp_path):
    # Pol's case: shares bought at two brokers, then a holdings snapshot at
    # the statement's end counts the same shares once more.
    db = tmp_path / "portfolio.db"
    rows = [
        Transaction("2025-01-10", "ADBE", "buy", 3, 500.0, "USD", 1, "degiro"),
        Transaction("2025-02-01", "ADBE", "buy", 2, 510.0, "USD", 1, "ibkr"),
        Transaction("2025-06-30", "ADBE", "transfer_in", 5, 503.0, "USD", 0,
                    "ibkr snapshot US00724F1012"),
    ]
    ledger.add_many(rows, db)
    [finding] = doctor.scan(ledger.all_transactions(db), resolve)
    assert finding.kind == "snapshot_overlap" and finding.ticker == "ADBE"
    assert finding.ids == (3,) and finding.fix == [{"op": "delete", "ids": [3]}]
    assert finding.detail["held_before"] == 5.0

    planned = edits.plan(finding.fix, db)
    assert planned.ok
    edits.commit(finding.fix, planned.token, source="chat", path=db)
    assert doctor.scan(ledger.all_transactions(db), resolve) == []


def test_an_opening_snapshot_and_a_differing_one_are_left_alone():
    opening = _ledger(
        Transaction("2025-06-30", "NOW", "transfer_in", 30, 600.0, "USD", 0,
                    "ibkr snapshot US81762P1021"),
    )
    assert doctor.scan(opening, resolve) == []

    differs = _ledger(
        Transaction("2025-01-10", "ADBE", "buy", 3, 500.0, "USD", 1, "degiro"),
        Transaction("2025-06-30", "ADBE", "transfer_in", 5, 503.0, "USD", 0,
                    "ibkr snapshot US00724F1012"),
    )
    assert [f for f in doctor.scan(differs, resolve)
            if f.kind == "snapshot_overlap"] == []


def test_a_buy_made_after_the_snapshot_does_not_make_it_overlap():
    rows = _ledger(
        Transaction("2025-02-01", "ADBE", "transfer_in", 5, 503.0, "USD", 0,
                    "ibkr snapshot US00724F1012"),
        Transaction("2025-03-01", "ADBE", "buy", 5, 500.0, "USD", 1, "degiro"),
    )
    assert [f for f in doctor.scan(rows, resolve)
            if f.kind == "snapshot_overlap"] == []


def test_every_fixable_finding_is_picked_in_one_edit_without_touching_a_row_twice():
    from stocks.portfolio import ledger_ops

    rows = _ledger(
        Transaction("2025-01-10", "ADBE", "buy", 3, 500.0, "USD", 1, "degiro"),
        Transaction("2025-02-01", "ADBE", "buy", 2, 510.0, "USD", 1, "ibkr"),
        Transaction("2025-06-30", "ADBE", "transfer_in", 5, 503.0, "USD", 0,
                    "ibkr snapshot US00724F1012"),
        Transaction("2025-03-10", "AVGO", "buy", 4, 200.0, "USD", 1, "degiro"),
        Transaction("2025-03-10", "AVGO", "buy", 4, 200.0, "USD", 1, "ibkr"),
    )
    found = doctor.scan(rows, resolve)
    picked, ops = ledger_ops.combined(found)
    assert {f.kind for f in picked} == {"snapshot_overlap", "duplicate"}
    touched = [i for op in ops for i in op.get("ids", [])]
    assert len(touched) == len(set(touched)) == 2
