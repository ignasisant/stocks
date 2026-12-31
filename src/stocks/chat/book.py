"""Edits to the ledger asked for in the chat: drafted here, approved by the reader.

The classifier (`chat/tools.py` BOOK) only says what the reader means — which
rows, in their words, and what should become of them. Everything after that is
decided here, with the book in hand and no model in the loop:

* the rows are found (`edits.select`: a company however each broker spelled
  it, a broker, a day or a range, a row number the reader quoted);
* the edit is built as `stocks.portfolio.edits` operations, or taken whole
  from the doctor when the reader asks for the book to be checked;
* it is planned, so the turn can say what it does to the holdings and to each
  year's realized gain before anything is written.

The result is a `Draft`: words, and — when there is something to approve — the
ledger half of a proposal (`book`), which the engine files on the asking turn
exactly like a watchlist proposal. Approving it commits the plan under its
token (`apply`), so the book that is changed is the book that was shown; a
book that moved in between is refused and nothing is written.

Nothing here runs a model, and nothing here writes except `apply` and `undo`.
"""

from __future__ import annotations

import difflib
import hashlib
import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from stocks import obs
from stocks.chat import clock
from stocks.chat.tools import Action
from stocks.portfolio import (
    demo,
    doctor,
    edits,
    ledger,
    ledger_ops,
    mergers,
    positions,
    transfers,
    traspasos,
)
from stocks.portfolio import held as shelf
from stocks.portfolio.fees import broker_of
from stocks.portfolio.ledger import Transaction
from stocks.web import feedback

Translate = Callable[..., str]
# (ticker, day, currency) -> that day's close in `currency`, split-adjusted,
# and the product of the splits since; None when the market cannot say.
Market = Callable[[str, str, str], tuple[float, float] | None]
# A company's name -> what is listed under it, as (symbol, name).
Find = Callable[[str], list[tuple[str, str]]]

SHOWN = 12  # rows a reply lists before it says how many more there are
MAX_ROWS = 50  # rows one chat edit may touch; more than that is an import's job
_FINDINGS = 5  # problems a book check lists
# How far a reported price may sit from that day's close: wide enough for an
# intraday swing, a close up to ten days old and a fill in another currency,
# narrow enough that 20000 for a 200 stock (a typo, a total typed as a price)
# never reaches the book.
_PRICE_BAND = 2.0
# A fund's price held to its latest NAV when the day's is missing
# (`_price_off_latest`): years apart, so wider than the day's band.
_STALE_BAND = 4.0


class Refused(Exception):
    """An approved edit that could not be written. `code` is the locale key."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Draft:
    """What a ledger request comes to: the words, and what to approve.

    `book` is None for an answer with nothing to approve — a listing, a
    question back ("which of these three?"), a healthy book. Otherwise it is
    the proposal's ledger payload: `ops` and the plan's `token`, or `undo`
    with a change id, plus the `summary` the journal files it under.

    `fill` is a trade the reader reported without every figure: the ones it
    did give (side, quantity, price, day, currency, and the book's own label
    when it differs from the one asked about), for a surface with a
    form to put them in front of the reader with the gaps to fill. The text
    asks for the gaps in words, for a surface without one.
    """

    text: str
    book: dict | None = None
    fill: dict | None = None
    ticker: str = ""  # the symbol it is about, when the book had to find it


@dataclass(frozen=True)
class _Ctx:
    db: Path
    tr: Translate
    resolve: transfers.Resolver | None
    today: str
    currency: str
    market: Market | None = None
    name: Callable[[str], str | None] | None = None
    find: Find | None = None


def resolver() -> transfers.Resolver:
    """The app's label lookup (ISIN or broker code -> Yahoo symbol), cached."""
    from stocks import identity

    return identity.yahoo_symbol


def draft(
    act: Action,
    *,
    db: Path,
    translate: Translate,
    resolve: transfers.Resolver | None = None,
    today: str | None = None,
    currency: str = "EUR",
    market: Market | None = None,
    name: Callable[[str], str | None] | None = None,
    find: Find | None = None,
) -> Draft:
    """What `act` would do to the book at `db`, put as the reader will read it.

    `market` checks a reported trade's price against the day's close
    (`market_close`); without it any positive price is taken at its word.
    `name` gives a label's human name for the questions the reader answers
    (an ISIN reads as nothing); without it they say the label.
    `find` searches a company's name (`companies`), to check the symbol of a
    trade reported by name; without it the symbol is taken as given.
    """
    ctx = _Ctx(db=db, tr=translate, resolve=resolve,
               today=today or clock.today().isoformat(), currency=currency,
               market=market, name=name, find=find)
    rows = demo.without(ledger.all_transactions(db))
    return _DRAFTS[act.kind](act, rows, ctx)


# ------------------------------------------------------------------ drafting


def _selector(act: Action) -> edits.Selector:
    a = act.args
    day = a.get("date", "")
    return edits.Selector(
        ticker=act.ticker,
        broker=a.get("broker", ""),
        action=a.get("trade", ""),
        since=day or a.get("since", ""),
        until=day or a.get("until", ""),
        quantity=a.get("quantity"),
        price=a.get("price"),
        ids=tuple(a.get("ids") or ()),
    )


