"""Column mapping for exports no dedicated parser owns (portfolio/llm_map).

The contract under test is the split that makes this safe: the model names
columns, Python converts rows. So the interesting cases are the conversion
(European decimals, accountancy negatives, date formats, unmapped actions),
the defensive validation of whatever JSON comes back, and the fact that one
call maps a file of any length.
"""

from __future__ import annotations

import io
import json

import pytest

from stocks.portfolio import instruments, llm_map

# A hand-kept Spanish spreadsheet: two preamble rows, semicolons, comma
# decimals, dotted thousands, an action column in Spanish and a trailing
# totals line — none of which any dedicated parser accepts.
ES_CSV = (
    "Extracto de operaciones;;;;;;\n"
    "Cuenta 1234;;;;;;\n"
    "Fecha;Valor;Operación;Títulos;Precio;Divisa;Comisión\n"
    "02/01/2024;AAPL;Compra;10;180,50;USD;1,20\n"
    "05/03/2024;AAPL;Venta;-4;190,00;USD;1,20\n"
    "16/02/2024;MSFT;Dividendo;0;1.234,56;USD;0\n"
    "03/04/2024;SAN;Traspaso;5;4,10;EUR;0\n"
)

# A holdings report: what is held, with no date and nothing that says what
# happened. Read as one before any model is asked.
POSITIONS_CSV = (
    "Resumen de cartera;;\n"
    "Posicion;Cantidad;Valor\n"
    "AAPL;10;1.805,00\n"
    "MSFT;5;2.000,00\n"
)

# A table that says nothing the guess can use: no date, no action, not even a
# quantity to call it holdings. Only the model could read it, and that is the
# case where an outage is still an outage.
UNREADABLE_CSV = (
    "Seguimiento;;\n"
    "Nombre;Objetivo;Nota\n"
    "Apple;200;mirar\n"
    "Microsoft;450;esperar\n"
)

MAPPING = {
    "header_row": 2,
    "columns": {"date": 0, "ticker": 1, "action": 2, "quantity": 3,
                "price": 4, "currency": 5, "fee": 6, "note": None},
    "date_format": "%d/%m/%Y",
    "decimal": ",",
    "thousands": ".",
    "action_map": {"compra": "buy", "venta": "sell", "dividendo": "dividend"},
}


@pytest.fixture(autouse=True)
def clear_symbol_memo():
    """Resolution is memoised process-wide; each test starts with none."""
    instruments._memo.clear()
    yield
    instruments._memo.clear()


@pytest.fixture(autouse=True)
def no_resolve_retry_wait(monkeypatch):
    """The retry's real pause is eight seconds; no test here is about the pause."""
    monkeypatch.setattr(llm_map, "RESOLVE_RETRY_SECONDS", 0)


class _StubProvider:
    classifier_model = "stub-mini"
    default_model = "stub"

    def __init__(self, reply="", boom=False):
        self.reply, self.boom = reply, boom
        self.calls = []

    def complete(self, api_key, model, system, messages):
        self.calls.append((api_key, model, system, messages))
        if self.boom:
            raise RuntimeError("network down")
        return self.reply


# -------------------------------------------------------------- file to grid


def test_read_grid_sniffs_semicolons_and_keeps_preamble():
    grid = llm_map.read_grid("extracto.csv", ES_CSV.encode("utf-8"))
    assert grid[2][:3] == ["Fecha", "Valor", "Operación"]
    assert grid[3][0] == "02/01/2024"


def test_read_grid_drops_blank_lines():
    grid = llm_map.read_grid("x.csv", b"a,b\n\n,\n1,2\n")
    assert grid == [["a", "b"], ["1", "2"]]


def test_read_grid_survives_latin1():
    grid = llm_map.read_grid("x.csv", "Fecha,Valor\n02/01/2024,Telefónica\n"
                             .encode("latin-1"))
    assert grid[1][0] == "02/01/2024"


def test_read_grid_returns_empty_for_an_unreadable_file():
    assert llm_map.read_grid("x.xlsx", b"not really a spreadsheet") == []


def test_sample_is_indexed_and_truncated():
    grid = [["a" * 100, "b"], ["1", "2"]]
    out = llm_map.sample(grid)
    assert out.startswith("row 0: ")
    assert "a" * llm_map.MAX_CELL in out
    assert "a" * (llm_map.MAX_CELL + 1) not in out


# ------------------------------------------------------------ mapping checks


def _grid():
    return llm_map.read_grid("extracto.csv", ES_CSV.encode("utf-8"))


def test_parse_mapping_accepts_a_good_reply():
    raw = '{"header_row": 2, "columns": {"date": 0, "ticker": 1, "action": 2}}'
    out = llm_map.parse_mapping(raw, _grid())
    assert out["header_row"] == 2
    assert out["columns"]["date"] == 0
    assert out["columns"]["quantity"] is None  # absent stays absent


def test_parse_mapping_rejects_a_missing_required_column():
    raw = '{"header_row": 2, "columns": {"date": 0, "ticker": 1}}'
    assert llm_map.parse_mapping(raw, _grid()) is None


def test_parse_mapping_rejects_an_out_of_range_index():
    raw = '{"header_row": 2, "columns": {"date": 0, "ticker": 1, "action": 99}}'
    assert llm_map.parse_mapping(raw, _grid()) is None


def test_parse_mapping_rejects_an_explicit_refusal():
    assert llm_map.parse_mapping('{"columns": null}', _grid()) is None


def test_parse_mapping_rejects_garbage():
    assert llm_map.parse_mapping("sorry, I can't help", _grid()) is None
    assert llm_map.parse_mapping("{not json", _grid()) is None


def test_parse_mapping_drops_unknown_actions():
    raw = ('{"header_row": 2, "columns": {"date": 0, "ticker": 1, "action": 2},'
           ' "action_map": {"Compra": "buy", "Traspaso": "transfer"}}')
    out = llm_map.parse_mapping(raw, _grid())
    assert out["action_map"] == {"compra": "buy"}


def test_parse_mapping_refuses_a_thousands_separator_equal_to_the_decimal():
    """Stripping it would silently eat the decimals off every number."""
    raw = ('{"header_row": 2, "columns": {"date": 0, "ticker": 1, "action": 2},'
           ' "decimal": ",", "thousands": ","}')
    assert llm_map.parse_mapping(raw, _grid())["thousands"] == ""


# ------------------------------------------------------------------ numbers


@pytest.mark.parametrize("text,expected", [
    ("1.234,56", 1234.56),
    ("€ 1.234,56", 1234.56),
    ("-12,50", -12.5),
    ("(12,50)", -12.5),  # accountancy negative
    (" 1 234,00 EUR", 1234.0),  # non-breaking spaces
    ("", None),
    ("n/a", None),
])
def test_number_european(text, expected):
    assert llm_map._number(text, ",", ".") == expected


@pytest.mark.parametrize("text,expected", [
    ("1,234.56", 1234.56),
    ("$1,234.56", 1234.56),
    ("180.50", 180.5),
])
def test_number_us(text, expected):
    assert llm_map._number(text, ".", ",") == expected


def test_number_recovers_undeclared_thousands():
    """'1.234.567' can only be a grouped integer — two separators, no decimals."""
    assert llm_map._number("1.234.567", ".", "") == 1234567.0


# -------------------------------------------------------------------- dates


def test_date_uses_the_mapped_format_first():
    assert llm_map._date("02/01/2024", "%d/%m/%Y") == "2024-01-02"
    assert llm_map._date("02/01/2024", "%m/%d/%Y") == "2024-02-01"


def test_date_falls_back_when_the_mapped_format_is_wrong():
    assert llm_map._date("2024-01-02", "%d/%m/%Y") == "2024-01-02"


def test_date_strips_a_time_part():
    assert llm_map._date("2024-01-02 14:30:15", "%Y-%m-%d") == "2024-01-02"


def test_date_gives_up_rather_than_guessing():
    assert llm_map._date("last tuesday", "%Y-%m-%d") is None
    assert llm_map._date("", "%Y-%m-%d") is None


# ------------------------------------------------------------------ applying


def test_apply_mapping_converts_every_row():
    result = llm_map.apply_mapping(_grid(), MAPPING)
    buy, sell, div = result.transactions

    assert (buy.date, buy.ticker, buy.action) == ("2024-01-02", "AAPL", "buy")
    assert (buy.quantity, buy.price, buy.fee, buy.currency) == (
        10.0, 180.5, 1.2, "USD")
    # exported as a negative quantity; the action already carries the direction
    assert sell.action == "sell" and sell.quantity == 4.0
    assert div.action == "dividend" and div.price == 1234.56


def test_apply_mapping_skips_unmapped_actions_with_a_reason():
    result = llm_map.apply_mapping(_grid(), MAPPING)
    assert [s["type"] for s in result.skipped] == ["Traspaso"]
    assert result.skipped[0]["reason"] == "action not recognised"
    assert result.skipped[0]["row"] == 7  # 1-based, header included


def test_apply_mapping_skips_an_unreadable_date():
    grid = [["Fecha", "Valor", "Operación"], ["mañana", "AAPL", "Compra"]]
    mapping = {**MAPPING, "header_row": 0,
               "columns": {**MAPPING["columns"], "quantity": None,
                           "price": None, "currency": None, "fee": None}}
    result = llm_map.apply_mapping(grid, mapping)
    assert not result.transactions
    assert "unreadable date" in result.skipped[0]["reason"]


