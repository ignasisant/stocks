"""Income a book is owed whether or not a statement ever said so.

Every test here is offline: the share timeline comes from the ledger and the
per-share history is handed in, so the only thing under test is the arithmetic
of entitlement — who held what the day before each ex-date.
"""

from __future__ import annotations

from datetime import date

import pytest

from stocks.data.dividends import DividendHistory
from stocks.portfolio import dividends as dv
from stocks.portfolio.ledger import Transaction

# Identity converter: 1 unit of anything is 1 unit of base, so the tests read
# as the shares × per-share arithmetic they are about.
SAME = lambda amount, ccy, day: amount  # noqa: E731
# A fixed rate, to prove the ex-date (not today) is what gets converted.
HALF = lambda amount, ccy, day: amount * (0.5 if ccy == "USD" else 1.0)  # noqa: E731


def tx(day, ticker, action, quantity=0.0, price=0.0, ccy="USD", tid=1):
    return Transaction(
        date=day, ticker=ticker, action=action, quantity=quantity,
        price=price, currency=ccy, id=tid,
    )


KO = DividendHistory(
    "KO",
    (("2024-03-14", 0.48), ("2024-06-13", 0.48), ("2025-03-14", 0.51)),
    "USD",
)


def test_shares_before_is_strict_the_buyer_on_the_ex_date_gets_nothing():
    book = [tx("2024-03-14", "KO", "buy", 100)]
    payments = dv.estimate_payments(book, {"KO": KO}, until="2025-12-31")
    # Bought ON the 14th: the March payment is the seller's, the June one ours.
    assert [(p.ex_date, p.shares) for p in payments] == [
        ("2024-06-13", 100.0),
        ("2025-03-14", 100.0),
    ]


def test_a_sale_stops_the_entitlement():
    book = [
        tx("2024-01-02", "KO", "buy", 100, tid=1),
        tx("2024-04-01", "KO", "sell", 60, tid=2),
        tx("2025-01-05", "KO", "sell", 40, tid=3),
    ]
    payments = dv.estimate_payments(book, {"KO": KO}, until="2025-12-31")
    assert [(p.ex_date, p.shares) for p in payments] == [
        ("2024-03-14", 100.0),
        ("2024-06-13", 40.0),
    ]
    assert payments[0].gross == pytest.approx(48.0)


def test_a_split_puts_both_sides_on_todays_shares():
    # Yahoo's per-share history is split-adjusted, so the ledger's quantities
    # have to be too: 10 shares bought before a 4:1 split are 40 today, and the
    # pre-split payment is quoted per post-split share.
    book = [
        tx("2024-01-02", "AAPL", "buy", 10, tid=1),
        tx("2024-05-01", "AAPL", "split", quantity=4, tid=2),
    ]
    history = DividendHistory("AAPL", (("2024-02-09", 0.06),), "USD")
    (payment,) = dv.estimate_payments(book, {"AAPL": history}, until="2024-12-31")
    assert payment.shares == 40.0
    assert payment.gross == pytest.approx(2.4)


def test_payments_after_until_belong_to_the_forecast():
    book = [tx("2023-01-02", "KO", "buy", 100)]
    payments = dv.estimate_payments(book, {"KO": KO}, until="2024-12-31")
    assert [p.ex_date for p in payments] == ["2024-03-14", "2024-06-13"]


def test_estimate_by_year_converts_at_the_ex_date_and_splits_by_ticker():
    book = [
        tx("2023-01-02", "KO", "buy", 100, tid=1),
        tx("2023-01-02", "SAN.MC", "buy", 200, ccy="EUR", tid=2),
    ]
    histories = {
        "KO": KO,
        "SAN.MC": DividendHistory("SAN.MC", (("2024-04-29", 0.10),), "EUR"),
    }
    payments = dv.estimate_payments(book, histories, until="2024-12-31")
    years = dv.estimate_by_year(payments, to_base=HALF)
    assert years[2024].by_ticker["KO"] == pytest.approx(48.0)  # 96 USD at 0.5
    assert years[2024].by_ticker["SAN.MC"] == pytest.approx(20.0)
    assert years[2024].gross == pytest.approx(68.0)