def _show(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    sel = _selector(act)
    found = edits.select(rows, sel, ctx.resolve) if not sel.empty() else rows
    if not found:
        return Draft(ctx.tr("chat.book_none"))
    return Draft("\n".join([ctx.tr("chat.book_rows", count=len(found)),
                            *_listing(found, ctx)]))


def _edit(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    a = act.args
    fields = {name: a[f"new_{name}"] for name in ("date", "quantity", "price", "fee")
              if f"new_{name}" in a}
    if not fields:
        return Draft(ctx.tr("chat.book_edit_what"))
    if fields.get("date", "") > ctx.today:
        return Draft(ctx.tr("chat.book_date_future", date=fields["date"]))
    found = _found(act, rows, ctx)
    if isinstance(found, Draft):
        return found
    if len(found) > 1:
        return Draft("\n".join([ctx.tr("chat.book_which", count=len(found)),
                                *_listing(found, ctx)]))
    (tx,) = found
    summary = ctx.tr("chat.book_summary_edit", id=tx.id, ticker=tx.ticker)
    return _planned([{"op": "update", "id": tx.id, "fields": fields}], summary, ctx)


def _delete(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    found = _found(act, rows, ctx)
    if isinstance(found, Draft):
        return found
    summary = ctx.tr("chat.book_summary_delete", count=len(found),
                     ticker=_names(found))
    return _planned([{"op": "delete", "ids": [t.id for t in found]}], summary, ctx)


def companies(name: str) -> list[tuple[str, str]]:
    """What Yahoo lists under a company's name, as (symbol, name)."""
    from stocks.data.symbols import search_symbols

    return [(symbol, company) for symbol, company, _v in search_symbols(name)]


# How alike a typed name and a listed one must be to be the same company:
# "sterling infradtructure" / "Sterling Infrastructure" is 0.96, against 0.74
# for the search's own first hit, a technology and infrastructure fund.
_SAME_NAME = 0.85
_LEGAL = frozenset({"inc", "corp", "corporation", "co", "company", "ltd",
                    "limited", "plc", "sa", "se", "nv", "ag", "the", "spa"})


def _alike(typed: str, company: str, *, opening: bool = False) -> float:
    """0-1: how close `typed` is to `company` — or, `opening`, to the words it
    begins with ("barrick" for "Barrick Mining Corporation"). Accents and the
    legal form do not count."""
    said, name = (
        [w for w in re.findall(r"[a-z0-9]+", _fold(text).replace(".", ""))
         if w not in _LEGAL] for text in (typed, company))
    if not said or not name:
        return 0.0
    return difflib.SequenceMatcher(
        None, " ".join(said), " ".join(name[:len(said)] if opening else name)
    ).ratio()


def _fold(text: str) -> str:
    split = unicodedata.normalize("NFKD", text)
    return "".join(c for c in split if not unicodedata.combining(c)).lower()


def _company(ticker: str, name: str, rows: list[Transaction],
             ctx: _Ctx) -> str | Draft:
    """The symbol of the company a trade was reported on, or the question.

    The router gives a symbol from memory, and for a name off the watchlist it
    has given another company's, or the name itself ("BARRICK"). One the book
    holds is the reader's. Any other is held to a search of the name: kept when the search
    lists it, replaced by the one listing that reads the same, and asked for
    when there is none to put in its place. A search that finds nothing
    (offline, throttled) leaves a symbol as it came.
    """
    if ticker and any(t.ticker == ticker for t in rows):
        return ticker
    try:
        found = ctx.find(name) if ctx.find else []
    except Exception:
        found = []
    listed = [symbol for symbol, _ in found]
    if ticker and (not found or ticker in listed):
        return ticker
    if ticker:
        # The same code on an exchange: "ITX" is listed as ITX.MC, and a venue
        # the router did name (ASML.AS) is the reader's to correct.
        same = [x for x in listed if x.split(".")[0] == ticker.split(".")[0]]
        if same:
            return ticker if "." in ticker else same[0]
    close = [symbol for symbol, company in found
             if _alike(name, company) >= _SAME_NAME]
    if not close and found and _alike(
            name, found[0][1], opening=True) >= _SAME_NAME:
        # Only a name that opens like it: trusted from the search's first hit
        # alone ("google" also opens a fund's name, further down), and not
        # when a sister company opens the same.
        close = [symbol for symbol, company in found
                 if _alike(name, company, opening=True) >= _SAME_NAME]
    if len(close) == 1:
        return close[0]
    options = [f for f in found if f[0] in close] or found
    if ticker and not close:
        sure = _own_symbol(ticker, name, listed, ctx)
        if sure:
            return sure
        # Its first word finds a company that has since changed its name:
        # "Barrick Gold" lists nobody's, "Barrick" lists Barrick Mining.
        try:
            options = (ctx.find(name.split()[0]) if ctx.find else []) or found
        except Exception:
            options = found
    if not options:
        return Draft(ctx.tr("chat.book_company_unknown", name=name))
    return Draft("\n".join([
        ctx.tr("chat.book_company_which", name=name),
        *(f"- {symbol} · {company}" for symbol, company in options[:4])]))


def _own_symbol(ticker: str, name: str, listed: list[str], ctx: _Ctx) -> str:
    """`ticker` when what trades under it may well be `name`, else "".

    For a name the search answers with other companies. A symbol outlives the
    company that had it: GOLD was Barrick's and is Gold.com's now.
    """
    if any(len(x) >= 4 and (ticker.startswith(x) or x.startswith(ticker))
           for x in listed):
        return ticker  # another share class: GOOGL beside GOOG
    try:
        under = ctx.find(ticker) if ctx.find else []
    except Exception:
        return ticker
    now = next((company for symbol, company in under if symbol == ticker), None)
    if now is None:
        # Not a symbol by itself: the same code on an exchange, if there is one.
        return next((symbol for symbol, _ in under
                     if symbol.split(".")[0] == ticker), ticker)
    said, called = (set(re.findall(r"[a-z0-9]{3,}", _fold(t).replace(".", "")))
                    - _LEGAL for t in (name, now))
    return ticker if said & called else ""


def _past(day: str, today: str) -> str:
    """`day` in the last year it had already come: what a future date in a
    trade already made most likely meant."""
    for year in (int(today[:4]), int(today[:4]) - 1):
        near = f"{year}{day[4:]}"
        try:
            date.fromisoformat(near)
        except ValueError:
            continue
        if near <= today:
            return near
    return today


def _add(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    a = dict(act.args)
    called = str(a.pop("name", "") or "")
    if called:
        found = _company(act.ticker, called, rows, ctx)
        if isinstance(found, Draft):
            return found
        act = Action(act.kind, found, a)
    return replace(_add_to(act, rows, ctx), ticker=act.ticker)


def _add_to(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    a = dict(act.args)
    if a.pop("holding", False):
        held = sum(lot[0] for lot in _lots_held(act.ticker, rows, ctx))
        if held > 0:
            # "Tengo 50" of a name the book has 40 of: a total, not a buy of
            # 50 more, and nothing says how the rest came.
            return Draft(ctx.tr("chat.book_already_held", quantity=_n(held),
                                ticker=_called(act.ticker, ctx)))
    same = [t.currency for t in rows if t.ticker == act.ticker]
    currency = a.get("currency") or (
        Counter(same).most_common(1)[0][0] if same else ctx.currency
    )
    day = a.get("date") or ctx.today
    unit = _unit(act.ticker, ctx)
    if day > ctx.today:
        # A trade already made on a day still to come ("13-11-2027"): the
        # form opens on the last such day there was, to be checked.
        side = a.get("trade")
        return Draft(ctx.tr("chat.book_date_future", date=day), fill={
            "trade": side if side in ("buy", "sell") else "",
            "quantity": a.get("quantity"), "price": a.get("price"),
            "amount": a.get("amount"), "date": _past(day, ctx.today),
            "currency": currency, "unit": unit,
            "lots": _lots(act.ticker, currency, rows, ctx)})
    if unit == "fund" and "price" not in a:
        # A fund deals once a day at its NAV, which the reader rarely has to
        # hand and the app already knows: preset it, so only the units are typed.
        if nav := _nav(act.ticker, day, currency, ctx):
            a["price"] = nav
    amount = a.pop("amount", None)
    if amount and a.get("price") and "quantity" not in a:
        a["quantity"] = round(amount / a["price"], 6)
    missing = [k for k in ("trade", "quantity", "price")
               if k not in a and not (k == "quantity" and amount)]
    off = None if missing else _price_off(act.ticker, a["price"], day, currency, ctx)
    if off:
        side = a["trade"]
        each = _each_of_total(act.ticker, a["quantity"], a["price"], day, currency, ctx)
        if each is not None:
            # "Sell trade … 45.53734 … 541,35 €": the app printed the trade's
            # total and it was read as a price. The form opens with the price
            # each, to be checked, never booked from here.
            off = ctx.tr("chat.book_price_total", total=_n(a["price"]),
                         price=_n(each), quantity=_n(a["quantity"]),
                         currency=currency)
            a["price"] = each
        return Draft(off, fill={
            "trade": side if side in ("buy", "sell") else "",
            "quantity": a["quantity"], "price": a["price"], "date": day,
            "currency": currency, "unit": unit,
            "lots": _lots(act.ticker, currency, rows, ctx)})
    if missing:
        side = a.get("trade")
        trade = (_trade(side, ctx) if side in ("buy", "sell")
                 else ctx.tr("chat.book_add_any"))
        wants = [ctx.tr(f"chat.book_add_need_{k}_{unit}" if k == "quantity"
                        else f"chat.book_add_need_{k}") for k in missing]
        need = (wants[0] if len(wants) == 1 else
                ctx.tr("chat.book_add_and", first=", ".join(wants[:-1]),
                       last=wants[-1]))
        return Draft(
            ctx.tr("chat.book_add_what", trade=trade,
                   ticker=_called(act.ticker, ctx), need=need),
            fill={"trade": side if side in ("buy", "sell") else "",
                  "quantity": a.get("quantity"), "price": a.get("price"),
                  "amount": amount,
                  "date": a.get("date") or ctx.today, "currency": currency,
                  "unit": unit,
                  "lots": _lots(act.ticker, currency, rows, ctx)},
        )
    row = {
        "date": a.get("date") or ctx.today,
        "ticker": act.ticker,
        "action": a["trade"],
        "quantity": a["quantity"],
        "price": a["price"],
        "currency": currency,
        "fee": a.get("fee", 0.0),
        "note": a.get("broker", ""),
    }
    # The sum spelled out (units × price each = total): "16,16 a 5000" read as
    # 5000 for all of them and booked 80.807 € instead of 5.000 €.
    summary = ctx.tr("chat.book_summary_add", trade=_trade(a["trade"], ctx),
                     quantity=_n(a["quantity"]), ticker=act.ticker,
                     price=_n(a["price"]), currency=currency, date=row["date"],
                     total=_n(round(float(a["quantity"]) * float(a["price"]), 2)))
    return _planned([{"op": "add", "row": row}], summary, ctx)


def _called(ticker: str, ctx: _Ctx) -> str:
    """What the reader calls `ticker`: its name when one is known, else the
    label itself."""
    if ctx.name is None:
        return ticker
    try:
        return (ctx.name(ticker) or "").strip() or ticker
    except Exception:
        return ticker


def _symbol(ticker: str, ctx: _Ctx) -> str:
    """The Yahoo symbol behind a stored label (an ISIN, a broker code)."""
    if ctx.resolve is None:
        return ticker
    try:
        return ctx.resolve(ticker) or ticker
    except Exception:
        return ticker


def _unit(ticker: str, ctx: _Ctx) -> str:
    """What a holding of `ticker` is counted in: "fund" (units of a fund or an
    ETF), "coin" or "share". From what this host already knows, never a
    network call; a Morningstar `0P…` line is a fund before any page opened it.
    """
    from stocks.data import asset_kind

    symbol = _symbol(ticker, ctx).upper()
    try:
        kind = asset_kind.cached(symbol)
    except Exception:
        kind = None
    if kind == asset_kind.CRYPTO:
        return "coin"
    fund = kind in asset_kind.FUND_KINDS or kind == asset_kind.FUND
    if fund or symbol.startswith("0P"):
        return "fund"
    return "share"


def _nav(ticker: str, day: str, currency: str, ctx: _Ctx) -> float | None:
    """A fund's price on `day` (its NAV, or the last one before) in
    `currency`, split-adjusted back to the day; None when the market cannot
    say."""
    if ctx.market is None:
        return None
    try:
        quote = ctx.market(_symbol(ticker, ctx), day, currency)
    except Exception:
        return None
    if not quote or quote[0] <= 0:
        return None
    close, factor = quote
    return round(close * factor, 4)


def _lots_held(ticker: str, rows: list[Transaction],
               ctx: _Ctx) -> list[list[float]]:
    """`_lots` over every currency the name was traded in."""
    return [lot for ccy in sorted({t.currency for t in rows})
            for lot in _lots(ticker, ccy, rows, ctx)]


def _lots(ticker: str, currency: str, rows: list[Transaction],
          ctx: _Ctx) -> list[list[float]]:
    """The parcels of `ticker` held in `currency`, as `[shares, cost per
    share]` in the order a sale takes them: FIFO in the trade's own currency,
    the replay `edits.plan` prices a sale with, so the form's live estimate
    (`a2ui.trade_form`) agrees with the card Review turns it into. Empty for a
    name the book does not hold, or cannot replay."""
    picked = transfers.relabel(
        edits.select(rows, edits.Selector(ticker=ticker), ctx.resolve))
    names = {t.ticker.upper() for t in picked}
    # A merger target's lots are its source's: replay the source along.
    joined = mergers.linked(rows, names) - names
    picked += [t for t in transfers.relabel(rows) if t.ticker.upper() in joined]
    mine = [t for t in picked
            if t.currency == currency and t.action not in ("dividend", "fee")]
    try:
        lots = positions.open_lots(mine, to_base=edits._native)
    except ValueError:
        return []
    return [[round(lot.quantity, 8), round(lot.cost_native / lot.quantity, 6)]
            for lot in lots if lot.ticker.upper() in names]


def _price_off(ticker: str, price: float, day: str, currency: str,
               ctx: _Ctx) -> str | None:
    """Why `price` cannot be what `ticker` traded at on `day`, or None.

    The close is split-adjusted and a fill is what was paid, so a price from
    before a split may sit up to the splits' product above it. A market that
    cannot answer (offline, throttled, unlisted) lets any price through: the
    check stops typos, it does not stand between the reader and the book.
    """
    if ctx.market is None:
        return None
    try:
        quote = ctx.market(ticker, day, currency)
    except Exception:
        return None
    if not quote:
        return _price_off_latest(ticker, price, day, currency, ctx)
    close, factor = quote
    if price_fits(price, close, factor):
        return None
    return ctx.tr("chat.book_price_off", price=_n(price), ticker=ticker,
                  date=day, close=_n(close * factor), currency=currency)


def _each_of_total(ticker: str, quantity: float, price: float, day: str,
                   currency: str, ctx: _Ctx) -> float | None:
    """`price` ÷ `quantity` when that is what `ticker` traded at on `day` and
    `price` itself is not: a total that was read as a price. None otherwise."""
    try:
        if float(quantity) <= 0:
            return None
        each = round(float(price) / float(quantity), 6)
    except (TypeError, ValueError):
        return None
    if each <= 0 or ctx.market is None:
        return None
    try:
        # Only against that day's own close: the wide band a fund held to its
        # latest NAV gets would let a coincidence pass for a correction.
        if not ctx.market(ticker, day, currency):
            return None
    except Exception:
        return None
    return None if _price_off(ticker, each, day, currency, ctx) else each


def price_fits(price: float, close: float, factor: float) -> bool:
    """Whether `price` can be a fill on a day `market_close` put at
    (`close`, `factor`): within `_PRICE_BAND` of the close, and a price from
    before a split up to the splits' product above it. A close that is not a
    price says nothing, so it fits."""
    return close <= 0 or close / _PRICE_BAND <= price <= close * factor * _PRICE_BAND


def _price_off_latest(ticker: str, price: float, day: str, currency: str,
                      ctx: _Ctx) -> str | None:
    """`_price_off` for a fund whose NAV on `day` the market cannot give:
    held to its latest NAV instead, in a band wide enough for years of drift.

    Yahoo's NAV lines often have nothing for an old day, and that let
    "16,16 participaciones a 5000" (the sum typed as the price) book 80.807 €
    for a 5.000 € buy. Funds only: a fund's NAV seldom moves fourfold in a few
    years, a share's can, and this answer sends the form back with no way past.
    """
    if ctx.market is None or day >= ctx.today or _unit(ticker, ctx) != "fund":
        return None
    try:
        quote = ctx.market(ticker, ctx.today, currency)
    except Exception:
        return None
    if not quote or quote[0] <= 0:
        return None
    close, factor = quote
    latest = close * factor
    if latest / _STALE_BAND <= price <= latest * _STALE_BAND:
        return None
    return ctx.tr("chat.book_price_off_latest", price=_n(price), ticker=ticker,
                  close=_n(round(latest, 4)), currency=currency)


def market_close(ticker: str, day: str, currency: str) -> tuple[float, float] | None:
    """`ticker`'s close on `day` (or the last session before) in `currency`.

    Priced off the listing the app values it with, scaled out of minor units
    and converted at that day's rate, and the product of the splits since —
    Yahoo's closes are restated for them, a reader's fill is not.
    """
    from stocks.data import fetch, fx
    from stocks.data.listing import listing_currencies, quote_unit

    close = fetch.close_on(ticker, day)
    if not close or close <= 0:
        return None
    iso, scale = quote_unit(listing_currencies([ticker]).get(ticker))
    try:
        close = fx.to_base(close * scale, iso or currency, day, currency)
    except Exception:
        return None
    factor = 1.0
    for when, ratio in fetch.splits(ticker):
        if when > day and ratio > 0:
            factor *= ratio
    return close, factor


def _rename(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    to = act.args.get("to", "")
    if not to:
        return Draft(ctx.tr("chat.book_rename_what", ticker=act.ticker))
    renamed = ledger_ops.rename(rows, to, label=act.ticker,
                                broker=act.args.get("broker", ""),
                                resolve=ctx.resolve)
    found = renamed.rows
    if not found:
        return Draft(ctx.tr("chat.book_none"))
    if len(found) > MAX_ROWS:
        return Draft(ctx.tr("chat.book_too_many", count=len(found), most=MAX_ROWS))
    summary = ctx.tr("chat.book_summary_rename", count=len(found),
                     ticker=_names(found), to=to)
    return _planned(renamed.ops, summary, ctx)


def _transfer(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    f = ledger_ops.find_transfer(rows, act.ticker,
                                 broker=act.args.get("broker", ""),
                                 to_broker=act.args.get("to_broker", ""),
                                 resolve=ctx.resolve)
    if f is None:
        return Draft(ctx.tr("chat.book_no_transfer", ticker=act.ticker))
    return _planned(f.fix, _finding_summary(f, ctx), ctx)


def _switch(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    """Mark a fund sold and the fund its money went into as one traspaso.

    `ids` name the rows outright; otherwise the sale of `ticker` (on `date`,
    or the latest one) and the buy of `to` that took its money.
    """
    a = act.args
    to = a.get("to", "")
    ids = set(a.get("ids") or ())
    if ids:
        named = [t for t in rows if t.id in ids]
        sales = [t for t in named if t.action == "sell"]
        buys = [t for t in named if t.action == "buy"]
        found = (sales[0], buys) if len(sales) == 1 and buys else None
    elif to:
        def of(label: str) -> list[Transaction]:
            return edits.select(rows, edits.Selector(ticker=label), ctx.resolve)

        hit = traspasos.find(of(act.ticker), of(to), a.get("date") or None)
        found = (hit[0], hit[1]) if hit else None
    else:
        return Draft(ctx.tr("chat.book_switch_what", ticker=act.ticker))
    if found is None:
        return Draft(ctx.tr("chat.book_no_switch", ticker=act.ticker,
                            to=to or "?"))
    sale, buys = found
    summary = ctx.tr("chat.book_summary_switch", ticker=sale.ticker,
                     to=_names(buys), date=sale.date)
    return _planned(traspasos.mark_ops(sale, buys, rows), summary, ctx)


def _move(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    a = act.args
    source, target = a.get("broker", ""), a.get("to_broker", "")
    if not source or not target or source == target:
        return Draft(ctx.tr("chat.book_move_what", ticker=act.ticker))
    there = edits.select(rows, edits.Selector(ticker=act.ticker, broker=source),
                         ctx.resolve)
    held = {k: s for k, s in edits._replay(there).items() if s.held > 1e-9}
    if len(held) != 1:
        return Draft(ctx.tr("chat.book_nothing_held", ticker=act.ticker,
                            broker=source))
    ((label, currency), state), = held.items()
    quantity = min(a.get("quantity") or state.held, state.held)
    basis = state.cost / state.held
    day = a.get("date") or ctx.today

    def leg(action: str, broker: str) -> dict:
        return {"op": "add", "row": {
            "date": day, "ticker": label, "action": action, "quantity": quantity,
            "price": round(basis, 6), "currency": currency, "fee": 0.0,
            "note": broker,
        }}

    summary = ctx.tr("chat.book_summary_move", quantity=_n(quantity), ticker=label,
                     broker=source, to_broker=target, date=day)
    return _planned([leg("transfer_out", source), leg("transfer_in", target)],
                    summary, ctx)


def _fee_in_coins_for(
    ticker: str, rows: list[Transaction], ctx: _Ctx
) -> Draft | None:
    """The part of the doctor's fee-in-coins fix that empties `ticker`, or
    None when its leftover is not the fees' coins."""
    mine = {t.id for t in edits.select(rows, edits.Selector(ticker=ticker),
                                       ctx.resolve)}
    for f in doctor.scan(rows, ctx.resolve):
        if f.kind != "fee_in_coins":
            continue
        labels = [lb for lb in f.detail["closed"]
                  if any(t.ticker == lb and t.id in mine for t in rows)]
        ops = [op for op in f.fix if op["id"] in mine]
        if labels and ops:
            summary = ctx.tr("chat.book_summary_fee_in_coins", count=len(ops),
                             tickers=", ".join(labels))
            return _planned(ops, summary, ctx)
    return None


def _close(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    """A position the reader emptied that the book still holds some of.

    The leftover is booked as sold: on the day and at the price of the sale
    that emptied it (the reader's, else the book's last sale after its last
    purchase), so the realized gain moves by what that remainder really was.
    The rows that put it there stay as they are — a sale is what happened at
    the broker, and the card shows its effect on the year before it is kept.

    Unless the doctor knows where the leftover came from: Revolut crypto buys
    booked with the fee's coins still in them. Then the fix is to those buys
    (`doctor._fee_in_coins`), which corrects the cost too, not a sale that
    never happened.
    """
    found = edits.select(rows, edits.Selector(ticker=act.ticker), ctx.resolve)
    if not found and (meant := _held_as(act.ticker, rows)):
        act = replace(act, ticker=meant)
        found = edits.select(rows, edits.Selector(ticker=meant), ctx.resolve)
    fee = _fee_in_coins_for(act.ticker, rows, ctx)
    if fee is not None:
        return fee
    # A remainder in float noise is no position: 44M coins bought and sold
    # leave 4e-9 behind, which no sale can take without "exceeding" it.
    bought = sum(t.quantity for t in found if t.action in ("buy", "transfer_in"))
    held = {k: s for k, s in edits._replay(found).items()
            if s.held > 1e-12 * max(bought, 1000.0)}
    if not found:
        # Not "the book has none": the name may be spelled another way there.
        return Draft(ctx.tr("chat.book_close_unknown", ticker=act.ticker,
                            near=_nearest(act.ticker, rows)))
    if not held:
        return Draft(ctx.tr("chat.book_nothing_left", ticker=act.ticker))
    a = act.args
    ops: list[dict] = []
    for (label, currency), state in held.items():
        mine = [t for t in found if t.currency == currency]
        last_buy = max((t.date for t in mine if t.action in ("buy", "transfer_in")),
                       default="")
        sale = next((t for t in sorted(mine, key=lambda t: (t.date, t.id or 0),
                                       reverse=True)
                     if t.action == "sell" and t.date >= last_buy), None)
        price = a.get("price", sale.price if sale else None)
        if price is None:
            # "He vendido oracle": the sale itself, with every share the book
            # holds preset, so the form only asks the price ("¿a cuánto?").
            day = a.get("date") or ctx.today
            unit = _unit(label, ctx)
            fill = None if len(held) > 1 else {
                "ticker": label, "trade": "sell", "quantity": state.held,
                "price": _nav(label, day, currency, ctx) if unit == "fund" else None,
                "date": day, "currency": currency, "unit": unit,
                "lots": _lots(label, currency, rows, ctx)}
            return Draft(ctx.tr("chat.book_close_what",
                                ticker=_called(label, ctx)), fill=fill)
        ops.append({"op": "add", "row": {
            "date": a.get("date") or (sale.date if sale else ctx.today),
            "ticker": label, "action": "sell", "quantity": state.held,
            "price": price, "currency": currency, "fee": 0.0,
            "note": sale.note if sale else "",
        }})
    summary = ctx.tr("chat.book_summary_close", ticker=_names(found),
                     quantity=_n(sum(s.held for s in held.values())))
    return _planned(ops, summary, ctx)


def _held_as(ticker: str, rows: list[Transaction]) -> str:
    """The one held symbol a name the book has no rows for stands for, or "".

    The reader says a coin's name the way they say it ("chill guy", "CHILL")
    and the book holds CHILLGUY-EUR; asking "which one?" when only one held
    symbol starts that way sent them in circles. Two candidates still ask.
    """
    want = "".join(ch for ch in ticker.upper() if ch.isalnum())
    if len(want) < 3:
        return ""
    held = {label for (label, _cur), s in edits._replay(rows).items() if s.held > 1e-9}
    hits = [h for h in held if edits._root(h).replace("-", "").startswith(want)]
    return hits[0] if len(hits) == 1 else ""


def _nearest(ticker: str, rows: list[Transaction], limit: int = 5) -> str:
    """The held symbols closest to what the reader typed, as a list to read.

    Falls back to the first few held ones when nothing resembles it."""
    held = sorted({label for (label, _cur), s in edits._replay(rows).items()
                   if s.held > 1e-9})
    if not held:
        return "—"
    want = ticker.strip().upper()
    root = edits._root(want)
    near = [h for h in held if root in h or edits._root(h) in want]
    near += [h for h in difflib.get_close_matches(want, held, n=limit, cutoff=0.5)
             if h not in near]
    return ", ".join((near or held)[:limit])


def _check(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    """The doctor's findings, plus what an import left behind: sales it held
    back that the book can carry now (`held.ready`), and statements worth
    uploading again because a split was written after them (`held.reuploads`).
    The first fix the doctor has is proposed; else the held sales are."""
    found = doctor.scan(rows, ctx.resolve)
    sales = shelf.ready(ctx.db)[:MAX_ROWS]
    hints = shelf.reuploads(rows, ctx.db)
    if act.ticker:
        mine = edits.select(rows, edits.Selector(ticker=act.ticker), ctx.resolve)
        ids = {t.id for t in mine}
        found = [f for f in found if ids & set(f.ids)]
        named = {id(t) for t in edits.select(
            [h.tx for h in sales], edits.Selector(ticker=act.ticker), ctx.resolve)}
        sales = [h for h in sales if id(h.tx) in named]
        labels = {t.ticker for t in mine}
        hints = [r for r in hints if r.ticker in labels]
    if not found and not sales and not hints:
        return Draft(ctx.tr("chat.book_healthy"))
    lines = [ctx.tr("chat.book_found", count=len(found) + len(sales) + len(hints))]
    lines += [f"- {_finding_line(f, ctx)}" for f in found[:_FINDINGS]]
    lines += [f"- {_held_line(h, ctx)}" for h in sales[:_FINDINGS]]
    lines += ["- " + ctx.tr("chat.book_finding_reupload", broker=r.broker,
                            ticker=r.ticker, date=r.split_date) for r in hints]
    unfixed = [f for f in found if not f.fix]
    if unfixed and _incident(unfixed, ctx):
        lines.append(ctx.tr("chat.book_incident_filed"))
    picked, ops = ledger_ops.combined(found)
    if picked and not sales:
        summary = (_finding_summary(picked[0], ctx) if len(picked) == 1 else
                   ctx.tr("chat.book_summary_fixes", count=len(picked)))
        planned = _planned(ops, summary, ctx)
        return Draft("\n".join([*lines, "", planned.text]), planned.book)
    fix = ledger_ops.first_fix(found, sales)
    if fix is None:
        return Draft("\n".join(lines))
    if fix.finding is not None:
        planned = _planned(fix.ops, _finding_summary(fix.finding, ctx), ctx)
    else:
        summary = ctx.tr("chat.book_summary_held", count=len(fix.sales),
                         tickers=_names(fix.sales))
        planned = _planned(fix.ops, summary, ctx)
    return Draft("\n".join([*lines, "", planned.text]), planned.book)


# The same account's unfixable problems are filed once a day, not per check.
_INCIDENT_WINDOW_S = 24 * 3600.0
_incidents: dict[str, float] = {}


def _incident(unfixed: list[doctor.Finding], ctx: _Ctx) -> bool:
    """Tell the operator about a book problem the chat cannot repair.

    Filed as a `book` feedback (the operator reads it with `stocks feedback`)
    and logged at ERROR, the level the production alert e-mails. Carries the
    kinds, labels and row ids only, never amounts. Returns whether it was filed
    now, so the reader is told only once per window.
    """
    slug = ctx.db.parent.name
    lines = [f"{f.kind} {f.ticker} rows {','.join(str(i) for i in f.ids)}"
             for f in unfixed]
    text = "Book check found problems the chat cannot fix:\n" + "\n".join(lines)
    digest = f"{slug}:{hashlib.sha256(text.encode()).hexdigest()[:16]}"
    now = time.monotonic()
    if now - _incidents.get(digest, -_INCIDENT_WINDOW_S) < _INCIDENT_WINDOW_S:
        return False
    _incidents[digest] = now
    feedback.submit(text, "book", page="chat", sender=slug)
    obs.event("book.incident", level=logging.ERROR,
              kinds=sorted({f.kind for f in unfixed}), count=len(unfixed))
    return True


def _held_line(sale: shelf.Held, ctx: _Ctx) -> str:
    t = sale.tx
    return ctx.tr("chat.book_finding_held", quantity=_n(t.quantity),
                  ticker=t.ticker, date=t.date, broker=broker_of(t))


def _undo(act: Action, rows: list[Transaction], ctx: _Ctx) -> Draft:
    last = edits.last_undoable(ctx.db)
    if last is None:
        return Draft(ctx.tr("chat.book_nothing_to_undo"))
    summary = ctx.tr("chat.book_summary_undo",
                     summary=last.summary or ctx.tr("chat.book_change", id=last.id),
                     when=last.at[:10])
    lines = [ctx.tr("chat.propose_book", summary=summary),
             *_changes(last.changes, ctx, undoing=True)]
    return Draft("\n".join(lines), {"undo": last.id, "summary": summary})


_DRAFTS: dict[str, Callable[[Action, list[Transaction], _Ctx], Draft]] = {
    "show_transactions": _show,
    "edit_transaction": _edit,
    "delete_transactions": _delete,
    "add_transaction": _add,
    "rename_security": _rename,
    "mark_transfer": _transfer,
    "mark_fund_switch": _switch,
    "move_position": _move,
    "close_position": _close,
    "check_book": _check,
    "undo_change": _undo,
}


def _found(act: Action, rows: list[Transaction], ctx: _Ctx) -> list[Transaction] | Draft:
    """The rows a singular or plural edit names, or the reply that says why not."""
    sel = _selector(act)
    if sel.empty():
        return Draft(ctx.tr("chat.book_say_which"))
    found = edits.select(rows, sel, ctx.resolve)
    if not found:
        return Draft(ctx.tr("chat.book_none"))
    if len(found) > MAX_ROWS:
        return Draft(ctx.tr("chat.book_too_many", count=len(found), most=MAX_ROWS))
    return found


def _planned(ops: list[dict], summary: str, ctx: _Ctx) -> Draft:
    """The edit planned on the book as it is now, worded with its impact."""
    try:
        plan = edits.plan(ops, ctx.db)
    except edits.EditError as err:
        return Draft(ctx.tr("chat.book_refused", reason=str(err)))
    if not plan.changes:
        return Draft(ctx.tr("chat.book_no_change"))
    if plan.problems:
        return Draft(ctx.tr("chat.book_breaks", reason=plan.problems[0]))
    lines = [ctx.tr("chat.propose_book", summary=summary),
             *_changes(plan.changes, ctx), "", *_impact(plan, ctx)]
    return Draft("\n".join(lines), {
        "ops": plan.ops,
        "token": plan.token,
        "summary": summary,
        "impact": impact(plan),
    })


# ------------------------------------------------------------------- applying


def apply(offer: dict, *, db: Path, source: str, translate: Translate) -> str:
    """Write an approved proposal's edit; return the line that says it is done.

    Records the change's id on the offer (`book.change`) so the card can offer
    its undo. Raises Refused, writing nothing, when the book moved since the
    plan or the change to undo has been built on since.
    """
    book = offer["book"]
    if "undo" in book:
        _undone(int(book["undo"]), db)
        return translate("chat.book_undone", summary=book.get("summary", ""))
    added = sum(1 for op in book["ops"] if op.get("op") == "add")
    first = bool(added) and not demo.has_real(db)  # read before the write
    try:
        done = edits.commit(book["ops"], book["token"], source=source,
                            summary=book.get("summary", ""), path=db)
    except edits.EditError as err:
        raise _refused(err) from err
    book["change"] = done.id
    if added:
        _brought(db, added, first)
    return translate("chat.book_done", summary=book.get("summary", ""))


# The locale line for each reason the book can refuse (`EditError.kind`).
_REFUSALS = {
    "stale": "chat.book_stale",
    "conflict": "chat.book_undo_conflict",
    "gone": "chat.action_gone",
    "invalid": "chat.action_invalid",
}


def _refused(err: edits.EditError) -> Refused:
    return Refused(_REFUSALS[err.kind], str(err))


def _undone(change: int, db: Path) -> None:
    try:
        edits.undo(change, path=db)
    except edits.EditError as err:
        raise _refused(err) from err


def _brought(db: Path, added: int, first: bool) -> None:
    """A typed trade is a row the reader brought, like an import's.

    The demo book was borrowed for looking: an invented cost basis must not
    stay mixed with a real one, so the first typed trade clears it (after the
    commit, which was planned against the book as it stood). The funnel counts
    it as the import it is, `first` marking the account's first — which also
    raises the newcomer's tour offer and page tips (`onboarding.first_book`),
    in the prefs beside the book (`accounts.AccountPaths` keeps them siblings).
    """
    demo.clear(db)
    if first:
        from stocks.web import onboarding

        onboarding.first_book(db.parent / "prefs.json")
    obs.event("import.committed", platform="chat", broker="manual", n=added,
              wiped=False, first=first, via="chat-book")


def undo(offer: dict, *, db: Path, translate: Translate) -> str:
    """Take back an applied proposal's change; return the line that says so."""
    change = (offer.get("book") or {}).get("change")
    if change is None:
        raise Refused("chat.action_gone")
    _undone(int(change), db)
    return translate("chat.book_undone", summary=offer["book"].get("summary", ""))


# -------------------------------------------------------------------- wording


def impact(plan: edits.Plan) -> dict:
    """The plan's effect as the card's figures: positions, and gain per year."""
    realized: dict[str, dict[str, float]] = {}
    for e in plan.effects:
        for year in sorted(set(e.realized_before) | set(e.realized_after)):
            delta = e.realized_after.get(year, 0.0) - e.realized_before.get(year, 0.0)
            if abs(delta) >= 0.005:
                per = realized.setdefault(year, {})
                per[e.currency] = round(per.get(e.currency, 0.0) + delta, 2)
    return {
        "positions": [plan.positions_before, plan.positions_after],
        "realized": realized,
        "held": [
            {"ticker": e.ticker, "before": e.held_before, "after": e.held_after}
            for e in plan.effects
            if abs(e.held_before - e.held_after) > 1e-6
        ],
    }


def _impact(plan: edits.Plan, ctx: _Ctx) -> list[str]:
    figures = impact(plan)
    lines = []
    before, after = figures["positions"]
    if before != after:
        lines.append(ctx.tr("chat.book_impact_positions", before=before, after=after))
    for h in figures["held"]:
        lines.append(ctx.tr("chat.book_impact_held", ticker=h["ticker"],
                            before=_n(h["before"]), after=_n(h["after"])))
    for year, per in figures["realized"].items():
        for currency, delta in per.items():
            lines.append(ctx.tr("chat.book_impact_realized", year=year,
                                delta=f"{delta:+,.2f}", currency=currency))
    return lines or [ctx.tr("chat.book_impact_none")]


def _n(value: float) -> str:
    return format(value, ".10g")


def _trade(action: str, ctx: _Ctx) -> str:
    return ctx.tr(f"import.action_{action}")


def _names(rows: list[Transaction]) -> str:
    return ", ".join(sorted({t.ticker for t in rows}))


def _line(row: dict, ctx: _Ctx, tx_id: int | None) -> str:
    broker = next((w for w in str(row.get("note") or "").split()
                   if not w.startswith("#")), "")
    head = f"#{tx_id} · " if tx_id is not None and tx_id > 0 else ""
    fee = f" (+{_n(row['fee'])})" if row.get("fee") else ""
    return (f"{head}{row['date']} · {_trade(row['action'], ctx)} "
            f"{_n(row['quantity'])} {row['ticker']} × {_n(row['price'])} "
            f"{row['currency']}{fee}" + (f" · {broker}" if broker else ""))


def _listing(rows: list[Transaction], ctx: _Ctx) -> list[str]:
    shown = rows[-SHOWN:]
    lines = [f"- {_line(edits._fields(t), ctx, t.id)}" for t in shown]
    if len(rows) > SHOWN:
        lines.insert(0, ctx.tr("chat.book_more", count=len(rows) - SHOWN))
    return lines


def _changes(changes: list[edits.RowChange], ctx: _Ctx, *,
             undoing: bool = False) -> list[str]:
    """One line per row an edit touches; an undo reads each one backwards."""
    lines = []
    for c in changes[:SHOWN]:
        before, after = (c.after, c.before) if undoing else (c.before, c.after)
        if before is None and after is not None:
            lines.append(f"+ {_line(after, ctx, None)}")
        elif after is None and before is not None:
            lines.append(f"− {_line(before, ctx, c.id)}")
        elif before is not None and after is not None:
            moved = [
                f"{ctx.tr(f'chat.book_field_{k}')} {_value(k, before[k], ctx)} → "
                f"{_value(k, after[k], ctx)}"
                for k in edits.FIELDS if before.get(k) != after.get(k)
            ]
            lines.append(f"~ #{c.id} {before['ticker']}: " + ", ".join(moved))
    if len(changes) > SHOWN:
        lines.append(ctx.tr("chat.book_more", count=len(changes) - SHOWN))
    return lines


def _value(key: str, value, ctx: _Ctx) -> str:
    if key == "action":
        return _trade(str(value), ctx)
    if isinstance(value, float):
        return _n(value)
    return str(value) if value not in ("", None) else "—"


def _finding_line(f: doctor.Finding, ctx: _Ctx) -> str:
    d = f.detail
    if f.kind == "fee_in_coins":
        return ctx.tr("chat.book_finding_fee_in_coins", count=d["buys"],
                      tickers=", ".join(d["coins"]))
    if f.kind == "transfer":
        return ctx.tr("chat.book_finding_transfer", ticker=f.ticker,
                      broker_out=d["broker_out"], broker_in=d["broker_in"],
                      gain=f"{d['phantom_gain']:,.2f}", currency=d["currency"])
    if f.kind == "two_labels":
        return ctx.tr("chat.book_finding_two_labels", labels=", ".join(d["labels"]))
    if f.kind == "snapshot_overlap":
        return ctx.tr("chat.book_finding_snapshot_overlap", ticker=f.ticker,
                      date=d["date"], quantity=_n(d["quantity"]))
    if f.kind == "duplicate" and "labels" in d:
        return ctx.tr("chat.book_finding_renamed", old=d["labels"][0],
                      ticker=f.ticker, count=d["copies"])
    if f.kind == "duplicate":
        return ctx.tr("chat.book_finding_duplicate", ticker=f.ticker, date=d["date"],
                      broker=d["broker_dropped"])
    line = ctx.tr("chat.book_finding_oversold", ticker=f.ticker)
    if f.cause:
        line += " " + ctx.tr(f"chat.book_cause_{f.cause}", **_cause_args(f))
    return line


def _cause_args(f: doctor.Finding) -> dict:
    """The facts a cause's one-line reason names."""
    d = f.detail
    return {
        "date": d.get("date", ""),
        "quantity": _n(d.get("short", 0.0)),
        "factor": d.get("factor", ""),
        "from": d.get("broker_from", ""),
        "to": d.get("broker_to", ""),
    }


def _finding_summary(f: doctor.Finding, ctx: _Ctx) -> str:
    d = f.detail
    if f.kind == "fee_in_coins":
        return ctx.tr("chat.book_summary_fee_in_coins", count=d["buys"],
                      tickers=", ".join(d["coins"]))
    if f.kind == "transfer":
        return ctx.tr("chat.book_summary_transfer", ticker=f.ticker,
                      broker_out=d["broker_out"], broker_in=d["broker_in"])
    if f.kind == "two_labels":
        return ctx.tr("chat.book_summary_rename", count=len(f.ids),
                      ticker=", ".join(d["labels"][1:]), to=f.ticker)
    if f.kind == "snapshot_overlap":
        return ctx.tr("chat.book_summary_snapshot_overlap", ticker=f.ticker,
                      date=d["date"])
    if "labels" in d:
        return ctx.tr("chat.book_summary_renamed", old=d["labels"][0],
                      ticker=f.ticker, count=d["copies"])
    return ctx.tr("chat.book_summary_duplicate", ticker=f.ticker, date=d["date"],
                  broker=d["broker_dropped"])