def test_apply_mapping_skips_a_row_with_no_symbol():
    grid = [["Fecha", "Valor", "Operación"], ["02/01/2024", "", "Compra"]]
    mapping = {**MAPPING, "header_row": 0,
               "columns": {**MAPPING["columns"], "quantity": None,
                           "price": None, "currency": None, "fee": None}}
    result = llm_map.apply_mapping(grid, mapping)
    assert result.skipped[0]["reason"] == "no symbol"


def test_apply_mapping_skips_a_row_whose_symbol_is_its_currency():
    """The currency column mapped as the symbol — a well-formed misread."""
    grid = [["date", "ticker", "action", "currency"],
            ["2024-01-02", "EUR", "dividend", "EUR"]]
    mapping = {**MAPPING, "header_row": 0,
               "columns": {"date": 0, "ticker": 1, "action": 2, "currency": 3,
                           "quantity": None, "price": None, "fee": None}}
    result = llm_map.apply_mapping(grid, mapping)
    assert not result.transactions
    assert result.skipped[0]["reason"] == "ticker is the currency EUR"


def test_extracted_row_whose_symbol_is_its_currency_is_dropped():
    tx, why = llm_map._transaction_from({
        "date": "2024-12-27", "ticker": "USD", "action": "dividend",
        "price": 1.08, "currency": "USD"})
    assert tx is None and why == "ticker is the currency USD"


def test_the_extracted_label_is_kept_verbatim_for_resolution():
    """_transaction_from copies what the page said; symbols come later."""
    tx, why = llm_map._transaction_from({
        "date": "2024-08-29", "ticker": "PDD Holdings Inc - ADR",
        "action": "buy", "quantity": 22, "price": 94.41, "currency": "USD"})
    assert tx is not None and tx.ticker == "PDD HOLDINGS INC - ADR"


# Fidelity writes the action as a sentence that is unique to every row, so an
# exact-match vocabulary matches nothing below the sampled rows.
SENTENCE_CSV = (
    "Run Date,Action,Symbol,Quantity,Price ($),Fees ($),Amount ($)\n"
    "01/16/2025,YOU BOUGHT PROSHARES ULTRAPRO QQQ (TQQQ) (Cash),TQQQ,"
    "50,78.4200,0.02,-3921.02\n"
    "04/22/2025,DIVIDEND RECEIVED VANGUARD TOTAL STOCK MKT (VTI),VTI,"
    "0,0.0000,0.00,22.15\n"
    "08/07/2025,YOU SOLD PROSHARES ULTRAPRO QQQ (TQQQ) (Cash),TQQQ,"
    "-20,96.3300,0.03,1926.57\n"
    "09/01/2025,ELECTRONIC FUNDS TRANSFER RECEIVED,,0,0.0000,0.00,500.00\n"
)

SENTENCE_MAPPING = {
    "header_row": 0,
    "columns": {"date": 0, "action": 1, "ticker": 2, "quantity": 3,
                "price": 4, "fee": 5, "amount": 6, "currency": None,
                "note": None},
    "date_format": "%m/%d/%Y",
    "decimal": ".",
    "thousands": "",
    "action_map": {"you bought": "buy", "you sold": "sell",
                   "dividend received": "dividend"},
}


def test_an_action_written_as_a_sentence_is_read_by_its_phrase():
    grid = llm_map.read_grid("x.csv", SENTENCE_CSV.encode())
    result = llm_map.apply_mapping(grid, SENTENCE_MAPPING)

    assert [t.action for t in result.transactions] == [
        "buy", "dividend", "sell"]
    buy, div, sell = result.transactions
    assert (buy.quantity, buy.price) == (50.0, 78.42)
    assert div.price == 22.15  # the total column, the per-share cell is 0
    assert sell.quantity == 20.0  # exported negative
    # The cash line names no action of ours and is still reported, not dropped.
    assert result.skipped[0]["reason"] == "action not recognised"


def test_a_phrase_only_counts_as_a_whole_word():
    """"buy" inside "buyback" is not a buy."""
    grid = [["date", "action", "ticker"], ["2025-01-02", "Buyback offer", "X"]]
    mapping = {**SENTENCE_MAPPING, "action_map": {"buy": "buy"},
               "columns": {"date": 0, "action": 1, "ticker": 2,
                           "quantity": None, "price": None, "amount": None,
                           "fee": None, "currency": None, "note": None},
               "date_format": "%Y-%m-%d"}
    result = llm_map.apply_mapping(grid, mapping)
    assert not result.transactions
    assert result.skipped[0]["reason"] == "action not recognised"


def test_the_longest_phrase_wins():
    """A broker that spells out both keeps its own distinction."""
    grid = [["date", "action", "ticker"],
            ["2025-01-02", "Sell to close position", "X"]]
    mapping = {**SENTENCE_MAPPING,
               "action_map": {"sell": "sell", "sell to close": "fee"},
               "columns": {"date": 0, "action": 1, "ticker": 2,
                           "quantity": None, "price": None, "amount": None,
                           "fee": None, "currency": None, "note": None},
               "date_format": "%Y-%m-%d"}
    assert llm_map.apply_mapping(grid, mapping).transactions[0].action == "fee"


def test_a_canonical_verb_inside_a_sentence_is_the_last_resort():
    """A row type the sample never showed the model still reads."""
    grid = [["date", "action", "ticker"],
            ["2025-01-02", "Stock split 10:1 applied", "X"]]
    mapping = {**SENTENCE_MAPPING, "action_map": {"you bought": "buy"},
               "columns": {"date": 0, "action": 1, "ticker": 2,
                           "quantity": None, "price": None, "amount": None,
                           "fee": None, "currency": None, "note": None},
               "date_format": "%Y-%m-%d"}
    assert llm_map.apply_mapping(grid, mapping).transactions[0].action == "split"


# A file that prints both a per-share price and a row total — the shape that
# makes one "price" column index unable to serve every row: the dividend's
# value is in the total column and its per-share cell is zero.
TOTALS_CSV = (
    "Date,Type,Symbol,Units,Unit Price,Fees,Amount\n"
    "12/03/2025,Open Position,NVDA,30,151.00,1.50,-4530.00\n"
    "01/03/2026,Dividend,MSFT,0,0.00,0.00,6.64\n"
    "01/09/2026,Fee,MSFT,0,0.00,0.00,-2.50\n"
)

TOTALS_MAPPING = {
    "header_row": 0,
    "columns": {"date": 0, "action": 1, "ticker": 2, "quantity": 3,
                "price": 4, "amount": 6, "fee": 5, "currency": None,
                "note": None},
    "date_format": "%m/%d/%Y",
    "decimal": ".",
    "thousands": "",
    "action_map": {"open position": "buy", "dividend": "dividend",
                   "fee": "fee"},
}


def test_a_dividend_takes_its_value_from_the_total_column():
    """The per-share cell is 0 on a dividend row; the total is the amount."""
    grid = llm_map.read_grid("x.csv", TOTALS_CSV.encode())
    buy, div, fee = llm_map.apply_mapping(grid, TOTALS_MAPPING).transactions

    assert div.price == 6.64
    assert fee.price == 2.50  # a fee row prints its value in the same column
    # The trade keeps its own per-share price; the total is not divided in.
    assert buy.price == 151.00


def test_a_trade_with_no_unit_price_divides_the_total():
    """Some exports carry only a total — better a derived price than zero."""
    csv = ("Date,Type,Symbol,Units,Amount\n"
           "12/03/2025,Buy,NVDA,30,-4530.00\n")
    grid = llm_map.read_grid("x.csv", csv.encode())
    mapping = {**TOTALS_MAPPING, "action_map": {"buy": "buy"},
               "columns": {"date": 0, "action": 1, "ticker": 2, "quantity": 3,
                           "amount": 4, "price": None, "fee": None,
                           "currency": None, "note": None}}
    assert llm_map.apply_mapping(grid, mapping).transactions[0].price == 151.0


def test_a_total_never_overrides_a_price_the_file_stated():
    grid = llm_map.read_grid("x.csv", TOTALS_CSV.encode())
    mapping = {**TOTALS_MAPPING,
               "columns": {**TOTALS_MAPPING["columns"], "amount": 6}}
    buy = llm_map.apply_mapping(grid, mapping).transactions[0]
    assert buy.price == 151.00 and buy.quantity == 30.0


def test_a_mapping_without_an_amount_column_still_applies():
    """Every stored mapping predates the amount column; none may break."""
    legacy = {**MAPPING}
    legacy["columns"] = {k: v for k, v in MAPPING["columns"].items()
                         if k != "amount"}
    assert len(llm_map.apply_mapping(_grid(), legacy).transactions) == 3


def test_apply_mapping_accepts_an_already_canonical_action():
    """A file that already says "buy" needs no action_map entry."""
    grid = [["date", "ticker", "action"], ["2024-01-02", "AAPL", "BUY"]]
    mapping = {**MAPPING, "header_row": 0, "action_map": {},
               "columns": {**MAPPING["columns"], "quantity": None,
                           "price": None, "currency": None, "fee": None}}
    assert llm_map.apply_mapping(grid, mapping).transactions[0].action == "buy"