def test_history_currency_wins_over_the_trade_currency():
    # A broker that books a US trade in the account's currency doesn't change
    # what the dividend is declared in.
    book = [tx("2023-01-02", "KO", "buy", 100, ccy="EUR")]
    (payment,) = dv.estimate_payments(
        book, {"KO": DividendHistory("KO", (("2024-03-14", 0.48),), "USD")},
        until="2024-12-31",
    )
    assert payment.currency == "USD"
    # …and with no metadata, the ledger's own currency is the fallback.
    (fallback,) = dv.estimate_payments(
        book, {"KO": DividendHistory("KO", (("2024-03-14", 0.48),), None)},
        until="2024-12-31",
    )
    assert fallback.currency == "EUR"


def test_unrecorded_compares_per_ticker_not_per_year():
    book = [
        tx("2023-01-02", "KO", "buy", 100, tid=1),
        tx("2023-01-02", "PG", "buy", 100, tid=2),
        # Only KO's dividend was ever imported — and generously.
        tx("2024-03-20", "KO", "dividend", price=60.0, tid=3),
    ]
    histories = {
        "KO": DividendHistory("KO", (("2024-03-14", 0.48),), "USD"),
        "PG": DividendHistory("PG", (("2024-04-18", 1.00),), "USD"),
    }
    imported = dv.by_year(book, to_base=SAME)
    estimated = dv.estimate_by_year(
        dv.estimate_payments(book, histories, until="2024-12-31"), to_base=SAME
    )
    # KO's 12 of surplus must not cancel PG's missing 100.
    assert dv.unrecorded_by_year(imported, estimated) == {2024: pytest.approx(100.0)}


def test_forward_income_is_the_trailing_year_on_todays_shares():
    book = [
        tx("2023-01-02", "KO", "buy", 100, tid=1),
        tx("2026-01-05", "SOLD", "buy", 50, tid=2),
        tx("2026-02-05", "SOLD", "sell", 50, tid=3),
    ]
    histories = {
        "KO": DividendHistory(
            "KO",
            (
                ("2025-06-13", 0.51),   # outside the window
                ("2025-09-12", 0.51),
                ("2025-12-12", 0.51),
                ("2026-03-13", 0.53),
                ("2026-06-12", 0.53),
            ),
            "USD",
        ),
        "SOLD": DividendHistory("SOLD", (("2026-05-01", 2.00),), "USD"),
    }
    forward = dv.forward_income(book, histories, ref="2026-09-01")
    assert [f.ticker for f in forward] == ["KO"]  # nothing held, nothing owed
    (ko,) = forward
    assert ko.payments == 4
    assert ko.per_share == pytest.approx(2.08)
    assert ko.gross == pytest.approx(208.0)
    assert ko.last_ex == "2026-06-12"
    assert dv.forward_totals(forward, to_base=HALF, ref="2026-09-01") == {
        "KO": pytest.approx(104.0)
    }


def test_shares_bought_today_still_count_as_held():
    book = [tx("2026-09-01", "KO", "buy", 10)]
    forward = dv.forward_income(
        book, {"KO": DividendHistory("KO", (("2026-06-12", 0.53),), "USD")},
        ref="2026-09-01",
    )
    assert forward and forward[0].shares == 10.0


def test_trailing_window_helpers_match_the_estimate():
    ref = date(2026, 9, 1)
    history = DividendHistory(
        "KO", (("2025-08-30", 0.51), ("2025-09-12", 0.51), ("2026-06-12", 0.53)), "USD"
    )
    assert history.trailing(ref) == pytest.approx(1.04)  # the 2025-08-30 one is out
    assert history.trailing_count(ref) == 2


def test_no_history_means_no_estimate_rather_than_a_zero_row():
    book = [tx("2023-01-02", "BRK-B", "buy", 10)]
    assert dv.estimate_payments(book, {}, until="2026-01-01") == []
    assert dv.forward_income(book, {}, ref="2026-01-01") == []


# ------------------------------------------------------------------- unbooked


def _owed(*days, ticker="KO"):
    return [dv.EstimatedPayment(ticker, day, 0.5, 100.0, "USD") for day in days]


