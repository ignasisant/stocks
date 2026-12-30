"""The line a code was traded on, picked by the reader when no search placed it."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from stocks import loaders, obs
from stocks.api.deps import Account, Writer
from stocks.api.routes.import_statement.lookups import (
    _UNANSWERED,
    LOOKUP_BUDGET_S,
    _charted,
    _close,
    _ticker_exists,
    _within,
)
from stocks.data import fetch, symbols
from stocks.jsonsafe import num as _num
from stocks.portfolio import (
    venue,
)

router = APIRouter(prefix="/import", tags=["import"])


# A code the search could not place anywhere imports unpriced, held at cost
# (`ImportPreview.unlisted`). The reader usually knows the security, though:
# they name it ("Merlin"), are shown the lines that name finds on the code's
# currency's venues, each priced on the days their fills were, and pick one.
# The pick is the code's answer in `CODE_CACHE`, which is one map for every
# account, so it is held to what a search answer would be: a real line on
# those venues that closed near the fills, for a code nothing answers yet.

VENUES_BUDGET_S = 10.0  # every option's closes, together
_VENUE_WORKERS = 6


class VenueFill(BaseModel):
    """One trade of the code, as the preview showed it."""

    model_config = {"extra": "forbid"}

    date: str = Field(min_length=10, max_length=32, description="YYYY-MM-DD…")
    price: float = Field(gt=0, description="Per share, in the code's currency.")


class VenueAsk(BaseModel):
    model_config = {"extra": "forbid"}

    code: str = Field(
        min_length=1, max_length=32, description="As the statement prints it."
    )
    currency: str = Field(min_length=3, max_length=4)
    fills: list[VenueFill] = Field(
        min_length=1,
        max_length=500,
        description="The preview's trades of the code; its latest two days count.",
    )
    query: str = Field(
        default="",
        max_length=80,
        description=(
            "The security's name as the reader puts it. Empty asks what the code "
            "could be: only lines the fills do not rule out come back."
        ),
    )
    name: str = Field(
        default="",
        max_length=120,
        description="The name the statement prints beside the code, if it does.",
    )


class VenueOption(BaseModel):
    symbol: str
    name: str
    exchange: str
    close: float | None = Field(
        description="Its close on `VenueOptions.day`; null when Yahoo could not say."
    )
    agrees: bool | None = Field(
        description=(
            "Closed near the fills on every sampled day; null when no sampled day "
            "has a close. Only a true one can be picked."
        )
    )
    confidence: Literal["high", "possible"] | None = Field(
        default=None,
        description=(
            "How sure a suggestion is: `high` when it is the only company whose "
            "closes fit and they fit well. Null on a search the reader made."
        ),
    )


class VenueOptions(BaseModel):
    code: str
    currency: str
    day: str = Field(description="The latest fill's day, the one `close` is on.")
    price: float = Field(description="The fill on `day`.")
    options: list[VenueOption] = Field(default_factory=list)
    throttled: bool = Field(
        default=False,
        description="Yahoo was refusing this host, so a null `close` is not a verdict.",
    )


class VenuePick(VenueAsk):
    symbol: str = Field(min_length=1, max_length=32)
    source: Literal["suggested", "typed"] = Field(
        default="typed",
        description="Whether the line was offered or the reader searched for it.",
    )


class VenuePicked(BaseModel):
    code: str
    symbol: str


class TickerAnswer(VenueAsk):
    """The reader's word on a ticker the preview gave their rows."""

    symbol: str = Field(
        default="",
        max_length=32,
        description=(
            "The line the rows really traded as; empty when the ticker is "
            "right as it was read."
        ),
    )
    why: Literal["doubt", "reader"] = Field(
        default="doubt",
        description=(
            "`doubt` when the preview asked (`ImportPreview.doubted`), `reader` "
            "when the reader said a ticker was wrong unasked."
        ),
    )


class TickerAnswered(BaseModel):
    code: str
    symbol: str = Field(description="The ticker the rows carry from here on.")
    answer: Literal["kept", "fixed"]


def _venue_key(code: str) -> str:
    return code.strip().upper()


# A fill this near the close on the one day there is to compare is as good as
# two days within `venue.TOLERANCE`.
_CLOSE_GAP = 0.03


def _suggestion(line: tuple[str, str, str], sampled, currency: str) -> VenueOption:
    """`_option`, and how well the line fits when it does."""
    option = _option(line, sampled, currency)
    if option.agrees:
        gaps = list(venue.gaps(option.symbol, sampled, currency, _close))
        sure = len(gaps) > 1 or max(gaps, default=1.0) <= _CLOSE_GAP
        option.confidence = "high" if sure else "possible"
    return option


