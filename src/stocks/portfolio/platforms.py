"""Registry of statement platforms the Import page can parse.

One entry per broker/source: display label, accepted upload extensions, a
one-line exporting hint for the UI, and a parse callable with the uniform
signature ``parse(filename, data) -> ParseResult``. The page stays
platform-agnostic — adding a broker means writing its parser module and
appending a Platform here; validation, preview and commit are shared.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from stocks.portfolio import (
    clicktrade,
    degiro,
    generic,
    ibkr,
    revolut,
    revolut_crypto,
    revolut_pdf,
    statement,
    trade_republic,
    trade_republic_pdf,
    trading212,
)
from stocks.portfolio.fees import broker_of
from stocks.portfolio.ledger import Transaction
from stocks.portfolio.statement import ParseResult


@dataclass(frozen=True)
class Platform:
    key: str  # stable id, stored in the last-import record
    label: str
    file_types: tuple[str, ...]  # extensions the upload accepts
    hint: str  # one-liner: where to find the export on that platform
    parse: Callable[[str, bytes], ParseResult]  # (filename, raw bytes)
    domain: str | None = None  # brand website, for the selector logo
    # A shipped example export, offered to an account that has never imported
    # anything (see the web Import page). Deliberately a real statement in this
    # platform's own layout rather than a fabricated ledger: it goes through
    # the same parse, the same validation and the same commit, so what the
    # reader learns is the flow they will actually use, and it undoes through
    # the ordinary "clear last import". Only Revolut carries one — the sample
    # has to track a real broker's columns, and one that the parser's own tests
    # already pin is the one that will not quietly rot.
    sample: str | None = None  # filename under web/assets/


def _valuer():
    # Late: crypto_map imports this module.
    from stocks.portfolio import crypto_map

    return crypto_map.Valuer()


def _sheet_as_csv(filename: str, data: bytes) -> str:
    """A workbook's table as CSV text, for a parser that reads the broker's CSV.

    Revolut hands out the same statement as .xlsx, same columns and cells; a
    real one went to column mapping, which skipped its top-ups as unknown
    actions and asked which broker it was from (2026-12-14).
    """
    # Late: llm_map imports this module.
    from stocks.portfolio import llm_map

    out = io.StringIO()
    csv.writer(out).writerows(llm_map.read_grid(filename, data))
    return out.getvalue()


def _parse_revolut(filename: str, data: bytes) -> ParseResult:
    name = filename.lower()
    if name.endswith(".pdf"):
        return revolut_pdf.parse_pdf(data)
    if name.endswith((".xlsx", ".xlsm")):
        return revolut.parse_csv(_sheet_as_csv(filename, data))
    return revolut.parse_csv(statement.decode(data))


def _parse_revolut_crypto(filename: str, data: bytes) -> ParseResult:
    if filename.lower().endswith(".pdf"):
        return revolut_crypto.parse_pdf(data, _valuer())
    return revolut_crypto.parse_csv(statement.decode(data), _valuer())


def _parse_trade_republic(filename: str, data: bytes) -> ParseResult:
    if filename.lower().endswith(".pdf"):
        return trade_republic_pdf.parse_pdf(data)
    text = statement.decode(data)
    # Bookings copied from the PDF and pasted arrive here as "pasted.csv".
    # The CSV first, by its header: it describes each trade in the PDF's own
    # words ("Buy trade US0378331005 ..., quantity: 2"), so every export with
    # a trade in it read as copied text, and nothing was found in it.
    if not trade_republic.owns(text) and trade_republic_pdf.is_copied(text):
        return trade_republic_pdf.parse_copied(text)
    return trade_republic.parse_csv(text)


def _parse_generic(filename: str, data: bytes) -> ParseResult:
    return generic.parse_csv(statement.decode(data))


PLATFORMS: tuple[Platform, ...] = (
    Platform(
        key="revolut",
        label="Revolut",
        file_types=("csv", "xlsx", "pdf"),
        hint=(
            "Export from Revolut → Stocks → statement. CSV and Excel parse "
            "exactly; PDF is extracted from the transactions table and "
            "validated the same way."
        ),
        parse=_parse_revolut,
        domain="revolut.com",
        sample="sample-statement-revolut.csv",
    ),
    Platform(
        key="revolut_crypto",
        label="Revolut crypto",
        file_types=("csv", "pdf"),
        hint=(
            "Export from Revolut → Crypto → statement (CSV or PDF). Coins import as "
            "Yahoo pairs in the statement currency (BTC → BTC-EUR); staking "
            "and learn rewards import as rewards, valued at that day's price, and "
            "transfers and coin-to-coin exchanges are listed as skipped."
        ),
        parse=_parse_revolut_crypto,
        domain="revolut.com",
    ),
    Platform(
        key="trading212",
        label="Trading 212",
        file_types=("csv",),
        hint=(
            "Export from Trading 212 → History → Export (CSV). The file is "
            "only imported if it has the exact Trading 212 columns; trades "
            "record in the instrument currency, dividends carry withholding "
            "as the fee when reported in that currency."
        ),
        parse=lambda filename, data: trading212.parse_csv(
            statement.decode(data)
        ),
        domain="trading212.com",
    ),
    Platform(
        key="trade_republic",
        label="Trade Republic",
        file_types=("csv", "pdf"),
        hint=(
            "Export from Trade Republic → Profile → Account statements → "
            "Transaction export (CSV). Only imported if it has the exact Trade "
            "Republic columns; shares import under their ISIN, coins as Yahoo "
            "pairs (BTC → BTC-EUR), dividends carry the withheld tax as the "
            "fee, and card payments, transfers and tax bookings are listed as "
            "skipped. The Account statement PDF imports too, but it has no fee "
            "or tax columns: a trade's price includes its fee and a dividend "
            "books net. Import one of the two files, not both."
        ),
        parse=_parse_trade_republic,
        domain="traderepublic.com",
    ),
    Platform(
        key="degiro",
        label="DEGIRO",
        file_types=("csv",),
        hint=(
            "Export from DEGIRO → Activity → Transactions → Export (CSV). "
            "Only imported if it has the exact DEGIRO columns (EN/ES). Rows "
            "import with the ISIN as ticker; the app resolves it to the "
            "symbol it prints and prices — map it under `aliases:` in "
            "watchlist.yaml only to pin a different listing. Dividends are in "
            "the Account statement (Account.csv): upload it too."
        ),
        parse=lambda filename, data: degiro.parse_csv(
            statement.decode(data)
        ),
        domain="degiro.com",
    ),
    Platform(
        key="ibkr",
        label="Interactive Brokers",
        file_types=("csv",),
        hint=(
            "Export from IBKR → Performance & Reports → Statements → "
            "Activity (CSV), in English or Spanish. Stock orders and "
            "dividends import; withholding-tax and accrued-dividend rows are "
            "listed for manual review. A statement covering a period with no "
            "trades has no movements at all — there the open-positions block "
            "imports instead, one buy per holding at the broker's average "
            "cost, all dated the statement day."
        ),
        parse=lambda filename, data: ibkr.parse_csv(
            statement.decode(data)
        ),
        domain="interactivebrokers.com",
    ),
    Platform(
        key="clicktrade",
        label="ClickTrade / Saxo",
        file_types=("xlsx", "csv"),
        hint=(
            "Export from ClickTrade/SaxoTraderGO → Informes históricos → "
            "Operaciones ejecutadas (Trades executed) → Excel. Spanish and "
            "English headers are recognised; symbols map from the Saxo "
            "exchange code (TEF:xmce → TEF.MC), unknown ones import under "
            "the ISIN, which resolves to a symbol on screen (pin another "
            "listing in watchlist.yaml `aliases:`). The Transactions "
            "report (Transacciones) works too, and brings the dividends."
        ),
        parse=clicktrade.parse,
        domain="clicktrade.es",
    ),
    Platform(
        key="generic",
        label="Generic CSV",
        file_types=("csv",),
        hint=(
            "Any broker: a CSV with header "
            "`date,ticker,action,quantity,price,currency,fee,note` "
            "(action: buy/sell/dividend/fee/split; currency, fee, note optional)."
        ),
        parse=_parse_generic,
    ),
)


def by_key(key: str) -> Platform:
    """Look up a platform by its stable key; unknown keys fall back to Revolut
    (the only platform that existed before keys were recorded)."""
    for p in PLATFORMS:
        if p.key == key:
            return p
    return PLATFORMS[0]


# Ledger note prefixes (`fees.broker_of`) -> display name. The prefix is what
# the importers stamp, so it isn't always a Platform key: "revolut crypto ..."
# reads back as "revolut" (same broker), a hand-entered row as "manual", and
# an LLM-mapped export as whatever its own note says.
BROKER_NAMES = {
    "revolut": "Revolut",
    "trading212": "Trading 212",
    "trade_republic": "Trade Republic",
    "degiro": "DEGIRO",
    "ibkr": "IBKR",
    "clicktrade": "ClickTrade",
    "saxo": "Saxo",
}

# Crypto exchanges and wallets a file can come from. No parser of their own:
# crypto_map reads them (a known header, or the model's reading of the file),
# and stamps these keys. key -> (display name, brand website for the logo).
CRYPTO_EXCHANGES: dict[str, tuple[str, str]] = {
    "binance": ("Binance", "binance.com"),
    "coinbase": ("Coinbase", "coinbase.com"),
    "kraken": ("Kraken", "kraken.com"),
    "bitpanda": ("Bitpanda", "bitpanda.com"),
    "crypto_com": ("Crypto.com", "crypto.com"),
    "kucoin": ("KuCoin", "kucoin.com"),
    "bitstamp": ("Bitstamp", "bitstamp.net"),
    "nexo": ("Nexo", "nexo.com"),
    "koinly": ("Koinly", "koinly.io"),
    "bitvavo": ("Bitvavo", "bitvavo.com"),
    "bit2me": ("Bit2Me", "bit2me.com"),
    "okx": ("OKX", "okx.com"),
    "bybit": ("Bybit", "bybit.com"),
    "etoro": ("eToro", "etoro.com"),
    "gemini": ("Gemini", "gemini.com"),
    "bitget": ("Bitget", "bitget.com"),
    "young_platform": ("Young Platform", "youngplatform.com"),
    "cointracking": ("CoinTracking", "cointracking.info"),
}
BROKER_NAMES.update({k: name for k, (name, _) in CRYPTO_EXCHANGES.items()})

# Brokers with no parser yet: their files are read by the model, and the reader
# names them from this list rather than typing. key -> (name, website). A key is
# what `broker_key` makes of the typed name, so rows booked that way join in.
# Except ING's: a note that opens with "ING" is as often the share, ING Groep.
UNPARSED_BROKERS: dict[str, tuple[str, str]] = {
    "xtb": ("XTB", "xtb.com"),
    "myinvestor": ("MyInvestor", "myinvestor.es"),
    "broker_naranja": ("ING (Broker Naranja)", "ing.es"),
    "renta_4": ("Renta 4", "r4.com"),
}
BROKER_NAMES.update({k: name for k, (name, _) in UNPARSED_BROKERS.items()})
# What the Import page offers beside the platforms it reads: eToro sells shares
# as well as coins.
OFFERED_BROKERS = (*UNPARSED_BROKERS, "etoro")


def broker_label(key: str) -> str:
    """Display name for a ledger broker prefix; unknown ones title-case."""
    return BROKER_NAMES.get(key, key.replace("_", " ").title())


def broker_domain(key: str) -> str | None:
    """Brand website for a ledger broker prefix (its logo), when a platform of
    that exact key declares one — "manual" and one-off notes have none."""
    for p in PLATFORMS:
        if p.key == key:
            return p.domain
    named = CRYPTO_EXCHANGES.get(key) or UNPARSED_BROKERS.get(key)
    return named[1] if named else None


# ------------------------------------------------------------ import origin
# Attribution is carried by the note's first word (`fees.broker_of`), and every
# broker parser stamps its own. A file no parser owned — an LLM-mapped export,
# a ledger-format CSV — arrives with nothing in front, so the origin has to be
# asked for at import time: without it the rows land under whatever their note
# happened to say and the Fees and Custody views can't place the shares.

OTHER = "other"  # a real origin, just not one this registry parses


def book_brokers(transactions: list[Transaction]) -> tuple[str, ...]:
    """Origins the book already files trades under that the registry has no
    name for: a broker typed in under `OTHER` on an earlier import (Finizens,
    say), so the next import from it is a pick, not a retype.

    Read off buys and sells, the rows the Custody view groups by broker, so a
    hand-written note on a dividend or a split ("Dividendo", "20:1") is never
    offered as a broker; and only one-word keys, the shape `broker_key` stamps.
    """
    known = {p.key for p in PLATFORMS} | set(BROKER_NAMES) | {OTHER, "manual", "demo"}
    return tuple(sorted({
        word
        for tx in transactions
        if tx.action in ("buy", "sell")
        and (word := broker_of(tx)) not in known
        and word == broker_key(word)
    }))


def broker_options(book: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Keys to offer when the user names an upload's origin: every broker the
    ledger knows by name, plus the ones this book already files trades under
    (`book_brokers`), `OTHER` last."""
    return (*sorted({*BROKER_NAMES, *book}), OTHER)