# ------------------------------------------------------------ pdf extraction
# A PDF has no regular grid to map, so the model extracts the values itself.
# _pdf_batches is monkeypatched throughout: pdfplumber's text extraction is
# not what these tests are about (same approach as test_revolut_pdf).


POSITIONS_PAGE = """Posiciones, EUR
Instrumento | Cantidad | PreciodeApertura | PrecioActual | Valordemercado
InModeLtd(ISIN:
USD | 112 | 18,15890 | 14,85000 | 1.428,82
IL0011595993)
"""

TRADES_PAGE = """Operaciones ejecutadas
Fecha | Valor | Tipo | Titulos | Precio
02/01/2024 | AAPL | Compra | 10 | 180,50
"""


def _extraction(kind, transactions=()):
    return json.dumps({"kind": kind, "transactions": list(transactions)})


def _batches(monkeypatch, pages):
    monkeypatch.setattr(llm_map, "_pdf_batches", lambda data: list(pages))


def test_a_portfolio_report_is_reported_as_positions(monkeypatch):
    """The user's real case: holdings with no dated movements. Nothing to
    import is the right answer — but it must not read as 'unreadable'."""
    _batches(monkeypatch, [POSITIONS_PAGE])
    found = llm_map.extract("Portfolio.pdf", b"%PDF",
                            _StubProvider(_extraction("positions")), "k")

    assert found.kind == llm_map.KIND_POSITIONS
    assert not found.result.transactions


def test_extracted_trades_become_transactions(monkeypatch):
    _batches(monkeypatch, [TRADES_PAGE])
    provider = _StubProvider(_extraction("trades", [{
        "date": "2024-01-02", "ticker": "aapl", "action": "Buy",
        "quantity": 10, "price": 180.5, "currency": "usd", "fee": 1.2,
        "note": "primera compra",
    }]))
    found = llm_map.extract("statement.pdf", b"%PDF", provider, "k")

    tx, = found.result.transactions
    assert found.kind == llm_map.KIND_TRADES
    assert (tx.date, tx.ticker, tx.action) == ("2024-01-02", "AAPL", "buy")
    assert (tx.quantity, tx.price, tx.fee, tx.currency) == (10.0, 180.5, 1.2, "USD")


ISIN_PAGE = """Extracto de valores
Fecha | Valor | ISIN | Operación | Títulos | Precio
08/01/2024 | BBVA | ES0113211835 | Compra | 300 | 8,912
09/01/2024 | Microsoft | US5949181045 | Compra | 2 | 370,00
10/01/2024 | Apple | — | Compra | 1 | 185,00
"""


def test_a_pdf_row_with_no_currency_takes_its_isins(monkeypatch):
    """Prod 2026-11-18: a Spanish bank's PDF printed BBVA beside its ISIN and
    no currency; the model named BBVA and nothing else, and it went in as
    dollars. The ISIN on its line says euros; a stated currency still wins,
    and a line with no ISIN keeps the default."""
    _batches(monkeypatch, [ISIN_PAGE])
    provider = _StubProvider(_extraction("trades", [
        {"date": "2024-01-08", "ticker": "BBVA", "action": "buy",
         "quantity": 300, "price": 8.912},
        {"date": "2024-01-09", "ticker": "Microsoft", "action": "buy",
         "quantity": 2, "price": 370},
        {"date": "2024-01-10", "ticker": "Apple", "action": "buy",
         "quantity": 1, "price": 185},
        {"date": "2024-01-08", "ticker": "BBVA", "action": "buy",
         "quantity": 1, "price": 9, "currency": "usd"},
    ]))
    found = llm_map.extract("extracto.pdf", b"%PDF", provider, "k")

    # The fourth row's USD is printed nowhere on the page: a guess, so the
    # ISIN beside BBVA wins over it too.
    assert [tx.currency for tx in found.result.transactions] == [
        "EUR", "USD", "USD", "EUR"]


def test_a_currency_the_page_prints_is_kept_over_the_isin(monkeypatch):
    _batches(monkeypatch, [ISIN_PAGE + "Divisa: USD\n"])
    provider = _StubProvider(_extraction("trades", [
        {"date": "2024-01-08", "ticker": "BBVA", "action": "buy",
         "quantity": 300, "price": 8.912, "currency": "USD"},
    ]))
    found = llm_map.extract("extracto.pdf", b"%PDF", provider, "k")

    assert [tx.currency for tx in found.result.transactions] == ["USD"]


def test_printed_reads_codes_and_signs():
    assert llm_map._printed("usd", "Price 12.00 USD")
    assert llm_map._printed("USD", "Price $12.00")
    assert llm_map._printed("EUR", "8,91 €")
    assert not llm_map._printed("USD", "8,91 | ES0113211835")
    assert not llm_map._printed("USD", "USDT 5")  # inside a longer word
    assert not llm_map._printed("", "USD")


def test_listed_currency_reads_the_isin_on_the_rows_line():
    assert llm_map._listed_currency("ES0113211835", "") == "EUR"
    assert llm_map._listed_currency("bbva", ISIN_PAGE) == "EUR"
    assert llm_map._listed_currency("Apple", ISIN_PAGE) == ""
    # Two lines naming it with ISINs of different countries: no answer.
    assert llm_map._listed_currency("X", "X | ES0113211835\nX | US5949181045") == ""
    # A ticker inside a longer word is not that ticker.
    assert llm_map._listed_currency("BBV", ISIN_PAGE) == ""


def test_the_resolution_call_is_retried_once(monkeypatch):
    """It lands right behind the extraction calls, into a per-minute limit."""
    _batches(monkeypatch, [TRADES_PAGE])
    monkeypatch.setattr(llm_map, "RESOLVE_RETRY_SECONDS", 0)
    replies = iter([
        _extraction("trades", [{"date": "2024-01-02", "ticker": "Tesla Inc.",
                                "action": "buy", "quantity": 1, "price": 10}]),
        RuntimeError("429 rate limited"),
        '{"TESLA INC.": "TSLA"}',
    ])

    class _RateLimitedOnce(_StubProvider):
        def complete(self, api_key, model, system, messages):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

    found = llm_map.extract("statement.pdf", b"%PDF", _RateLimitedOnce(), "k")
    assert found.result.transactions[0].ticker == "TSLA"


def test_labels_become_tickers_in_one_extra_call(monkeypatch):
    """Names are resolved by the model, once, after the read. The ISIN is
    not its to name: the row keeps it for the registry to place."""
    _batches(monkeypatch, [TRADES_PAGE])
    replies = iter([
        _extraction("trades", [
            {"date": "2024-11-13", "ticker": "LVMH Moet Hennessy Louis Vuitton",
             "action": "buy", "quantity": 5, "price": 575, "currency": "EUR"},
            {"date": "2024-12-05", "ticker": "IL0011595993",
             "action": "buy", "quantity": 112, "price": 18.16},
            {"date": "2024-12-05", "ticker": "LVMH Moet Hennessy Louis Vuitton",
             "action": "sell", "quantity": 5, "price": 629.9, "currency": "EUR"},
        ]),
        '{"LVMH MOET HENNESSY LOUIS VUITTON": "MC.PA", "IL0011595993": "AMT"}',
    ])

    class _Sequence(_StubProvider):
        def complete(self, api_key, model, system, messages):
            self.calls.append(messages)
            return next(replies)

    provider = _Sequence()
    found = llm_map.extract("statement.pdf", b"%PDF", provider, "k")

    assert [tx.ticker for tx in found.result.transactions] == [
        "MC.PA", "IL0011595993", "MC.PA"]
    assert len(provider.calls) == 2  # one read, one resolution for three rows
    assert "IL0011595993" not in provider.calls[1][0]["content"]


def test_an_unresolved_label_keeps_its_name_for_the_preview(monkeypatch):
    """Nothing is guessed: the row reaches validation named as printed."""
    _batches(monkeypatch, [TRADES_PAGE])
    replies = iter([
        _extraction("trades", [{"date": "2024-01-02", "ticker": "Banco Fictício SA",
                                "action": "buy", "quantity": 1, "price": 10}]),
        '{"BANCO FICTÍCIO SA": null}',
    ])

    class _Sequence(_StubProvider):
        def complete(self, api_key, model, system, messages):
            return next(replies)

    found = llm_map.extract("statement.pdf", b"%PDF", _Sequence(), "k")
    assert found.result.transactions[0].ticker == "BANCO FICTÍCIO SA"


def test_a_dead_provider_leaves_the_labels_alone(monkeypatch):
    """The read succeeded; only resolution failed. Keep what was read."""
    _batches(monkeypatch, [TRADES_PAGE])
    monkeypatch.setattr(llm_map, "RESOLVE_RETRY_SECONDS", 0)
    replies = iter([_extraction("trades", [{"date": "2024-01-02",
                                            "ticker": "Tesla Inc.",
                                            "action": "buy", "quantity": 1,
                                            "price": 10}])])

    class _DiesOnResolution(_StubProvider):
        def complete(self, api_key, model, system, messages):
            try:
                return next(replies)
            except StopIteration:
                raise RuntimeError("network down") from None

    provider = _DiesOnResolution()
    found = llm_map.extract("statement.pdf", b"%PDF", provider, "k")
    assert found.result.transactions[0].ticker == "TESLA INC."
    # and the preview says why, instead of blaming the statement
    assert "symbols could not be looked up" in found.result.skipped[0]["reason"]


