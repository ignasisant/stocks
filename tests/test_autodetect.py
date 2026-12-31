"""Picking a parser for an uploaded statement with nothing but its filename.

The Import page asks the user which broker it is; chat can't. What matters
here is that a file a dedicated parser owns never reaches the LLM fallback
(and never reaches the wrong parser), and that everything else does reach it.
"""

from __future__ import annotations

import json

from stocks.portfolio import autodetect

LEDGER_CSV = (
    "date,ticker,action,quantity,price,currency,fee,note\n"
    "2025-01-02,AAPL,buy,10,180.5,USD,1.0,first lot\n"
)

T212_CSV = (
    "Action,Time,ISIN,Ticker,Name,No. of shares,Price / share,"
    "Currency (Price / share),Exchange rate,Total,Currency (Total),"
    "Withholding tax,Currency (Withholding tax),Notes,ID\n"
    "Market buy,2024-01-03 14:30:15,US0378331005,AAPL,Apple Inc,"
    "10.0000000,125.00,USD,1.0854,1151.65,EUR,,,,EOF1\n"
)

# Semicolons, Spanish headers, comma decimals: no registered parser owns it.
UNKNOWN_CSV = (
    "Fecha;Valor;Operación;Títulos;Precio\n"
    "02/01/2024;AAPL;Compra;10;180,50\n"
)

MAPPING = {
    "header_row": 0,
    "columns": {"date": 0, "ticker": 1, "action": 2, "quantity": 3, "price": 4},
    "date_format": "%d/%m/%Y", "decimal": ",", "thousands": ".",
    "action_map": {"Compra": "buy"},
}


class _StubProvider:
    classifier_model = "stub-mini"
    default_model = "stub"

    def __init__(self, mapping=MAPPING):
        self.mapping = mapping
        self.calls = []

    def complete(self, api_key, model, system, messages):
        self.calls.append(messages)
        return json.dumps(self.mapping)


def test_a_known_broker_export_never_reaches_the_model():
    provider = _StubProvider()
    found = autodetect.detect("t212.csv", T212_CSV.encode(), provider)

    assert found.platform == "trading212" and found.label == "Trading 212"
    assert found.recognised and len(found.result.transactions) == 1
    assert provider.calls == []  # no call made, no tokens spent


def test_ledger_format_lands_on_the_generic_parser():
    found = autodetect.detect("ledger.csv", LEDGER_CSV.encode(), _StubProvider())
    assert found.platform == "generic"
    assert found.result.transactions[0].ticker == "AAPL"


def test_an_unrecognised_file_falls_through_to_column_mapping():
    provider = _StubProvider()
    found = autodetect.detect("extracto.csv", UNKNOWN_CSV.encode(), provider)

    assert found.platform == autodetect.LLM_KEY
    assert len(provider.calls) == 2  # columns mapped, then symbols resolved
    tx = found.result.transactions[0]
    assert (tx.date, tx.ticker, tx.action, tx.price) == (
        "2024-01-02", "AAPL", "buy", 180.5)


def test_without_a_provider_an_unknown_file_is_reported_not_guessed():
    found = autodetect.detect("extracto.csv", UNKNOWN_CSV.encode())
    assert not found.recognised
    assert found.result.skipped[0]["reason"] == "no parser recognised this file"


def test_extension_gates_which_parsers_are_tried():
    """A .xlsx must not be handed to the CSV-only parsers as decoded bytes."""
    provider = _StubProvider()
    found = autodetect.detect("book.xlsx", b"PK\x03\x04 not a real book", provider)
    assert found.platform == autodetect.LLM_KEY
    assert not found.recognised  # unreadable, but reported rather than raised


