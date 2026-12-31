"""A crypto statement's PDF, held to the totals it prints.

"Staking" is a reward on one exchange and coins put to work on another, and
nothing in the word says which. A statement that prints what came in and went
out does. Every figure here is invented.
"""

from __future__ import annotations

import json

import pytest

from stocks.portfolio import autodetect, crypto_map, pdf_table, reconcile, validate
from stocks.portfolio.ledger import Transaction
from tests.minipdf import placed

COLUMNS = (40, 90, 200, 280, 340, 400, 470)
REWARDS = (40, 90, 300, 470)

TRADES = [
    ("ADA", "Compra", "1,000", "0.50€", "500.00€", "5.00€", "3 feb 2025 09:21:06"),
    ("ADA", "Staking", "400", "0.50€", "200.00€", "0.00€", "4 feb 2025 10:00:00"),
    ("DOT", "Compra", "50", "6.00€", "300.00€", "3.00€", "5 abr 2025 11:00:00"),
    ("ADA", "Venta", "90", "0.60€", "54.00€", "0.00€", "6 may 2025 12:00:00"),
    ("DOT", "Venta", "49.5", "7.00€", "346.50€", "0.00€", "7 may 2025 12:00:00"),
]
EARNED = [
    ("ADA", "Recompensa de staking", "2.5", "8 may 2025 12:00:00"),
    ("ADA", "Recompensa de staking", "1.5", "8 may 2025 18:00:00"),
    ("ADA", "Recompensa de staking", "1", "9 ago 2025 12:00:00"),
]
# 990 bought net of the fee, 5 earned, 90 sold, over 100 already held.
ADA = ("100 ADA", "1,005 ADA", "90 ADA", "995 ADA")
DOT = ("0 DOT", "0 DOT", "49.5 DOT", "49.5 DOT")


class _Prices(crypto_map.Valuer):
    def prefetch(self, coins, fiat, since):
        pass

    def coin(self, coin, fiat, day):
        return {"ADA": 0.6, "DOT": 7.0}.get(coin)

    def fiat(self, base, quote, day):
        return 1.0 if base == quote else None


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(crypto_map, "Valuer", _Prices)
    autodetect.forget()


def statement(*, brand="Revolut Digital Assets Europe Ltd", ada=ADA, dot=DOT,
              trades=TRADES, earned=EARNED, swap=False) -> bytes:
    """Two pages: the summary and the trades, then the rewards under four of
    the same columns, with a footer on each."""
    def write(cells, xs, y):
        table = str.maketrans(".,", ",.") if swap else {}
        return [("text", x, y, c.translate(table)) for x, c in zip(xs, cells, strict=True)
                if c]

    one = [("text", 40, 800, "Extracto de cuenta de Crypto"), ("text", 40, 785, brand)]
    y = 760
    for name, figures in (("Cardano", ada), ("Polkadot", dot)):
        opening, closing, spent, received = figures
        coin = opening.split()[1]
        one += write((opening, closing), (200, 400), y)
        one += write((coin, name, spent, received), (40, 90, 280, 340), y - 12)
        y -= 30
    head = ("Símbolo", "Tipo", "Cantidad", "Precio", "Valor", "Comisiones", "Fecha")
    one += write(head, COLUMNS, y)
    for n, row in enumerate(trades, start=1):
        one += write(row, COLUMNS, y - 15 * n)
    one += [("text", 40, 40, "Página 1 de 2")]
    two = write(("Símbolo", "Tipo", "Cantidad", "Fecha"), REWARDS, 800)
    for n, row in enumerate(earned, start=1):
        two += write(row, REWARDS, 800 - 15 * n)
    two += [("text", 40, 40, "Página 2 de 2")]
    return placed([one, two])


def _held(result):
    return {t: round(net, 6)
            for t, (net, _) in reconcile.movements(result.transactions).items()}


def _keys(checked):
    return [i.key for c in checked.checked for i in c.issues]


# ------------------------------------------------------------ Revolut's own