def test_one_page_of_trades_outweighs_pages_of_holdings(monkeypatch):
    """A statement that opens with a valuation summary is still a statement."""
    _batches(monkeypatch, [POSITIONS_PAGE, TRADES_PAGE])
    replies = iter([_extraction("positions"),
                    _extraction("trades", [{"date": "2024-01-02",
                                            "ticker": "AAPL", "action": "buy",
                                            "quantity": 1, "price": 10}])])

    class _Sequence(_StubProvider):
        def complete(self, api_key, model, system, messages):
            self.calls.append(messages)
            return next(replies)

    found = llm_map.extract("mixed.pdf", b"%PDF", _Sequence(), "k")
    assert found.kind == llm_map.KIND_TRADES
    assert len(found.result.transactions) == 1


def test_each_page_block_is_its_own_call(monkeypatch):
    _batches(monkeypatch, [TRADES_PAGE] * 3)
    provider = _StubProvider(_extraction("trades"))
    llm_map.extract("long.pdf", b"%PDF", provider, "k")
    assert len(provider.calls) == 3


def test_a_block_the_model_chokes_on_costs_only_that_block(monkeypatch):
    _batches(monkeypatch, [TRADES_PAGE, TRADES_PAGE])
    replies = iter([RuntimeError("rate limited"),
                    _extraction("trades", [{"date": "2024-01-02",
                                            "ticker": "AAPL", "action": "buy",
                                            "quantity": 1, "price": 10}])])

    class _Flaky(_StubProvider):
        def complete(self, api_key, model, system, messages):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

    found = llm_map.extract("flaky.pdf", b"%PDF", _Flaky(), "k")
    assert len(found.result.transactions) == 1
    assert any(s["type"] == "batch" for s in found.result.skipped)


def test_a_document_past_the_call_limit_says_so(monkeypatch):
    """Bounded coverage must be reported, never silently truncated."""
    _batches(monkeypatch, [TRADES_PAGE] * (llm_map.MAX_PDF_CALLS + 2))
    provider = _StubProvider(_extraction("trades"))
    found = llm_map.extract("huge.pdf", b"%PDF", provider, "k")

    assert len(provider.calls) == llm_map.MAX_PDF_CALLS
    assert "2 more page block(s) not read" in found.result.skipped[-1]["reason"]


@pytest.mark.parametrize("record,why", [
    ({"date": "2024-01-02", "ticker": "AAPL", "action": "transfer"},
     "unknown action"),
    ({"date": "whenever", "ticker": "AAPL", "action": "buy"}, "unreadable date"),
    ({"date": "2024-01-02", "ticker": "", "action": "buy"}, "no symbol"),
    ("not even a dict", "not a record"),
])
def test_a_bad_extracted_record_is_dropped_with_a_reason(record, why, monkeypatch):
    """Whatever the model returns is re-checked before it can reach a ledger."""
    _batches(monkeypatch, [TRADES_PAGE])
    found = llm_map.extract("x.pdf", b"%PDF",
                            _StubProvider(_extraction("trades", [record])), "k")
    assert not found.result.transactions
    assert why in found.result.skipped[0]["reason"]


def test_extracted_numbers_are_coerced_not_trusted(monkeypatch):
    """A sell exported negative, and a price the model returned as a string."""
    _batches(monkeypatch, [TRADES_PAGE])
    found = llm_map.extract("x.pdf", b"%PDF", _StubProvider(_extraction(
        "trades", [{"date": "2024-01-02", "ticker": "AAPL", "action": "sell",
                    "quantity": -4, "price": "190.0", "fee": None}])), "k")
    tx, = found.result.transactions
    assert (tx.quantity, tx.price, tx.fee) == (4.0, 190.0, 0.0)


def test_a_dead_provider_is_not_reported_as_an_unreadable_file(monkeypatch):
    """"The assistant is down" and "your export makes no sense" need different
    answers — the second sends the user off to fix a file that is fine."""
    _batches(monkeypatch, [TRADES_PAGE, TRADES_PAGE])
    found = llm_map.extract("x.pdf", b"%PDF", _StubProvider(boom=True), "k")
    assert found.unavailable is True
    assert not found.result.transactions


def test_one_block_failing_is_not_an_outage(monkeypatch):
    _batches(monkeypatch, [TRADES_PAGE, TRADES_PAGE])
    replies = iter([RuntimeError("rate limited"), _extraction("trades")])

    class _Flaky(_StubProvider):
        def complete(self, api_key, model, system, messages):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

    assert llm_map.extract("x.pdf", b"%PDF", _Flaky(), "k").unavailable is False


def test_a_dead_provider_on_the_spreadsheet_path_too():
    """Only when the file defeats the model *and* the header/content guess."""
    found = llm_map.extract("seguimiento.csv", UNREADABLE_CSV.encode(),
                            _StubProvider(boom=True), "k")
    assert found.unavailable is True
    assert "assistant is down" in found.result.skipped[0]["reason"]


def test_a_dead_provider_still_imports_a_readable_file():
    # The columns are named in the file; nothing about reading them needs a
    # model, so an outage must not be the end of the import.
    found = llm_map.extract("extracto.csv", ES_CSV.encode(),
                            _StubProvider(boom=True), "k")
    assert found.unavailable is False
    assert [tx.ticker for tx in found.result.transactions] == ["AAPL", "AAPL",
                                                               "MSFT"]


def test_a_refused_mapping_is_not_an_outage():
    found = llm_map.extract("seguimiento.csv", UNREADABLE_CSV.encode(),
                            _StubProvider('{"columns": null}'), "k")
    assert found.unavailable is False


def test_parse_extraction_survives_junk():
    assert llm_map.parse_extraction("sorry!") == ([], llm_map.KIND_NONE)
    assert llm_map.parse_extraction("{bad json") == ([], llm_map.KIND_NONE)
    assert llm_map.parse_extraction('{"kind": "wat"}') == ([], llm_map.KIND_NONE)


def test_a_pdf_with_no_text_is_reported(monkeypatch):
    _batches(monkeypatch, [])
    found = llm_map.extract("scan.pdf", b"%PDF", _StubProvider(""), "k")
    assert "no text could be read" in found.result.skipped[0]["reason"]


# ------------------------------------------------------------ free text


# Prod 2026-12-10: a reader pasted one sale copied out of a broker's app.
PASTED_SALE = (
    "09 dic\n2026\nOperar\n"
    "Sell trade KYG6683N1034 NU HLDGS CL.A DL-,000066, quantity:\n"
    "45.53734\n541,35 € 8.629,76 €"
)


def test_a_pasted_operation_is_read_as_text():
    """No header, one column: no table route can read it, the model reads the
    lines. The printed total becomes a per-share price, in Python."""
    provider = _StubProvider(_extraction("trades", [
        {"date": "2026-12-09", "ticker": "KYG6683N1034", "action": "sell",
         "quantity": 45.53734, "amount": "541,35", "currency": "EUR"},
    ]))
    found = llm_map.extract("pasted.csv", PASTED_SALE.encode(), provider, "k")

    tx, = found.result.transactions
    assert (tx.date, tx.action, tx.quantity, tx.currency) == (
        "2026-12-09", "sell", 45.53734, "EUR")
    assert tx.price == pytest.approx(541.35 / 45.53734)
    assert found.kind == llm_map.KIND_TRADES
    assert "Sell trade" in provider.calls[0][3][0]["content"]


def test_a_total_never_becomes_the_price_of_anything_but_a_trade():
    tx, why = llm_map._transaction_from(
        {"date": "2026-01-02", "ticker": "AAPL", "action": "dividend",
         "quantity": 0, "amount": 12})
    assert tx is not None and tx.price == 0
    tx, _ = llm_map._transaction_from(
        {"date": "2026-01-02", "ticker": "AAPL", "action": "buy",
         "quantity": 2, "price": 10, "amount": 999})
    assert tx.price == 10  # a printed price is never overridden


def test_text_the_model_finds_nothing_in_keeps_the_table_reason():
    found = llm_map.extract("pasted.csv", PASTED_SALE.encode(),
                            _StubProvider(_extraction("none")), "k")
    assert not found.result.transactions
    assert "could not be matched" in found.result.skipped[0]["reason"]


def test_a_spreadsheet_container_is_never_read_as_text():
    assert llm_map._as_text(b"PK\x03\x04junk", _StubProvider(""), "k") is None


# --------------------------------------------------------------- end to end


def _reply(mapping: dict) -> str:
    return f"Here you go:\n```json\n{json.dumps(mapping)}\n```"