def _suggested(options: list[VenueOption]) -> list[VenueOption]:
    """The options worth offering unasked: one line per company, the first (its
    own exchange's), and none whose closes rule it out. Two companies that fit
    are two maybes. With nothing that fits, those Yahoo could not price."""
    fits: dict[str, VenueOption] = {}
    for option in options:
        if option.agrees:
            fits.setdefault(symbols.issuer_key(option.name) or option.symbol, option)
    if len(fits) > 1:
        for option in fits.values():
            option.confidence = "possible"
    return list(fits.values()) or [o for o in options if o.agrees is None]


def _option(line: tuple[str, str, str], sampled, currency: str) -> VenueOption:
    symbol, name, exchange = line
    return VenueOption(
        symbol=symbol,
        name=name,
        exchange=exchange,
        close=_num(_close(symbol, sampled[0][0])),
        agrees=venue.agrees(symbol, sampled, currency, _close),
    )


@router.post("/venues", response_model=VenueOptions, summary="Lines a code could be")
def venues(account: Writer, body: Annotated[VenueAsk, ...]) -> VenueOptions:
    """The lines `query` finds on the code's currency's venues, each priced on
    the days the code was traded; with no `query`, the lines the code and its
    printed name suggest (`symbols.guesses`), those that fit (`_suggested`).

    A POST because the fills travel in the body; it writes nothing. Every
    option's closes are asked at once within `VENUES_BUDGET_S`, and one still
    out then comes back unpriced rather than holding the others.
    """
    del account  # a session, like every other non-GET here
    sampled = venue.latest((fill.date, fill.price) for fill in body.fills)
    currency = body.currency.strip().upper()
    query = body.query.strip()
    if query:
        lines = symbols.lines_for(query, currency)
    else:
        lines = [
            (guess.symbol, guess.name, guess.exchange)
            for guess in symbols.guesses(body.code, currency, name=body.name)
        ]
    price = _option if query else _suggestion
    # What the pick is then called wherever the code is drawn.
    loaders.learn_names({symbol: name for symbol, name, _ in lines})
    options: list[VenueOption] = []
    if lines:
        pool = ThreadPoolExecutor(max_workers=min(len(lines), _VENUE_WORKERS))
        try:
            asked = [pool.submit(price, line, sampled, currency) for line in lines]
            wait(asked, timeout=VENUES_BUDGET_S)
            for line, future in zip(lines, asked, strict=True):
                done = future.done() and not future.exception()
                options.append(
                    future.result()
                    if done
                    else VenueOption(
                        symbol=line[0],
                        name=line[1],
                        exchange=line[2],
                        close=None,
                        agrees=None,
                    )
                )
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    if not query:
        options = _suggested(options)
        obs.event(
            "import.venue_suggested",
            code=_venue_key(body.code),
            symbols=[option.symbol for option in options],
            confidence=options[0].confidence if options else None,
        )
    return VenueOptions(
        code=_venue_key(body.code),
        currency=currency,
        day=sampled[0][0],
        price=sampled[0][1],
        options=options,
        throttled=fetch.throttle_remaining() > 0,
    )


@router.post("/venue", response_model=VenuePicked, summary="The line a code is")
def venue_pick(account: Writer, body: Annotated[VenuePick, ...]) -> VenuePicked:
    """Remember `symbol` as the code's line, for every price lookup after.

    Checked here, not believed, because the map is every account's: the code
    has to be one nothing prices — no alias, no map answer, no bare quote, and
    a search that still cannot place it — and the symbol a line of the code's
    currency's venues that closed near the fills on the days they were made
    (`venue.agrees`, priced now). Anything else is a 409 and nothing is
    written; a Yahoo that could not be asked is a 503, to try again.
    """
    del account  # a session, like every other non-GET here
    code = _venue_key(body.code)
    symbol = body.symbol.strip().upper()
    currency = body.currency.strip().upper()

    def refuse(detail: str, kind: int = status.HTTP_409_CONFLICT):
        return HTTPException(status_code=kind, detail=detail)

    held = fetch.resolve(code)
    if held != code:
        raise refuse(f"{code} is already priced as {held}")
    if not fetch.unlisted({code}):
        quoted = _within(lambda: _ticker_exists(code), LOOKUP_BUDGET_S, None, ticker=code)
        if quoted is None:
            quoted = _charted(code, LOOKUP_BUDGET_S)
        if quoted is None:
            raise refuse("Yahoo could not be asked", status.HTTP_503_SERVICE_UNAVAILABLE)
        if quoted:
            raise refuse(f"Yahoo quotes {code} as it is")
    found = _within(
        lambda: symbols.symbol_for_code(code, currency),
        LOOKUP_BUDGET_S,
        _UNANSWERED,
        ticker=code,
    )
    if found is _UNANSWERED:
        raise refuse("Yahoo could not be asked", status.HTTP_503_SERVICE_UNAVAILABLE)
    if found:
        raise refuse(f"{code} is priced as {found} now")
    if not symbols.on_venues(symbol, currency):
        raise refuse(f"{symbol} is not a {currency} line")
    sampled = venue.latest((fill.date, fill.price) for fill in body.fills)
    if venue.agrees(symbol, sampled, currency, _close) is not True:
        raise refuse(f"{symbol} did not close near {code}'s fills")
    symbols.remember_code(code, symbol)
    fetch.relisted(code)
    loaders.relabelled()
    obs.event("import.venue_picked", code=code, symbol=symbol, source=body.source)
    return VenuePicked(code=code, symbol=symbol)