def test_a_revolut_crypto_pdf_reads_like_its_csv_and_adds_up():
    found = autodetect.read("extracto.pdf", statement())
    assert found.platform == "revolut_crypto"
    assert _held(found.result) == {"ADA-EUR": 905.0, "DOT-EUR": 0.0}
    # Put into staking: the same coins, listed and not bought.
    assert [s["type"] for s in found.result.skipped] == ["Staking"]
    # A day's rewards are one buy at market and one income row.
    income = [t for t in found.result.transactions if t.action == "dividend"]
    assert [(t.date, round(t.price, 6)) for t in income] == [
        ("2025-05-08", 2.4), ("2025-08-09", 0.6)]



BEFORE = Transaction(date="2024-12-01", ticker="ADA-EUR", action="buy", quantity=100.0,
                     price=0.4, currency="EUR", fee=0.0, note="")


def test_it_adds_up_only_once_the_book_has_what_the_statement_opens_with():
    result = autodetect.read("extracto.pdf", statement()).result
    alone = validate.validate(result, [], known=set())
    assert (alone.settled, alone.unsettled, alone.earlier) == (None, [], ["ADA-EUR"])
    after = validate.validate(result, [BEFORE], known=set())
    assert (after.settled, after.unsettled, after.earlier) == (True, [], [])


def test_a_refused_sale_is_never_said_to_add_up():
    sold = ("DOT", "Venta", "49.5", "7.00€", "346.50€", "0.00€", "7 ene 2025 12:00:00")
    result = autodetect.read("extracto.pdf", statement(
        trades=[*TRADES[:4], sold])).result
    checked = validate.validate(result, [BEFORE], known=set())
    assert checked.rejected and checked.settled is None


def test_a_reward_with_no_price_is_not_a_misreading(monkeypatch):
    """Yahoo throttled: the rewards are listed for the reader to add, and
    the statement was still read right."""
    monkeypatch.setattr(_Prices, "coin", lambda self, coin, fiat, day: None)
    for data, model in ((statement(), None),
                        (statement(brand="Acme Exchange"), _Model(_map()))):
        result = autodetect.read("extracto.pdf", data, model, "k").result
        assert result.unpriced == {"ADA-EUR": 5.0}
        checked = validate.validate(result, [BEFORE], known=set())
        assert (checked.settled, checked.unsettled) == (None, [])


def test_no_model_is_asked_about_a_revolut_crypto_pdf():
    class Never:
        def complete(self, *a):
            raise AssertionError("the parser reads this file")

    assert autodetect.read("extracto.pdf", statement(), Never(), "k").recognised


def test_the_pdf_in_a_language_that_writes_decimal_commas():
    plain = autodetect.read("a.pdf", statement()).result.transactions
    commas = autodetect.read("b.pdf", statement(swap=True)).result.transactions
    assert commas == plain


def test_the_same_statement_as_csv_adds_nothing():
    pdf = autodetect.read("extracto.pdf", statement()).result
    rows = ["Symbol,Type,Quantity,Price,Value,Fees,Date"]
    rows += [",".join(f'"{c}"' for c in row) for row in TRADES]
    rows += [f'{c},{t},{q},,,,"{d}"' for c, t, q, d in EARNED]
    csv = autodetect.read("extracto.csv", "\n".join(rows).encode()).result
    checked = validate.validate(csv, pdf.transactions, known=set())
    assert len(checked.checked) == len(pdf.transactions)
    assert checked.fresh == []


def test_a_statement_that_does_not_add_up_says_which_coin():
    short = statement(trades=[TRADES[0], *TRADES[2:]], ada=(
        "100 ADA", "1,305 ADA", "90 ADA", "1,295 ADA"))
    checked = validate.validate(
        autodetect.read("extracto.pdf", short).result, [], known=set())
    assert (checked.settled, checked.unsettled) == (False, ["ADA-EUR"])
    assert _keys(checked).count("validate.moved_mismatch") == 1


def test_the_movements_outrank_a_balance_printed_as_nothing():
    """A coin worth 0.00 € was printed as opening at 0, then sold."""
    sold = [("DOT", "Venta", "49.5", "0.00€", "0.10€", "0.00€", "7 may 2025 12:00:00"),
            TRADES[0]]
    found = autodetect.read("extracto.pdf", statement(
        trades=sold, dot=("0 DOT", "0 DOT", "49.5 DOT", "0 DOT")))
    assert found.result.moved["DOT-EUR"] == -49.5