def test_parse_maps_once_however_long_the_file_is():
    rows = "".join(
        f"0{d % 9 + 1}/01/2024;AAPL;Compra;1;100,00;USD;0\n" for d in range(500)
    )
    data = (ES_CSV.rsplit("\n", 5)[0] + "\n" + rows).encode("utf-8")
    provider = _StubProvider(_reply(MAPPING))

    result = llm_map.parse("big.csv", data, provider, "key")

    assert len(result.transactions) == 500
    # Two calls whatever the length: one maps the columns from a sample, one
    # resolves the file's distinct labels. Neither grows with the row count.
    assert len(provider.calls) == 2
    _, model, _, messages = provider.calls[0]
    assert model == "stub-mini"
    assert messages[0]["content"].count("row ") <= llm_map.SAMPLE_ROWS


def test_parse_reports_an_unreadable_file_instead_of_raising():
    result = llm_map.parse("notes.pdf", b"", _StubProvider(_reply(MAPPING)))
    assert not result.transactions
    assert "no text could be read" in result.skipped[0]["reason"]


def test_parse_reports_an_unreadable_spreadsheet():
    result = llm_map.parse("book.xlsx", b"nonsense", _StubProvider(_reply(MAPPING)))
    assert not result.transactions
    assert "no table" in result.skipped[0]["reason"]


def test_parse_reports_a_refused_mapping():
    result = llm_map.parse("seguimiento.csv", UNREADABLE_CSV.encode(),
                           _StubProvider('{"columns": null}'))
    assert not result.transactions
    assert "columns could not be matched" in result.skipped[0]["reason"]


def test_parse_survives_a_dead_provider():
    result = llm_map.parse("seguimiento.csv", UNREADABLE_CSV.encode(),
                           _StubProvider(boom=True))
    assert not result.transactions and result.skipped


def test_parse_reads_a_real_xlsx(tmp_path):
    """openpyxl is already a dependency (ClickTrade); the Excel path must use it."""
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    for row in [["Extracto"], ["Fecha", "Valor", "Operación", "Títulos",
                               "Precio", "Divisa", "Comisión"],
                ["02/01/2024", "AAPL", "Compra", "10", "180,50", "USD", "1,20"]]:
        sheet.append(row)
    buf = io.BytesIO()
    book.save(buf)

    mapping = {**MAPPING, "header_row": 1}
    result = llm_map.parse("libro.xlsx", buf.getvalue(),
                           _StubProvider(_reply(mapping)))
    assert len(result.transactions) == 1
    assert result.transactions[0].price == 180.5


# ------------------------------------------- mapping the file with no model
#
# The model call is an optimisation, not a dependency: the columns of a CSV
# are named in the CSV. These cover the path that reads them without asking
# anyone, which is what runs when the free chain is rate-limited.

CRYPTO_CSV = (
    "Symbol,Type,Quantity,Price,Value,Fees,Date\n"
    'SOL,Compra,5.144921,194.37€,"1,000.00€",9.90€,3 feb 2025 09:21:06\n'
    'BTC,Compra,0.00955534,"73,257.41€",700.00€,6.93€,21 nov 2025 12:11:14\n'
    'ETH,Venta,1.03718945,"1,928.29€","2,000.00€",19.80€,2 feb 2026 09:55:05\n'
    "SOL,Recompensa de staking,0.001771,,,,6 feb 2025 13:38:21\n"
)

# The same rows with the headers replaced by nothing anyone could look up.
OPAQUE_CSV = (
    "c1,c2,c3,c4,c5\n"
    "0001,3 feb 2025 09:21:06,AAPL,Compra,10\n"
    "0002,17 feb 2025 09:08:18,AAPL,Compra,4\n"
    "0003,23 abr 2025 04:22:04,MSFT,Venta,2\n"
)


def test_the_columns_are_mapped_without_asking_anyone():
    mapping = llm_map.guess_mapping(llm_map.read_grid("x.csv", ES_CSV.encode()))
    assert mapping["header_row"] == 2
    assert mapping["columns"]["date"] == 0
    assert mapping["columns"]["ticker"] == 1
    assert mapping["columns"]["action"] == 2
    assert (mapping["decimal"], mapping["thousands"]) == (",", ".")


def test_unnamed_columns_are_found_by_what_is_in_them():
    mapping = llm_map.guess_mapping(llm_map.read_grid("x.csv", OPAQUE_CSV.encode()))
    # Nothing in the header row says anything; the cells do.
    assert mapping["columns"]["date"] == 1
    assert mapping["columns"]["action"] == 3
    assert mapping["columns"]["ticker"] == 2
    result = llm_map.apply_mapping(
        llm_map.read_grid("x.csv", OPAQUE_CSV.encode()), mapping)
    assert [(tx.date, tx.ticker, tx.action) for tx in result.transactions] == [
        ("2025-02-03", "AAPL", "buy"),
        ("2025-02-17", "AAPL", "buy"),
        ("2025-04-23", "MSFT", "sell"),
    ]


def test_a_file_of_coins_imports_as_pairs_not_as_shares():
    """SOL is Emeren Group on NYSE; a coin left bare prices as that company."""
    grid = llm_map.read_grid("wallet.csv", CRYPTO_CSV.encode())
    result = llm_map.apply_mapping(grid, llm_map.guess_mapping(grid))
    assert [tx.ticker for tx in result.transactions] == [
        "SOL-EUR", "BTC-EUR", "ETH-EUR"]
    assert result.skipped[0]["type"] == "Recompensa de staking"


def test_a_share_statement_is_never_read_as_coins():
    shares = (
        "Fecha;Valor;Operación;Títulos;Precio;Divisa\n"
        "02/01/2024;SOL;Compra;10;3,20;USD\n"
        "05/03/2024;AAPL;Venta;4;190,00;USD\n"
    )
    grid = llm_map.read_grid("x.csv", shares.encode())
    result = llm_map.apply_mapping(grid, llm_map.guess_mapping(grid))
    assert [tx.ticker for tx in result.transactions] == ["SOL", "AAPL"]


def test_the_model_saying_crypto_is_enough_on_its_own():
    # Coins nobody curated a name for, so the symbols cannot vote: the
    # mapping's own asset_class is what pairs them.
    csv = ("Symbol,Type,Quantity,Price,Value,Fees,Date\n"
           'CHILLGUY,Compra,"9,302.54766102",0.05€,500.00€,4.94€,8 may 2025 22:31:12\n'
           'MOODENG,Compra,"2,079.44607002",0.24€,500.00€,4.94€,12 may 2025 11:48:56\n')
    grid = llm_map.read_grid("wallet.csv", csv.encode())
    mapping = llm_map.guess_mapping(grid)
    assert [tx.ticker for tx in llm_map.apply_mapping(grid, mapping).transactions] \
        == ["CHILLGUY", "MOODENG"]
    mapping["asset_class"] = "crypto"
    assert [tx.ticker for tx in llm_map.apply_mapping(grid, mapping).transactions] \
        == ["CHILLGUY-EUR", "MOODENG-EUR"]


def test_a_dated_cell_with_a_time_in_it_is_still_a_date():
    """The old reader split on the first space and kept "3"."""
    assert llm_map._date("3 feb 2025 09:21:06", "") == "2025-02-03"
    assert llm_map._date("2025-03-04T09:12:00.000Z", "%Y-%m-%d") == "2025-03-04"


def test_an_action_the_sample_never_showed_the_model_still_maps():
    # The model only ever sees the first rows; "Venta" first appears deep in
    # the file, so its absence from action_map must not drop the row.
    grid = llm_map.read_grid("x.csv", ES_CSV.encode())
    mapping = dict(MAPPING, action_map={"compra": "buy"})
    result = llm_map.apply_mapping(grid, mapping)
    assert [tx.action for tx in result.transactions] == ["buy", "sell", "dividend"]


def test_a_holdings_csv_is_positions_before_any_model_is_asked():
    provider = _StubProvider(boom=True)
    found = llm_map.extract("posiciones.csv", POSITIONS_CSV.encode(), provider, "k")
    assert found.kind == llm_map.KIND_POSITIONS
    assert not found.result.transactions and not found.unavailable
    assert provider.calls == []
    assert llm_map.preset_read("posiciones.csv", POSITIONS_CSV.encode()).kind \
        == llm_map.KIND_POSITIONS


def test_a_holdings_snapshot_hands_back_each_line_held():
    found = llm_map.preset_read("posiciones.csv", POSITIONS_CSV.encode())
    assert [(h["ticker"], h["quantity"], h["cost"]) for h in found.holdings] == [
        ("AAPL", 10.0, None), ("MSFT", 5.0, None),
    ]


def holdings(text: str) -> list[tuple]:
    rows = llm_map.holdings_rows(llm_map.read_grid("x.csv", text.encode()))
    return [(h["ticker"], h["isin"], h["quantity"], h["currency"], h["cost"])
            for h in rows]


def test_only_a_column_that_says_average_or_cost_is_the_price_paid():
    # "Valor" names the position's worth here, and "Precio" is today's quote:
    # neither is what was paid, and the symbols are found by their cells.
    assert holdings(
        "Posicion;Cantidad;Precio;Precio medio;Valor\n"
        "AAPL;10;180,50;150,25;1.805,00\n"
    ) == [("AAPL", "", 10.0, "", 150.25)]
    assert holdings(
        "Valor;ISIN;Cantidad;Coste total;Divisa\n"
        "Apple;US0378331005;10;1500;usd\n"
    ) == [("US0378331005", "US0378331005", 10.0, "USD", 150.0)]