def broker_key(name: str) -> str:
    """A typed-in broker name as a ledger prefix — one lowercase word, since
    only the note's first word is ever read back as the broker."""
    return "_".join(re.findall(r"[a-z0-9]+", name.lower()))[:24] or OTHER


# Saxo's Spanish export has an Open/Close column ("Para abrir" / "Para cerrar").
# When a mapping reads it as the note, its first word becomes the "broker" the
# Fees and Custody views group by. These are never an origin.
OPEN_CLOSE_NOTES = ("para abrir", "para cerrar", "para_abrir", "para_cerrar",
                    "paraabrir", "paracerrar")


def clean_note(note: str) -> str:
    """A mapped note without a leading open/close marker, capped for the ledger."""
    note = note.strip()
    low = note.lower()
    for marker in OPEN_CLOSE_NOTES:
        if low.startswith(marker):
            return note[len(marker):].strip()[:120]
    return note[:120]


def detected_broker(transactions: list[Transaction]) -> str:
    """The origin the rows already name, when their parser stamped one and
    every row agrees; "" when nothing in the batch names a known broker, which
    is exactly when the user has to be asked."""
    keys = {broker_of(t) for t in transactions}
    key = keys.pop() if len(keys) == 1 else ""
    return key if key in BROKER_NAMES else ""


def stamp_broker(transactions: list[Transaction], broker: str) -> list[Transaction]:
    """Copies of `transactions` whose notes start with `broker`.

    A broker word already in front is replaced rather than having a second one
    stacked on it, so re-stating an origin (or overriding a parser's) stays
    idempotent; the rest of the note — an instrument name, a mapped label —
    stays behind it.
    """
    key = broker_key(broker)
    known = {p.key for p in PLATFORMS} | set(BROKER_NAMES) | {OTHER, "manual", key}
    out = []
    for tx in transactions:
        words = clean_note(tx.note).split()
        if words and words[0].lower() in known:
            words = words[1:]
        out.append(replace(tx, note=" ".join([key, *words])[:120]))
    return out