def test_another_companys_pdf_is_not_revoluts():
    found = autodetect.read("extracto.pdf", statement(brand="Acme Exchange"))
    assert found.platform != "revolut_crypto"


def test_a_table_with_its_own_columns_is_not_merged_in():
    def line(*cells):
        return [pdf_table.Cell(c, 50.0 * i, 50.0 * i + 20) for i, c in enumerate(cells)]

    found = pdf_table.table([
        line("Name", "Kind", "Units", "Day"),
        line("ADA", "Buy", "1", "2025-01-02"), line("ADA", "Buy", "2", "2025-01-03"),
        line("Card", "Shop", "Paid", "When"), line("9", "Bakery", "3", "2025-01-04"),
    ])
    assert found is not None
    assert found.grid[0] == ["Name", "Kind", "Units", "Day"] and len(found.grid) == 3


# ------------------------------------------------------------ any exchange's


class _Model:
    """Replies in order, whatever is asked; the last one repeats."""

    classifier_model = default_model = "stub"
    id = "stub"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked: list[str] = []

    def complete(self, api_key, model, system, messages):
        self.asked.append(messages[0]["content"])
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return json.dumps(reply)


def _map(**over):
    return {
        "exchange": "Acme", "layout": "rows", "header_row": 0,
        "columns": {"asset": 0, "type": 1, "quantity": 2, "price": 3, "total": 4,
                    "fee": 5, "date": 6},
        "decimal": ".", "thousands": ",",
        "type_map": {"Compra": "buy", "Venta": "sell", "Staking": "reward",
                     "Recompensa de staking": "reward"},
        "balances": [
            {"asset": "ADA", "opening": "100", "closing": "1,005", "spent": "90",
             "received": "995"},
            {"asset": "DOT", "opening": 0, "closing": 0},
        ],
        **over,
    }


def _read(model, **over):
    data = statement(brand="Acme Exchange", **over)
    found = autodetect.read("acme.pdf", data, model, "k")
    return found.result, validate.validate(found.result, [BEFORE], known=set())


@pytest.mark.parametrize("said", ["reward", "move", "buy"])
def test_a_word_misread_is_put_right_by_the_totals_alone(said):
    # "move" is what a real free model answered.
    model = _Model(_map(type_map={
        "Compra": "buy", "Venta": "sell", "Staking": said,
        "Recompensa de staking": "reward"}))
    result, checked = _read(model)
    assert _held(result) == {"ADA-EUR": 905.0, "DOT-EUR": 0.0}
    assert checked.settled is True
    assert len(model.asked) == 1  # the layout; the totals needed no opinion
    # The first question shows the summary, the header and a row of each type.
    assert "1,005 ADA" in model.asked[0] and "Comisiones" in model.asked[0]
    assert "Recompensa de staking" in model.asked[0]


def test_what_came_in_and_went_out_copied_the_wrong_way_round():
    """Four reads of five by a real free model did."""
    result, checked = _read(_Model(_map(balances=[
        {"asset": "ADA", "opening": "100", "closing": "1,005", "spent": "995",
         "received": "90"}])))
    assert result.moved == {"ADA-EUR": 905.0} and checked.settled is True


@pytest.mark.parametrize("line", [
    {"opening": "100", "closing": "7,777"},  # printed nowhere
    {"opening": "100", "closing": "49.5"},  # another coin's
    {"opening": "100", "closing": "995", "spent": "90", "received": "995"},
    {"spent": "90", "received": "995"},  # which way round, nothing says
])
def test_a_total_the_page_does_not_back_is_no_total(line):
    result, checked = _read(_Model(_map(balances=[{"asset": "ADA", **line}])))
    assert result.moved == {} and checked.settled is None


def _grid(*rows):
    return [["Coin", "Kind", "Amount", "Price", "Total", "Date"], *map(list, rows)]