def test_a_statement_that_stops_in_july_leaves_august_owed():
    """The tail the import never reached is exactly what the strip shows."""
    book = [
        tx("2026-01-02", "KO", "buy", 100),
        tx("2026-04-01", "KO", "dividend", price=50.0, tid=2),
    ]
    owed = _owed("2026-03-14", "2026-06-13", "2026-09-12")
    assert [p.ex_date for p in dv.unbooked(owed, book)] == ["2026-06-13", "2026-09-12"]


def test_a_receipt_answers_for_the_quarter_it_was_paid_in_and_no_other():
    """A pay date trails its ex-date; it never reaches a quarter ahead or two back."""
    book = [tx("2026-07-01", "KO", "dividend", price=50.0)]
    owed = _owed("2026-01-10", "2026-06-13", "2026-07-03", "2026-09-12")
    # 2026-06-13 is paid on 07-01; 07-03 is inside the early tolerance but the
    # receipt is already spent on the earlier one; 01-10 is too long before.
    assert [p.ex_date for p in dv.unbooked(owed, book)] == [
        "2026-01-10",
        "2026-07-03",
        "2026-09-12",
    ]


def test_a_receipt_answers_for_the_ex_date_just_before_it():
    """The quarter before is inside the window too, and is the real gap."""
    book = [tx("2026-09-30", "AVGO", "dividend", price=2.6)]
    owed = _owed("2026-06-22", "2026-09-21", ticker="AVGO")
    assert [p.ex_date for p in dv.unbooked(owed, book)] == ["2026-06-22"]


def test_one_receipt_never_answers_for_two_payments():
    """A monthly payer that skipped a month stays one row short, not zero."""
    book = [
        tx("2026-02-15", "O", "dividend", price=50.0, tid=1),
        tx("2026-04-15", "O", "dividend", price=50.0, tid=2),
    ]
    owed = _owed("2026-02-01", "2026-03-01", "2026-04-01", ticker="O")
    assert len(dv.unbooked(owed, book)) == 1


def test_another_tickers_receipt_books_nothing():
    book = [tx("2026-07-01", "PEP", "dividend", price=50.0)]
    assert dv.unbooked(_owed("2026-06-13"), book) == _owed("2026-06-13")


def _paid(day, ticker, gross, withheld, ccy="USD"):
    return Transaction(
        date=day, ticker=ticker, action="dividend", quantity=0,
        price=gross, currency=ccy, fee=withheld,
    )


def test_withholding_reads_the_latest_booked_payments_and_skips_zero_fees():
    book = [
        # Five MSFT payments: the oldest at 30% falls out of the last four.
        _paid("2024-03-01", "MSFT", 10.0, 3.0),
        _paid("2024-06-01", "MSFT", 10.0, 1.5),
        _paid("2024-09-01", "MSFT", 10.0, 1.5),
        _paid("2024-12-01", "MSFT", 10.0, 1.5),
        _paid("2025-03-01", "MSFT", 10.0, 1.5),
        # A statement that printed no withholding says nothing about the rate.
        _paid("2025-06-01", "MSFT", 10.0, 0.0),
        _paid("2025-01-10", "SAN.MC", 20.0, 3.8, "EUR"),
    ]
    by_ticker, by_currency = dv.withholding_rates(book)
    assert by_ticker == {"MSFT": pytest.approx(0.15), "SAN.MC": pytest.approx(0.19)}
    assert by_currency["USD"] == pytest.approx(9.0 / 50.0)
    assert by_currency["EUR"] == pytest.approx(0.19)


def test_a_book_with_no_booked_withholding_knows_no_rate():
    book = [_paid("2025-03-01", "MSFT", 10.0, 0.0), tx("2024-01-02", "MSFT", "buy", 5)]
    assert dv.withholding_rates(book) == ({}, {})


# ------------------------------------------------- withholding a statement hid
def net(day, ticker, amount, ccy="USD", tid=99):
    return Transaction(date=day, ticker=ticker, action="dividend", price=amount,
                       currency=ccy, note="revolut", id=tid)