@router.post("/ticker", response_model=TickerAnswered, summary="Which ticker it is")
def ticker_answer(account: Writer, body: Annotated[TickerAnswer, ...]) -> TickerAnswered:
    """The reader says which security a row is: the ticker it was read under,
    or another line.

    Writes nothing. The corrected rows travel back with the commit, which
    validates them again; this checks the line the reader names and records
    the answer (`import.ticker_answer`: the two tickers and which way it went,
    never the reader's search or their trades), so the names the model gets
    wrong, and the doubts that were wrong themselves, can be counted.

    A correction is held to what a venue pick is: a line of the rows'
    currency's venues that closed near their fills (`venue.agrees`). Anything
    else is a 409; a Yahoo that could not be asked is a 503, to try again.
    """
    del account  # a session, like every other non-GET here
    code = _venue_key(body.code)
    symbol = body.symbol.strip().upper()
    currency = body.currency.strip().upper()
    if not symbol:
        obs.event(
            "import.ticker_answer", code=code, symbol=code, answer="kept", why=body.why
        )
        return TickerAnswered(code=code, symbol=code, answer="kept")

    def refuse(detail: str, kind: int = status.HTTP_409_CONFLICT):
        return HTTPException(status_code=kind, detail=detail)

    if symbol == code:
        raise refuse(f"{code} is the ticker the rows already carry")
    if not symbols.on_venues(symbol, currency):
        raise refuse(f"{symbol} is not a {currency} line")
    sampled = venue.latest((fill.date, fill.price) for fill in body.fills)
    agreed = venue.agrees(symbol, sampled, currency, _close)
    if agreed is None:
        raise refuse("Yahoo could not be asked", status.HTTP_503_SERVICE_UNAVAILABLE)
    if not agreed:
        raise refuse(f"{symbol} did not close near {code}'s fills")
    obs.event(
        "import.ticker_answer", code=code, symbol=symbol, answer="fixed", why=body.why
    )
    return TickerAnswered(code=code, symbol=symbol, answer="fixed")


# --- a holding printed by name alone ----------------------------------------

# Likeness of a found name to the printed one: below the first it is noise.
_LIKE_POSSIBLE = 0.6
_LIKE_HIGH = 0.9


class NameOption(BaseModel):
    symbol: str
    name: str
    exchange: str
    confidence: Literal["high", "possible"]


class NameOptions(BaseModel):
    name: str
    options: list[NameOption] = Field(default_factory=list)


@router.get("/like", response_model=NameOptions, summary="What a printed name could be")
def like(
    account: Account,
    name: Annotated[str, Query(min_length=2, max_length=120)],
    currency: Annotated[str, Query(max_length=4)] = "",
) -> NameOptions:
    """The securities a holding printed by name alone could be, likeliest first.

    Names only: such a report has no fills to hold a line to, so the reader
    decides, and nothing below `_LIKE_POSSIBLE` is offered.
    """
    del account
    found = [
        line
        for line in symbols.lines_named(name, currency)
        if line[3] >= _LIKE_POSSIBLE
    ]
    # Two names that both fit are two maybes.
    sure = sum(line[3] >= _LIKE_HIGH for line in found) == 1
    return NameOptions(
        name=name,
        options=[
            NameOption(
                symbol=symbol,
                name=label,
                exchange=exchange,
                confidence="high" if sure and likeness >= _LIKE_HIGH else "possible",
            )
            for symbol, label, exchange, likeness in found
        ],
    )