def _spec(type_map=None, **stated):
    return crypto_map.Spec(
        "acme", "rows", 0,
        {"asset": 0, "type": 1, "quantity": 2, "price": 3, "total": 4, "date": 5},
        type_map=type_map or {}, stated=stated)


# Two words that say nothing, for the same number of coins each: the totals
# alone cannot tell which of them brought the coins in.
TWINS = _grid(
    ("ADA", "Buy", "10", "1€", "10€", "2025-01-02"),
    ("ADA", "Flexi", "5", "", "", "2025-01-03"),
    ("ADA", "Orbit", "5", "", "", "2025-01-04"),
)


def test_the_model_settles_what_the_totals_leave_open():
    model = _Model({"Flexi": "ignore", "Orbit": "reward"})
    spec = crypto_map.settle(TWINS, _spec(ADA=15.0), model, "k")
    assert spec.type_map["Orbit"] == "reward" and spec.type_map["Flexi"] == "ignore"
    # It is told the difference, not just asked again.
    assert "changed by +15" in model.asked[0] and "add up to +10" in model.asked[0]


def test_a_second_opinion_that_does_not_add_up_is_not_taken():
    model = _Model({"Flexi": "reward", "Orbit": "reward"})
    spec = _spec(ADA=15.0)
    assert crypto_map.settle(TWINS, spec, model, "k") == spec
    assert len(model.asked) == crypto_map.MAX_REREADS


def test_a_wrong_total_never_makes_a_sale_of_a_purchase():
    """Every sign turned round adds up to the opposite total exactly."""
    grid = _grid(("ADA", "Buy", "10", "1€", "10€", "2025-01-02"),
                 ("ADA", "Reward", "5", "", "", "2025-01-03"))
    spec = _spec(ADA=-15.0)
    model = _Model({"Buy": "sell", "Reward": "send"})
    assert crypto_map.settle(grid, spec, model, "k") == spec
    assert crypto_map.settle(grid, _spec(ADA=5.0), None) == _spec(ADA=5.0)


def test_with_no_model_an_open_question_stays_open():
    spec = _spec(ADA=15.0)
    assert crypto_map.settle(TWINS, spec) == spec


def test_a_reading_that_adds_up_is_left_alone():
    model = _Model({})
    spec = _spec({"Flexi": "ignore", "Orbit": "reward"}, ADA=15.0)
    assert crypto_map.settle(TWINS, spec, model, "k") == spec
    assert model.asked == []


# ------------------------------------------------------------------ the check


def _tx(action, quantity):
    return Transaction(date="2025-01-02", ticker="ADA-EUR", action=action,
                       quantity=quantity, price=1.0, currency="EUR", fee=0.0, note="")


def test_cents_cut_off_a_fee_are_not_a_gap_but_the_fee_is():
    assert reconcile.gaps([_tx("buy", 1000.05)], {"ADA-EUR": 1000.0}) == {}
    assert reconcile.gaps([_tx("buy", 1000.0)], {"ADA-EUR": 990.0})


def test_a_coin_with_no_row_at_all_is_a_gap():
    assert reconcile.gaps([], {"ADA-EUR": 3.0}) == {"ADA-EUR": (3.0, 0.0)}


@pytest.mark.parametrize("brand", ["Revolut Digital Assets", "Acme Exchange"])
def test_a_reward_priced_again_at_a_moved_close_is_not_counted_twice(
    monkeypatch, brand
):
    """The last day's close still moves between two imports of one file."""
    def read():
        autodetect.forget()
        return autodetect.read("extracto.pdf", statement(brand=brand),
                               _Model(_map()), "k").result

    first = read().transactions
    income = [t for t in first if t.action == "dividend"]
    assert income
    was = _Prices.coin
    monkeypatch.setattr(_Prices, "coin", lambda self, *a: was(self, *a) * 1.03)
    second = read()
    assert [t.price for t in second.transactions if t.action == "dividend"] != [
        t.price for t in income]
    assert validate.validate(second, [BEFORE, *first], known=set()).fresh == []
    # With no such income in the book, it is still news.
    bought = [t for t in first if t.action != "dividend"]
    fresh = validate.validate(read(), [BEFORE, *bought], known=set()).fresh
    assert len(fresh) == len(income)