def _workbook(text: str) -> bytes:
    import io

    import openpyxl

    book = openpyxl.Workbook()
    for line in text.strip().splitlines():
        book.active.append(line.split(";"))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_a_workbook_named_csv_is_read_as_the_workbook_it_is():
    """A Revolut .xlsx arrived named .csv (2026-11-11): the CSV reader choked
    on the zip, under the broker the reader picked and under none."""
    book = _workbook(UNKNOWN_CSV)
    for prefer in (None, "generic", "revolut"):
        found = autodetect.read("extracto.csv", book, _StubProvider(), "k",
                                prefer=prefer)
        assert found.platform == autodetect.LLM_KEY, prefer
        tx = found.result.transactions[0]
        assert (tx.date, tx.ticker, tx.action, tx.price) == (
            "2024-01-02", "AAPL", "buy", 180.5), prefer


REVOLUT_SHEET = (
    "Date;Ticker;Type;Quantity;Price per share;Total Amount;Currency;FX Rate\n"
    "2025-03-04T09:30:00.123456Z;;CASH TOP-UP;;;USD 100;USD;1.0800\n"
    "2025-03-04T09:30:01Z;KO;BUY - MARKET;1.5;USD 60;USD 90;USD;1.0800\n"
    "2025-04-01T10:00:00Z;KO;DIVIDEND;;;USD 0.73;USD;1.0900\n"
)


def test_a_revolut_workbook_is_read_by_the_revolut_parser():
    """Revolut's statement as .xlsx (2026-12-14) went to column mapping, which
    skipped the top-ups as unknown actions and asked for the broker; the
    stock parser reads it exactly, every line accounted for, no model call."""
    provider = _StubProvider()
    for prefer in (None, "revolut"):
        found = autodetect.read("trading-account-statement.xlsx",
                                _workbook(REVOLUT_SHEET), provider, "k",
                                prefer=prefer)
        assert found.platform == "revolut", prefer
        assert [(t.ticker, t.action) for t in found.result.transactions] == [
            ("KO", "buy"), ("KO", "dividend")], prefer
        assert [s["type"] for s in found.result.skipped] == ["CASH TOP-UP"]
    assert provider.calls == []


def test_a_foreign_workbook_is_not_claimed_by_revolut():
    provider = _StubProvider()
    found = autodetect.detect("extracto.xlsx", _workbook(UNKNOWN_CSV), provider)
    assert found.platform == autodetect.LLM_KEY


def test_a_csv_keeps_its_name():
    assert autodetect._true_name("t212.csv", T212_CSV.encode()) == "t212.csv"
    assert autodetect._true_name("a.pdf", b"%PDF-1.7") == "a.pdf"
    assert autodetect._true_name("a.xlsm", b"PK\x03\x04") == "a.xlsm"
    assert autodetect._true_name("statement", b"%PDF-1.7") == "statement.pdf"


def test_a_parser_that_raises_is_treated_as_declining():
    """One broken parser must not take the whole cascade down with it."""
    from stocks.portfolio import platforms

    class _Boom:
        key, label, file_types = "boom", "Boom", ("csv",)

        @staticmethod
        def parse(filename, data):
            raise RuntimeError("bad export")

    original = platforms.PLATFORMS
    platforms.PLATFORMS = (_Boom, *original)
    try:
        found = autodetect.detect("ledger.csv", LEDGER_CSV.encode())
        assert found.platform == "generic"
    finally:
        platforms.PLATFORMS = original


# The three alias-based parsers all claim each other's files when asked
# directly; detection must not let them.


REVOLUT_STOCK_CSV = (
    "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n"
    "2024-12-24T15:05:11Z,NVO,BUY - MARKET,34.2896331,USD 87.49,USD 3000,USD,1.04\n"
)

REVOLUT_CRYPTO_CSV = (
    "Symbol,Type,Quantity,Price,Value,Fees,Date\n"
    'BTC,Buy,"0.05000000","\u20ac60,000.00","\u20ac3,000.00",\u20ac44.85,'
    "2025-03-04T09:12:00.000Z\n"
)


def test_a_revolut_stock_statement_is_not_claimed_by_the_crypto_parser():
    """The crypto parser would import NVO as the pair NVO-USD."""
    found = autodetect.detect("stocks.csv", REVOLUT_STOCK_CSV.encode())
    assert found.platform == "revolut"
    assert found.result.transactions[0].ticker == "NVO"