def test_the_symbol_beside_the_isin_is_the_ticker():
    assert holdings(
        "Symbol,ISIN,Quantity,Average price,Currency\n"
        "AAPL,US0378331005,10,150.5,USD\n"
        "VWCE,IE00BK5BQT80,3,,EUR\n"
        "CASH,,0,,EUR\n"
    ) == [("AAPL", "US0378331005", 10.0, "USD", 150.5),
          ("VWCE", "IE00BK5BQT80", 3.0, "EUR", None)]


def test_a_dated_or_typed_column_is_never_a_holdings_snapshot():
    # A trades file is still a trades file when its date column's header is
    # one the table never listed: the cells give it away.
    assert not llm_map.holdings_only(llm_map.read_grid("x.csv", ES_CSV.encode()))
    undated_header = (
        "Cuando;Valor;Cantidad;Precio\n"
        "02/01/2024;AAPL;10;180,50\n"
        "05/03/2024;MSFT;4;190,00\n"
    )
    assert not llm_map.holdings_only(
        llm_map.read_grid("x.csv", undated_header.encode()))
    assert not llm_map.holdings_only(
        llm_map.read_grid("x.csv", UNREADABLE_CSV.encode()))


# ------------------------------------------- an unknown export, no model at all
# An account with no key and no free chain still has its file read: the column
# guess stands in for the model, and every line is a trade or a stated reason.


def guessed(text: str, encoding: str = "utf-8") -> list[tuple]:
    found = llm_map.extract("banco.csv", text.encode(encoding), None)
    return [(t.date, t.ticker, t.action, t.quantity, t.price, t.currency)
            for t in found.result.transactions]


def test_a_title_line_above_the_header_is_not_taken_for_it():
    assert guessed(
        "Mis operaciones\n\n"
        "Fecha;Operación;Valor;Títulos;Precio\n"
        "02/01/2024;Compra;AAPL;10;180,50\n"
        "05/03/2024;Venta;AAPL;4;190,00\n"
    ) == [("2024-01-02", "AAPL", "buy", 10.0, 180.5, "USD"),
          ("2024-03-05", "AAPL", "sell", 4.0, 190.0, "USD")]


def test_the_isin_outranks_a_name_column_and_says_the_currency():
    # "LVMH" is a name that reads like a ticker; the ISIN names the line, and
    # with no currency anywhere in the file its country is the best guess.
    assert guessed(
        "Fecha;Valor;ISIN;Titulos;Precio\n"
        "02/01/2024;Telefonica;ES0178430E18;100;3,80\n"
        "05/03/2024;LVMH;FR0000121014;2;800,00\n"
    ) == [("2024-01-02", "ES0178430E18", "buy", 100.0, 3.8, "EUR"),
          ("2024-03-05", "FR0000121014", "buy", 2.0, 800.0, "EUR")]


def test_a_debit_and_a_credit_column_say_the_direction_and_the_total():
    assert guessed(
        "Fecha;Concepto;Valor;Cantidad;Cargo;Abono;Divisa\n"
        "02/01/2024;Compra acciones;SAN;100;380,00;;EUR\n"
        "05/03/2024;Venta acciones;SAN;100;;420,00;EUR\n"
    ) == [("2024-01-02", "SAN", "buy", 100.0, 3.8, "EUR"),
          ("2024-03-05", "SAN", "sell", 100.0, 4.2, "EUR")]


def test_a_price_in_pence_is_booked_in_pounds():
    assert guessed(
        "Trade Date,EPIC,Buy/Sell,Quantity,Price (p),Currency\n"
        "04/03/2024,LLOY,B,2000,45.12,GBX\n"
        "27/09/2024,LLOY,S,2000,59.30,GBX\n"
    ) == [("2024-03-04", "LLOY", "buy", 2000.0, 0.4512, "GBP"),
          ("2024-09-27", "LLOY", "sell", 2000.0, 0.593, "GBP")]


def test_with_no_action_column_the_sign_of_the_quantity_decides():
    assert guessed(
        "Date,Symbol,Quantity,Price,Currency\n"
        "2024-01-02,AAPL,10,180.5,USD\n"
        "2024-03-05,AAPL,-4,190,USD\n"
    ) == [("2024-01-02", "AAPL", "buy", 10.0, 180.5, "USD"),
          ("2024-03-05", "AAPL", "sell", 4.0, 190.0, "USD")]


def test_a_spreadsheet_serial_is_read_as_its_day():
    assert [row[0] for row in guessed(
        "Fecha,Ticker,Operacion,Cantidad,Precio\n"
        "45293,AAPL,compra,10,180.5\n"
        "45356,MSFT,compra,4,400\n"
    )] == ["2024-01-02", "2024-03-05"]


def test_a_line_written_as_a_sentence_is_a_trade():
    assert guessed(
        "Fecha,Detalle\n"
        "2024-01-02,Bought 10 AAPL @ 180.50 USD\n"
        "2024-03-05,Sold 4 shares of MSFT at 400 USD\n"
    ) == [("2024-01-02", "AAPL", "buy", 10.0, 180.5, "USD"),
          ("2024-03-05", "MSFT", "sell", 4.0, 400.0, "USD")]


def test_one_unambiguous_date_settles_the_order_of_the_others():
    # 03/04 alone could be either; 25/04 cannot be month first.
    assert [row[0] for row in guessed(
        "Date,Ticker,Action,Qty,Price,Currency\n"
        "03/04/2024,AAPL,Buy,10,170,USD\n"
        "25/04/2024,AAPL,Sell,5,169,USD\n"
    )] == ["2024-04-03", "2024-04-25"]


def test_a_bank_page_saved_as_xls_is_read_as_the_table_it_is():
    page = ("<html><body><table>"
            "<tr><td>Fecha</td><td>Operación</td><td>Valor</td>"
            "<td>Títulos</td><td>Precio</td><td>Divisa</td></tr>"
            "<tr><td>02/01/2024</td><td>Compra</td><td>SAN</td>"
            "<td>100</td><td>3,80</td><td>EUR</td></tr>"
            "</table></body></html>")
    found = llm_map.extract("movimientos.xls", page.encode(), None)
    assert [(t.ticker, t.quantity, t.price, t.currency)
            for t in found.result.transactions] == [("SAN", 100.0, 3.8, "EUR")]


def test_bytes_that_are_no_table_are_answered_not_raised():
    found = llm_map.extract("x.csv", b"\x00\x01\x02 nothing \xff", None)
    assert found.result.transactions == []


def test_a_models_mapping_gets_what_only_the_cells_tell(monkeypatch):
    # The model maps the columns but is never asked about pence, debit and
    # credit columns or a missing action: those come from the guess.
    text = ("Fecha;Valor;Cantidad;Precio (p);Cargo;Abono\n"
            "04/03/2024;LLOY;2000;45,12;902,40;\n"
            "27/09/2024;LLOY;2000;59,30;;1186,00\n")
    def model(provider, api_key, grid):
        return llm_map._mapping_from({
            "header_row": 0, "decimal": ",", "thousands": ".",
            "date_format": "%d/%m/%Y", "action_map": {},
            "columns": {"date": 0, "ticker": 1, "action": None, "quantity": 2,
                        "price": 3, "amount": 4, "currency": None, "fee": None,
                        "note": None},
        }, grid)

    monkeypatch.setattr(llm_map, "map_columns", model)
    monkeypatch.setattr(llm_map, "_resolve_symbols", lambda *a, **k: None)
    found = llm_map.extract("x.csv", text.encode(), object())
    assert [(t.action, t.price) for t in found.result.transactions] == [
        ("buy", 0.4512), ("sell", 0.593)]


@pytest.mark.parametrize("fixture", ["biff8_movimientos.xls", "ods_movimientos.ods"])
def test_a_legacy_or_open_workbook_is_read_through_calamine(fixture):
    # BIFF8 .xls (xlwt) is what older Spanish banks still send; .ods (odfpy)
    # is LibreOffice's own. openpyxl opens neither.
    from pathlib import Path

    data = (Path(__file__).parent / "fixtures" / "imports" / fixture).read_bytes()
    found = llm_map.extract(fixture, data, None)
    assert [(t.date, t.ticker, t.action, t.quantity, t.price, t.currency)
            for t in found.result.transactions] == [
        ("2024-01-02", "SAN", "buy", 100.0, 3.8, "EUR"),
        ("2024-03-05", "SAN", "sell", 40.0, 4.2, "EUR"),
    ]


def _zip(entries: dict[str, str]) -> bytes:
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return out.getvalue()


@pytest.mark.parametrize("name,data,why", [
    ("x.xlsx", llm_map._OLE2 + b"\0" * 64 + "EncryptedPackage".encode("utf-16-le"),
     "locked"),
    ("x.pdf", b"%PDF-1.4\n/Encrypt 5 0 R\n%%EOF", "locked"),
    ("x.pdf", b"%PDF-1.4\n%%EOF", "scanned"),
    ("x.ods", _zip({"mimetype": "application/vnd.oasis.opendocument.spreadsheet",
                    "content.xml": "<x/>"}), "odf"),  # broken: a real one reads
    ("x.numbers", _zip({"Index/Document.iwa": ""}), "numbers"),
    ("x.csv", b"Fecha;Valor\n", ""),
])
def test_a_file_that_cannot_be_read_says_why(name, data, why):
    assert llm_map.unreadable(name, data) == why
    found = llm_map.extract(name, data, None)
    assert found.result.transactions == []
    if why:
        assert found.result.skipped[0]["reason"] == llm_map._UNREADABLE_REASON[why]