def test_a_us_dividend_booked_net_gets_its_fifteen_percent_back():
    book = [tx("2024-01-02", "KO", "buy", 100)]
    paid = net("2024-04-01", "KO", 40.80)  # 48.00 owed, 15% kept
    [w] = dv.withheld_at_source(book, {"KO": KO}, [paid])
    assert (w.gross, w.withheld, w.rate) == (48.0, 7.2, 0.15)


def test_a_few_cents_of_rounding_still_reads_as_the_treaty_rate():
    book = [tx("2024-01-02", "KO", "buy", 1)]
    [w] = dv.withheld_at_source(book, {"KO": KO}, [net("2024-04-01", "KO", 0.40)])
    assert w.rate == 0.15 and w.gross == 0.47


def test_another_country_keeps_its_own_rate():
    nvo = DividendHistory("NVO", (("2024-03-22", 1.0),), "USD")
    book = [tx("2024-01-02", "NVO", "buy", 100)]
    [w] = dv.withheld_at_source(book, {"NVO": nvo}, [net("2024-04-05", "NVO", 73.0)])
    assert w.rate == 0.27 and w.gross == 100.0 and w.withheld == 27.0


def test_what_history_cannot_vouch_for_is_left_alone():
    book = [tx("2024-01-02", "KO", "buy", 100)]
    baba = DividendHistory("BABA", (("2024-06-13", 1.0),), "USD")
    left = [
        net("2024-04-01", "KO", 47.5),  # ~1%: an ADR fee, no tax
        net("2024-04-01", "KO", 20.0),  # 58%: the book has the shares wrong
        net("2024-09-30", "KO", 40.0),  # no ex-date within the window
        net("2024-04-01", "KO", 40.8, ccy="EUR"),  # another line's currency
        net("2024-07-01", "BABA", 1.0),  # never held
    ]
    assert dv.withheld_at_source(book, {"KO": KO, "BABA": baba}, left) == []


def test_a_row_that_already_carries_its_withholding_is_not_read_again():
    book = [tx("2024-01-02", "KO", "buy", 100)]
    booked = Transaction(date="2024-04-01", ticker="KO", action="dividend",
                         price=48.0, fee=7.2, currency="USD", id=5)
    assert dv.withheld_at_source(book, {"KO": KO}, [booked]) == []


# ------------------------------------------------------------------ calendar

KO_YEAR = DividendHistory(
    "KO",
    (
        ("2025-09-12", 0.51),
        ("2025-12-12", 0.51),
        ("2026-03-13", 0.53),
        ("2026-06-12", 0.53),
    ),
    "USD",
)
SCHEDULE_BOOK = [tx("2023-01-02", "KO", "buy", 100, tid=1)]


def _calendar(declared=None, to_base=HALF):
    forward = dv.forward_income(SCHEDULE_BOOK, {"KO": KO_YEAR}, ref="2026-09-01")
    totals = dv.forward_totals(forward, to_base=to_base, ref="2026-09-01")
    months = dv.forward_calendar(forward, totals, declared, ref="2026-09-01")
    return forward, totals, months


def test_the_calendar_months_add_up_to_the_twelve_month_estimate():
    _, totals, months = _calendar()
    assert sum(m.total for m in months) == pytest.approx(totals["KO"])
    assert sum(m.total for m in months) == pytest.approx(104.0)


def test_each_payment_lands_a_year_on_and_the_empty_months_stay():
    _, _, months = _calendar()
    assert [m.month for m in months] == [
        "2026-09", "2026-10", "2026-11", "2026-12", "2027-01", "2027-02",
        "2027-03", "2027-04", "2027-05", "2027-06",
    ]
    by = {m.month: m for m in months}
    assert by["2026-10"].payers == ()
    assert by["2026-12"].total == pytest.approx(100 * 0.51 * 0.5)
    assert by["2027-06"].total == pytest.approx(100 * 0.53 * 0.5)
    assert all(m.estimated for m in months if m.payers)


def test_a_declared_ex_date_replaces_the_nearest_payment_and_adds_none():
    _, totals, months = _calendar({"KO": "2026-12-18"})
    by = {m.month: m for m in months}
    (payer,) = by["2026-12"].payers
    assert payer.declared and by["2026-12"].estimated is False
    assert by["2027-03"].estimated
    assert sum(m.total for m in months) == pytest.approx(totals["KO"])