def test_a_revolut_crypto_statement_is_not_claimed_by_the_stock_parser():
    """The stock parser would import BTC bare, losing the quote currency."""
    found = autodetect.detect("crypto.csv", REVOLUT_CRYPTO_CSV.encode())
    assert found.platform == "revolut_crypto"
    assert found.result.transactions[0].ticker == "BTC-EUR"


def test_a_ledger_csv_is_not_claimed_by_revolut():
    """Revolut's resolver matches on date/ticker/quantity/price alone, and
    would drop the fee and note columns it doesn't know about."""
    found = autodetect.detect("ledger.csv", LEDGER_CSV.encode())
    tx = found.result.transactions[0]
    assert found.platform == "generic"
    assert tx.fee == 1.0 and tx.note == "first lot"


def test_supported_types_covers_every_parser_plus_the_fallback():
    types = autodetect.supported_types()
    assert {"csv", "xlsx", "pdf"} <= set(types)
    assert types == tuple(sorted(types))


def test_loose_parser_list_matches_platforms():
    from stocks.portfolio import platforms

    platform_keys = {p.key for p in platforms.PLATFORMS}
    assert set(autodetect._LOOSE) <= platform_keys


def test_fingerprint_list_matches_loose_parsers():
    from stocks.portfolio import platforms

    platform_keys = {p.key for p in platforms.PLATFORMS}
    assert set(autodetect._FINGERPRINT) <= platform_keys
    assert set(autodetect._FINGERPRINT) <= set(autodetect._LOOSE)


def test_a_localised_crypto_export_is_claimed_by_its_own_parser():
    """The types and the month names are Spanish; the parser still owns it.

    This is the file that used to fall through every parser and then through
    the mapping fallback too, and reached the reader as "no parser recognised
    this file" — with 500 rows it read perfectly well.
    """
    csv = (
        "Symbol,Type,Quantity,Price,Value,Fees,Date\n"
        'SOL,Compra,5.144921,194.37€,"1,000.00€",9.90€,3 feb 2025 09:21:06\n'
        'SOL,Venta,15,128.65€,"1,929.70€",19.10€,23 abr 2025 04:22:04\n'
    )
    found = autodetect.detect("statement.csv", csv.encode())
    assert found.platform == "revolut_crypto"
    assert [tx.ticker for tx in found.result.transactions] == ["SOL-EUR", "SOL-EUR"]


def test_the_parsers_isins_ride_along_when_the_model_wins(monkeypatch):
    """The holdings table is the parser's read; the model's rows do not carry
    an ISIN, and the venue search needs it whichever read won."""
    from stocks.portfolio import llm_map
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.statement import ParseResult

    def buy(day):
        return Transaction(day, "MEQA", "buy", 1, 12.0, "EUR", 0.0, note="revolut")

    parsed = autodetect.Detected(
        ParseResult(transactions=[buy("2025-01-02")], isins={"MEQA": "ES0105025003"}),
        "revolut", "Revolut", llm_map.KIND_TRADES,
    )
    model = llm_map.Extraction(
        ParseResult(transactions=[buy("2025-01-02"), buy("2025-01-03")]),
        kind=llm_map.KIND_TRADES,
    )
    monkeypatch.setattr(autodetect, "_model_read", lambda *a: model)
    monkeypatch.setattr(autodetect, "_parsers", lambda *a: (parsed, None, {}))
    found = autodetect.read("statement.pdf", b"%PDF", _StubProvider(), "k")
    assert found.platform == autodetect.LLM_KEY
    assert len(found.result.transactions) == 2
    assert found.result.isins == {"MEQA": "ES0105025003"}