def test_a_model_that_files_the_action_as_a_note_still_reads_the_sales(monkeypatch):
    # "Transaktion" holds Kauf/Verkauf/Dividende; a model that calls it the
    # note and maps no action must not book every line as a buy.
    text = ("Datum;ISIN;Transaktion;Stück;Kurs;Währung\n"
            "15.03.2024;DE0007164600;Kauf;12;178,50;EUR\n"
            "03.12.2024;DE0007164600;Verkauf;5;230,05;EUR\n")

    def model(provider, api_key, grid):
        return llm_map._mapping_from({
            "header_row": 0, "decimal": ",", "thousands": ".",
            "date_format": "%d.%m.%Y", "action_map": {},
            "columns": {"date": 0, "ticker": 1, "action": None, "quantity": 3,
                        "price": 4, "amount": None, "currency": 5, "fee": None,
                        "note": 2},
        }, grid)

    monkeypatch.setattr(llm_map, "map_columns", model)
    monkeypatch.setattr(llm_map, "_resolve_symbols", lambda *a, **k: None)
    found = llm_map.extract("x.csv", text.encode(), object())
    assert [t.action for t in found.result.transactions] == ["buy", "sell"]


def test_a_buys_only_file_no_guess_reads_keeps_the_models_mapping(monkeypatch):
    # Headers in no language the guess knows, no action column at all: the
    # model's reply (action null) is the only reader, so it must stand.
    text = ("Tarikh;Kod;Bilangan;Harga\n"
            "15/03/2024;AAPL;10;170.50\n"
            "02/05/2024;MSFT;4;402.10\n")
    reply = json.dumps({
        "header_row": 0, "decimal": ".", "thousands": "", "date_format": "%d/%m/%Y",
        "action_map": {}, "columns": {"date": 0, "ticker": 1, "action": None,
                                      "quantity": 2, "price": 3, "amount": None,
                                      "currency": None, "fee": None, "note": None},
    })
    grid = llm_map.read_grid("x.csv", text.encode())
    assert llm_map.guess_mapping(grid) is None
    monkeypatch.setattr(llm_map, "_resolve_symbols", lambda *a, **k: None)
    found = llm_map.extract("x.csv", text.encode(), _StubProvider(reply), "k")
    assert [(t.ticker, t.action, t.quantity) for t in found.result.transactions] == [
        ("AAPL", "buy", 10), ("MSFT", "buy", 4)]


def test_a_workbook_whose_rows_were_rejected_is_not_called_unopenable():
    assert llm_map.unreadable_in([{"row": 2, "type": "trade", "reason": "x"}]) == ""
    assert llm_map.unreadable_in([{"row": 0, "type": "file", "reason":
                                   llm_map._UNREADABLE_REASON["locked"]}]) == "locked"


def test_an_isin_the_mapping_left_out_still_names_the_currency():
    # A model that took the name as the symbol and left "Code ISIN" unmapped:
    # the file names no currency, and the ISIN in the row beats dollars.
    text = ("Date\tLibellé\tCode ISIN\tSens\tQuantité\tCours\n"
            "12/02/2024\tLVMH\tFR0000121014\tAchat\t2\t812,30\n")
    grid = llm_map.read_grid("x.csv", text.encode())
    mapping = llm_map._mapping_from({
        "header_row": 0, "decimal": ",", "thousands": " ", "date_format": "%d/%m/%Y",
        "action_map": {"Achat": "buy"},
        "columns": {"date": 0, "ticker": 1, "action": 3, "quantity": 4, "price": 5,
                    "amount": None, "currency": None, "fee": None, "note": None},
    }, grid)
    found = llm_map.apply_mapping(grid, mapping)
    assert [(t.ticker, t.currency) for t in found.transactions] == [("LVMH", "EUR")]


@pytest.mark.parametrize("printed, plain", [
    ("541,35 €", 541.35), ("1.234,56", 1234.56), ("1,234.56", 1234.56),
    ("1,234", 1234.0), ("0,25", 0.25), ("45.53734", 45.53734), ("$12", 12.0),
])
def test_a_figure_is_read_the_way_it_is_printed(printed, plain):
    tx, _ = llm_map._transaction_from(
        {"date": "2026-01-02", "ticker": "AAPL", "action": "buy",
         "quantity": 1, "price": printed})
    assert tx.price == pytest.approx(plain)


# ---------------------------------------------------- holdings report as a PDF
# Prod 2026-12-16: a bank's wealth-tax certificate of nine funds read as zero
# rows. A box was drawn round the two figures' columns only, with no rule
# between the lines, so the table finder handed back one row of stacked
# numbers and the funds' names were never read; and a page of positions was
# answered with an empty list. Names, tax ids and figures below are made up.

FUNDS = [
    ("FONDO ALFA RV FI", "V00000001", "12,345678", "9,876543", "121,93"),
    ("FONDO BETA RF FI", "V00000002", "20,500000", "11,250000", "230,63"),
    ("FONDO GAMMA RF CP FI", "V00000003", "7,125000", "5,500000", "39,19"),
]


def _certificate(rules_between_lines: bool = False, boxed_head: bool = False) -> bytes:
    from tests.minipdf import placed

    items = [("text", 40, 800, "Impuesto sobre el Patrimonio"),
             ("text", 40, 780, "Fondo y NIF"), ("text", 250, 780, "Participaciones"),
             ("text", 340, 780, "Valor liquidativo"), ("text", 440, 780, "Valor total")]
    y = 760
    for name, nif, qty, nav, total in FUNDS:
        items += [("text", 40, y, name), ("text", 180, y, nif), ("text", 260, y, qty),
                  ("text", 350, y, nav), ("text", 450, y, total)]
        if rules_between_lines:
            items.append(("line", 245, y - 4, 435, y - 4))
        y -= 14
    items += [("text", 40, y - 10, "TOTAL 391,75"),
              ("text", 40, 100, "Calle Falsa 1   08000 BARCELONA")]
    top, bottom = 792, y + 10
    items += [("line", 245, top, 435, top), ("line", 245, bottom, 435, bottom),
              ("line", 245, bottom, 245, top), ("line", 435, bottom, 435, top),
              ("line", 335, bottom, 335, top), ("line", 245, 775, 435, 775)]
    if boxed_head:
        # The certificate's own header box, ruled cell by cell, at the foot.
        items += [("text", 305, 60, "Ejercicio"), ("text", 385, 60, "Hoja"),
                  ("text", 305, 46, "2025"), ("text", 385, 46, "1/1"),
                  ("line", 300, 72, 440, 72), ("line", 300, 56, 440, 56),
                  ("line", 300, 42, 440, 42), ("line", 300, 42, 300, 72),
                  ("line", 380, 42, 380, 72), ("line", 440, 42, 440, 72)]
    return placed([items])


def test_a_box_round_the_figures_alone_does_not_lose_the_names():
    data = _certificate()
    grid = llm_map.read_grid("certificado.pdf", data)
    text, = llm_map._pdf_batches(data)

    for name, nif, qty, nav, total in FUNDS:
        assert [name, nif, qty, nav, total] in grid
        assert f"{name} | {nif} | {qty} | {nav} | {total}" in text


def test_a_ruled_box_beside_the_stacked_one_does_not_hide_the_funds():
    """The model's text drops the page's tables once one of them stacked:
    a header box ruled cell by cell must not leave the funds unread."""
    text, = llm_map._pdf_batches(_certificate(boxed_head=True))

    for name, nif, qty, nav, total in FUNDS:
        assert f"{name} | {nif} | {qty} | {nav} | {total}" in text


def test_a_table_ruled_line_by_line_is_still_read_as_its_table():
    grid = llm_map.read_grid("certificado.pdf", _certificate(rules_between_lines=True))

    assert ["Participaciones", "Valor liquidativo"] in grid
    assert [FUNDS[0][2], FUNDS[0][3]] in grid
    assert not any("FONDO ALFA RV FI" in cell for row in grid for cell in row), \
        "a real ruled table still wins over word positions"


class _Replies(_StubProvider):
    """One reply per call, in order: the extraction, then any lookup."""

    def __init__(self, *replies):
        super().__init__()
        self.replies = list(replies)

    def complete(self, api_key, model, system, messages):
        self.calls.append((api_key, model, system, messages))
        return self.replies.pop(0) if self.replies else "{}"


def _positions(holdings):
    return json.dumps({"kind": "positions", "transactions": [],
                       "holdings": list(holdings)})