def test_a_declared_date_beyond_reach_of_the_schedule_is_ignored():
    # Past the window's end (a year on from the ref), however near a slot.
    _, _, months = _calendar({"KO": "2027-09-20"})
    assert not any(p.declared for m in months for p in m.payers)
    _, _, months = _calendar({"KO": "2026-09-30"})
    assert sum(1 for m in months for p in m.payers if p.declared) == 1


def test_a_name_with_no_rate_is_left_out_not_guessed():
    forward = dv.forward_income(SCHEDULE_BOOK, {"KO": KO_YEAR}, ref="2026-09-01")
    assert dv.forward_calendar(forward, {}, ref="2026-09-01") == []


def test_the_ledger_calendar_repeats_receipts_on_shares_still_held():
    book = SCHEDULE_BOOK + [
        tx("2025-11-20", "KO", "dividend", 0, 40.0, tid=2),
        tx("2026-02-20", "KO", "dividend", 0, 41.0, tid=3),
        tx("2024-02-20", "KO", "dividend", 0, 99.0, tid=4),  # outside the year
        tx("2026-01-05", "OLD", "buy", 5, tid=5),
        tx("2026-01-06", "OLD", "sell", 5, tid=6),
        tx("2026-02-01", "OLD", "dividend", 0, 7.0, tid=7),  # no longer held
    ]
    months = dv.ledger_calendar(book, to_base=SAME, ref="2026-09-01")
    assert [(m.month, m.total) for m in months if m.payers] == [
        ("2026-11", 40.0),
        ("2027-02", 41.0),
    ]
    assert all(p.ticker == "KO" for m in months for p in m.payers)


def test_no_history_for_a_book_that_was_paid_is_a_failed_download_not_no_payers(
    monkeypatch,
):
    from types import SimpleNamespace

    from yfinance.exceptions import YFRateLimitError

    from stocks.loaders import dividends as loader

    buy = tx("2023-01-02", "KO", "buy", 10, tid=1)
    paid = [buy, tx("2024-03-01", "KO", "dividend", 0, 5.0, tid=2)]
    quiet = [buy]
    monkeypatch.setattr(loader, "dividend_histories", lambda tickers: {})
    monkeypatch.setattr("stocks.data.dividends.histories", lambda tickers: {})
    monkeypatch.setattr("stocks.data.fetch.throttle_remaining", lambda: 0)
    for book, raises in ((paid, True), (quiet, False)):
        state = SimpleNamespace(txs=book)
        monkeypatch.setattr(loader, "ledger_state", lambda *a, s=state: s)
        if raises:
            with pytest.raises(YFRateLimitError):
                loader._entitled("db", 0.0, "EUR")
        else:
            assert loader._entitled("db", 0.0, "EUR")[2] == []


def test_shares_held_under_an_isin_or_only_as_an_arrival_are_owed_theirs(monkeypatch):
    """The histories are keyed by symbol; the ledger's raw labels are not."""
    from types import SimpleNamespace

    from stocks.loaders import dividends as loader

    def row(day, ticker, action, quantity, note, tid):
        return Transaction(
            date=day, ticker=ticker, action=action, quantity=quantity,
            price=50.0, currency="USD", note=note, id=tid,
        )

    book = [
        row("2024-01-02", "US1912161007", "buy", 100, "degiro COCA-COLA", 1),
        row("2024-02-01", "US1912161007", "transfer_out", 100, "degiro", 2),
        row("2024-02-20", "KO", "transfer_in", 100, "ibkr snapshot US1912161007", 3),
        row("2024-02-20", "PEP", "transfer_in", 10, "ibkr snapshot US7134481081", 4),
    ]
    monkeypatch.setattr(
        loader, "ledger_state", lambda *a: SimpleNamespace(txs=book)
    )
    monkeypatch.setattr(
        loader, "dividend_histories",
        lambda tickers: {t: DividendHistory(t, KO.payments[:1], "USD") for t in tickers},
    )
    _, _, owed = loader._entitled("db", 0.0, "EUR")
    assert [(p.ticker, p.shares) for p in owed] == [("KO", 100.0), ("PEP", 10.0)]