def test_a_parser_that_explains_every_line_keeps_the_file(monkeypatch):
    """The owner's Revolut crypto export: 34 trades and 437 staking moves and
    rewards the parser skips on purpose, each with its reason. The model
    booked the rewards as buys and dividends — and misread 5.144921 SOL as
    five million — and won on row count. A parser that missed no line keeps
    the file however many rows the model made up."""
    from stocks.portfolio import llm_map
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.statement import ParseResult

    csv = (
        "Symbol,Type,Quantity,Price,Value,Fees,Date\n"
        'SOL,Compra,5.144921,194.37€,"1,000.00€",9.90€,3 feb 2025 09:21:06\n'
        "SOL,Staking,5.093986,194.80€,992.30€,0.00€,3 feb 2025 09:22:03\n"
        "SOL,Recompensa de staking,0.001771,,,,6 feb 2025 13:38:21\n"
    )
    junk = [Transaction("2025-02-03", "SOL-EUR", "buy", 5144921, 0.0, "EUR", 990.0)] * 4
    model = llm_map.Extraction(ParseResult(transactions=junk), kind=llm_map.KIND_TRADES)
    monkeypatch.setattr(autodetect, "_model_read", lambda *a: model)
    found = autodetect.read("Crypt.csv", csv.encode(), _StubProvider(), "k")
    assert found.platform == "revolut_crypto"
    assert [tx.quantity for tx in found.result.transactions] == [5.093986]


def test_a_parser_that_left_lines_unexplained_still_loses_to_more_rows(monkeypatch):
    from stocks.portfolio import llm_map
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.statement import ParseResult

    csv = LEDGER_CSV + "2025-01-03,MSFT,buy,1,400,USD,1.0,second lot\n"
    parsed = autodetect.Detected(
        ParseResult(transactions=[Transaction("2025-01-02", "AAPL", "buy", 10, 180.5)]),
        "generic", "Generic", llm_map.KIND_TRADES,
    )
    rows = [Transaction("2025-01-02", "AAPL", "buy", 10, 180.5),
            Transaction("2025-01-03", "MSFT", "buy", 1, 400.0)]
    model = llm_map.Extraction(ParseResult(transactions=rows), kind=llm_map.KIND_TRADES)
    monkeypatch.setattr(autodetect, "_model_read", lambda *a: model)
    monkeypatch.setattr(autodetect, "_parsers", lambda *a: (parsed, None, {}))
    found = autodetect.read("ledger.csv", csv.encode(), _StubProvider(), "k")
    assert found.platform == autodetect.LLM_KEY


def test_a_parser_that_explains_every_line_never_asks_the_model(monkeypatch):
    asked = []
    monkeypatch.setattr(autodetect, "_model_read", lambda *a: asked.append(a))
    found = autodetect.read("ledger.csv", LEDGER_CSV.encode(), _StubProvider(), "k")
    assert found.platform == "generic"
    assert asked == []  # the parser missed no line: nothing to check it against


def test_a_slow_model_does_not_hold_up_a_parser_that_read_the_file(monkeypatch):
    """A Revolut PDF the parser reads in full once waited 204 s on a free
    chain queueing on 429s, for a model read that found fewer rows and lost.
    The parser's rows stand once the model is late; the read itself runs on."""
    import threading

    from stocks import obs
    from stocks.portfolio import llm_map
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.statement import ParseResult

    parsed = autodetect.Detected(
        ParseResult(transactions=[Transaction("2025-01-02", "AAPL", "buy", 10, 180.5)]),
        "revolut", "Revolut", llm_map.KIND_TRADES,
    )
    release, finished = threading.Event(), threading.Event()

    def slow(*a):
        release.wait(5)
        finished.set()
        return llm_map.Extraction(ParseResult(), kind=llm_map.KIND_TRADES)

    logged = []
    monkeypatch.setattr(autodetect, "MODEL_WAIT_S", 0.05)
    monkeypatch.setattr(autodetect, "_model_read", slow)
    monkeypatch.setattr(autodetect, "_parsers", lambda *a: (parsed, None, {}))
    monkeypatch.setattr(obs, "event", lambda name, **kw: logged.append((name, kw)))
    found = autodetect.read("statement.pdf", b"%PDF", _StubProvider(), "k")
    assert found is parsed
    assert logged[-1][1]["model_read"] == "late"
    assert not finished.is_set()  # still reading when the parser's rows stood
    release.set()
    assert finished.wait(5)