def test_a_page_of_positions_lists_what_is_held(monkeypatch):
    _batches(monkeypatch, ["page one", "page two"])
    provider = _Replies(
        _positions([
            {"ticker": "IE00B4L5Y983", "name": "iShares Core MSCI World",
             "quantity": "12,5", "price": "98,10", "currency": "eur"},
            # The fund's tax id copied as its code: the name is what reads.
            {"ticker": "V00000001", "name": "FONDO ALFA RV FI",
             "quantity": 12.345678, "price": 9.876543},
            {"name": "TOTAL", "quantity": None, "price": 837.52},
        ]),
        _positions([{"ticker": "AAPL", "name": "Apple", "quantity": 3,
                     "currency": "dollars"}]),
        json.dumps({"FONDO ALFA RV FI": None}),
    )
    found = llm_map.extract("cartera.pdf", b"%PDF", provider, "k")

    assert found.kind == llm_map.KIND_POSITIONS
    assert not found.result.transactions
    assert [(h["row"], h["ticker"], h["isin"], h["quantity"], h["currency"])
            for h in found.holdings] == [
        (1, "IE00B4L5Y983", "IE00B4L5Y983", 12.5, "EUR"),
        (2, "FONDO ALFA RV FI", "", 12.345678, ""),
        (3, "AAPL", "", 3.0, ""),
    ]
    assert all(h["cost"] is None for h in found.holdings), \
        "a report's price is today's, never what was paid"


def test_a_name_the_model_places_is_held_under_its_ticker(monkeypatch):
    _batches(monkeypatch, ["page one"])
    provider = _Replies(
        _positions([{"name": "Zebra Technologies Corp", "quantity": 4}]),
        json.dumps({"Zebra Technologies Corp": "ZBRA"}),
    )
    monkeypatch.setattr(instruments, "_memo", {})
    found = llm_map.extract("cartera.pdf", b"%PDF", provider, "k")

    assert [h["ticker"] for h in found.holdings] == ["ZBRA"]


def test_a_statements_summary_of_positions_is_not_a_second_list(monkeypatch):
    _batches(monkeypatch, [TRADES_PAGE, POSITIONS_PAGE])
    provider = _Replies(
        _extraction("trades", [{"date": "2024-01-02", "ticker": "AAPL",
                                "action": "buy", "quantity": 10, "price": 180.5}]),
        _positions([{"ticker": "AAPL", "quantity": 10}]),
    )
    found = llm_map.extract("statement.pdf", b"%PDF", provider, "k")

    assert found.kind == llm_map.KIND_TRADES
    assert len(found.result.transactions) == 1
    assert found.holdings == ()


def test_a_pasted_list_of_positions_is_a_list_of_positions():
    """Pasted text goes through the same reading: holdings, not 'nothing'."""
    provider = _Replies(_positions([{"ticker": "AAPL", "quantity": 3}]))
    found = llm_map._as_text(b"Apple 3 acciones\nvalor 690 USD", provider, "k")

    assert found is not None
    assert found.kind == llm_map.KIND_POSITIONS
    assert [(h["ticker"], h["quantity"]) for h in found.holdings] == [("AAPL", 3.0)]


def test_a_fund_named_in_words_is_placed_by_its_printed_price(monkeypatch):
    """The certificate's funds go to `named_funds` with the price and the day
    the page printed; what it places becomes the line's ticker, and the
    printed figures go no further than that."""
    from stocks.data import named_funds

    asked = []

    def place(lines):
        asked.extend(lines)
        return {"FONDO ALFA RV FI": "0P0000TEST.F"}

    monkeypatch.setattr(named_funds, "resolve", place)
    monkeypatch.setattr(instruments, "_memo", {})
    _batches(monkeypatch, ["page one"])
    provider = _Replies(
        json.dumps({"kind": "positions", "transactions": [],
                    "valued_on": "2025-12-31",
                    "holdings": [
                        {"ticker": "V00000001", "name": "FONDO ALFA RV FI",
                         "quantity": "12,345678", "price": "9,876543"},
                        {"name": "FONDO BETA RF FI", "quantity": 3, "price": 6.25},
                        {"ticker": "AAPL", "quantity": 2, "price": 190}]}),
        json.dumps({"FONDO ALFA RV FI": None, "FONDO BETA RF FI": None}),
    )
    found = llm_map.extract("certificado.pdf", b"%PDF", provider, "k")

    assert [(line.name, line.price, line.day) for line in asked] == [
        ("FONDO ALFA RV FI", 9.876543, "2025-12-31"),
        ("FONDO BETA RF FI", 6.25, "2025-12-31"),
    ], "only the lines named in words, each with its own price and the day"
    assert [h["ticker"] for h in found.holdings] == [
        "0P0000TEST.F", "FONDO BETA RF FI", "AAPL"]
    assert [h.get("name") for h in found.holdings] == [
        "FONDO ALFA RV FI", None, None], "the printed name stays beside its match"
    assert all(set(h) <= {"row", "ticker", "isin", "name", "quantity", "currency",
                          "cost"} for h in found.holdings)


@pytest.mark.parametrize("mapped", ["Currency (Total)", "Currency (Price / share)"])
def test_each_money_column_is_read_in_the_currency_its_header_names(mapped):
    """Whichever of the two currency columns the model picked, a dollar price
    is not booked as euros, nor a euro payout as dollars."""
    header = ["Action", "When", "Ticker", "No. of shares", "Price / share",
              "Currency (Price / share)", "Total", "Currency (Total)",
              "Fee", "Currency (Fee)"]
    grid = [
        header,
        ["Buy", "2026-10-01", "AAPL", "2", "150.00", "USD", "273.00", "EUR",
         "0.27", "EUR"],
        ["Sell", "2026-10-05", "BA", "10", "1800.00", "GBX", "209.30", "EUR", "", ""],
        ["Dividend", "2026-10-06", "AAPL", "2", "0.25", "USD", "0.39", "EUR", "", ""],
        ["Buy", "2026-10-07", "MSFT", "2", "", "", "800.00", "EUR", "1.00", "EUR"],
    ]
    at = header.index
    mapping = {
        **MAPPING, "header_row": 0, "date_format": "%Y-%m-%d",
        "decimal": ".", "thousands": "",
        "columns": {"date": at("When"), "ticker": at("Ticker"), "action": 0,
                    "quantity": at("No. of shares"), "price": at("Price / share"),
                    "amount": at("Total"), "currency": at(mapped),
                    "fee": at("Fee"), "note": None},
        "action_map": {"buy": "buy", "sell": "sell", "dividend": "dividend"},
    }
    got = [(t.ticker, t.price, t.currency, t.fee)
           for t in llm_map.apply_mapping(grid, mapping).transactions]
    assert got == [("AAPL", 150.0, "USD", 0.0), ("BA", 18.0, "GBP", 0.0),
                   ("AAPL", 0.39, "EUR", 0.0), ("MSFT", 400.0, "EUR", 1.0)]


def test_degiros_portfolio_report_is_read_by_its_isins_not_its_currencies():
    assert holdings(
        "Producto,Symbol/ISIN,Cantidad,Precio de cierre,Valor local,,Valor en EUR\n"
        'APPLE INC,US0378331005,10,"234,40",USD,"2344,00","2100,00"\n'
        'ISHARES CORE MSCI WORLD,IE00B4L5Y983,20,"98,00",EUR,"1960,00","1960,00"\n'
    ) == [
        ("US0378331005", "", 10.0, "USD", None),
        ("IE00B4L5Y983", "", 20.0, "EUR", None),
    ]


def _spanish(rows: str) -> list:
    text = "Fecha;Simbolo;Tipo;Cantidad;Precio;Divisa\n" + rows
    return llm_map.extract("operaciones.csv", text.encode(), None).result.transactions


def test_a_thousand_shares_do_not_vote_for_the_american_format():
    """ "1.000" shares at "4,5": the count matched both shapes, tied the vote,
    and the tie read the file as American: one share at no price."""
    got = _spanish(
        "03/04/2024;SAN;Compra;1.000;4,5;EUR\n"
        "13/06/2024;SAN;Compra;2.000;5,5;EUR\n"
        "15/06/2024;SAN;Venta;1.500;7,5;EUR\n"
    )
    assert [(t.action, t.quantity, t.price) for t in got] == [
        ("buy", 1000.0, 4.5), ("buy", 2000.0, 5.5), ("sell", 1500.0, 7.5),
    ]


def test_the_american_mirror_reads_the_same_way():
    text = (
        "Date,Symbol,Type,Quantity,Price,Currency\n"
        '2024-04-03,KO,Buy,"1,000",4.5,USD\n'
        '2024-06-13,KO,Sell,"2,500",5.25,USD\n'
    )
    got = llm_map.extract("trades.csv", text.encode(), None).result.transactions
    assert [(t.quantity, t.price) for t in got] == [(1000.0, 4.5), (2500.0, 5.25)]


def test_a_separator_that_repeats_can_only_be_grouping():
    got = _spanish(
        "03/04/2024;SAN;Compra;1.250.000;4;EUR\n"
        "13/06/2024;SAN;Venta;1.000.000;5;EUR\n"
    )
    assert [t.quantity for t in got] == [1_250_000.0, 1_000_000.0]


def test_a_price_to_three_places_is_still_a_decimal_when_nothing_says_otherwise():
    """Only "4,125"-shaped cells in the file: the comma is the decimal, as it
    was before such a cell stopped voting against surer ones."""
    got = _spanish(
        "03/04/2024;SAN;Compra;10;4,125;EUR\n"
        "13/06/2024;SAN;Venta;10;5,250;EUR\n"
    )
    assert [(t.quantity, t.price) for t in got] == [(10.0, 4.125), (10.0, 5.25)]