def test_a_late_read_is_bounded_and_a_cut_one_is_not_remembered(monkeypatch):
    # Prod 2026-12-30: the rows were committed at 00:44:56 and the model read
    # went on till 00:51, through every free model, and paged as an ERROR.
    from stocks import llm
    from stocks.portfolio import llm_map
    from stocks.portfolio.statement import ParseResult

    left = []

    def extract(filename, data, provider, api_key, fiat="", using=None):
        left.append(llm.time_left())
        return llm_map.Extraction(ParseResult(), kind=llm_map.KIND_TRADES)

    monkeypatch.setattr(llm_map, "extract", extract)
    args = ("a.pdf", b"%PDF", _StubProvider(), "k", "jane")
    autodetect.forget()
    autodetect._model_read_within(5, *args)
    assert 0 < left[0] <= autodetect.MODEL_LATE_S
    autodetect._model_read_within(5, *args)
    assert len(left) == 1  # in time: the next preview reuses it

    autodetect.forget()
    monkeypatch.setattr(autodetect, "MODEL_LATE_S", 0.0)
    autodetect._model_read_within(5, *args)
    autodetect._model_read_within(5, *args)
    assert len(left) == 3  # pages may be missing: read again
    autodetect.forget()


def test_no_page_is_sent_once_the_time_is_up():
    from stocks import llm
    from stocks.portfolio import llm_map

    sent = []

    class _Provider:
        id = classifier_model = default_model = "stub"

        def complete(self, *args):
            sent.append(args)
            return "{}"

    with llm.give_up_after(0):
        found = llm_map._read_batches(["page 1", "page 2"], _Provider(), "k",
                                      "sys", 8, "page block")
    assert sent == [] and found.unavailable


def test_a_file_no_parser_reads_waits_for_the_model(monkeypatch):
    from stocks.portfolio import llm_map
    from stocks.portfolio.ledger import Transaction
    from stocks.portfolio.statement import ParseResult

    rows = [Transaction("2025-01-02", "AAPL", "buy", 10, 180.5)]

    def slow(*a, **k):
        import time
        time.sleep(0.2)
        return llm_map.Extraction(ParseResult(transactions=rows),
                                  kind=llm_map.KIND_TRADES)

    monkeypatch.setattr(autodetect, "MODEL_WAIT_S", 0.01)
    monkeypatch.setattr(autodetect, "_model_read", slow)
    found = autodetect.read("odd.csv", UNKNOWN_CSV.encode(), _StubProvider(), "k")
    assert found.platform == autodetect.LLM_KEY and len(found.result.transactions) == 1


# A hand-made holdings export (prod 10-31): what is held and what it is worth,
# with no date and no buy or sell on any line.
HOLDINGS_CSV = (
    "Category,Symbol,Name,ISIN,Currency,Quantity,Price_Local,Value_Local,"
    "FX_EURUSD,Value_EUR,Pct_of_Total\n"
    "Stock,AAPL,Apple Inc,US0378331005,USD,10,180.5,1805,1.08,1671.3,0.6\n"
    "ETF,VWCE,Vanguard FTSE All-World,IE00BK5BQT80,EUR,8,140,1120,1,1120,0.4\n"
)


class _NoModel:
    id = "stub"
    classifier_model = default_model = "stub"

    def complete(self, *_args):
        raise AssertionError("a holdings snapshot needs no model")


def test_a_holdings_snapshot_reads_as_positions_under_a_preselected_broker():
    """Revolut picked on the Import page used to win with one "unrecognised
    type" per line; the file is a portfolio report and is now told as one."""
    for provider in (None, _NoModel()):
        found = autodetect.read("cartera.csv", HOLDINGS_CSV.encode(),
                                provider, "k", prefer="revolut")
        assert found.kind == "positions"
        assert not found.result.transactions
        assert not found.result.skipped
