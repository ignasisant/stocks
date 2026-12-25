"""The ticker search box, and the short history behind it.

The ranking is not here and must not be: `stocks.search` owns which tier
answers first and how the tiers dedup. This route is the binding — the
account's own list, the caches
that keep a keystroke off the network, and the JSON shape.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Query

from stocks import accounts, loaders, search
from stocks.api.deps import Account, Writer
from stocks.config import load_watchlist
from stocks.data import symbols
from stocks.schemas import Recents, SearchMatch, SearchResults

router = APIRouter(tags=["search"])


def _catalog(account) -> search.Catalog:
    db = str(account.db)
    return search.account_catalog(
        load_watchlist(account.watchlist),
        loaders.held(db, loaders.db_mtime(db)),
        loaders.sec_title,
    )


@router.get("/search", response_model=SearchResults, summary="Find a ticker")
def find(
    account: Account,
    q: Annotated[str, Query(description="Symbol, company name or tag group.")] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    world: Annotated[
        bool, Query(description="Ask Yahoo too; false answers from local tiers.")
    ] = True,
) -> SearchResults:
    """Every tier for `q`, deduped and already in the order to draw.

    An empty query answers with no matches rather than the whole watchlist:
    the box is a search, and a client that wants the list has `/watchlist`.

    `world=false` leaves out the one tier that can be a network round-trip, so
    a box can draw the local rows in milliseconds while the full answer is on
    its way. Its "analyze" row is a guess the worldwide tier may contradict.
    """
    # The currency the book is read in says whose exchanges are the reader's.
    currency = accounts.reporting_currency(account)
    rows = search.ranked(
        q,
        _catalog(account),
        crypto=loaders.coin_matches,
        funds=loaders.fund_matches,
        sec=loaders.sec_matches,
        world=loaders.world_matches if world else lambda _q: [],
        limit=limit,
        own=symbols.venues_in(currency),
        lines=(lambda asked: loaders.world_lines(asked, currency)) if world else None,
    )
    return SearchResults(
        query=q.strip().upper(),
        world_down=world and _world_down(q, rows),
        matches=[
            SearchMatch(
                ticker=row.ticker,
                name=row.name,
                kind=row.kind,
                mark=row.mark,
                exchange=row.exchange,
                line_of=row.line_of,
                asset=_asset(row),
            )
            for row in rows
        ],
    )


def _world_down(q: str, rows) -> bool:
    """Yahoo could not be asked for a query long enough to ask it about.

    A memo hit still answers while the host cools down, so a worldwide row
    present means the tier spoke, whatever the cooldown says.
    """
    from stocks.fuzzy import MIN_QUERY

    if len(q.strip()) < MIN_QUERY or any(row.kind == "world" for row in rows):
        return False
    return not symbols.reachable()


def _asset(row) -> str | None:
    """The row's kind from this host's caches alone — a keystroke fetches nothing.

    The fund and coin tiers are catalogs, so their rows are a fund and a coin
    even before anything about them is cached.
    """
    from stocks.data import asset_kind

    if row.kind == "analyze":
        return None
    found = asset_kind.cached(row.ticker, row.name)
    if found is None and row.kind in ("fund", "crypto"):
        return asset_kind.FUND if row.kind == "fund" else asset_kind.CRYPTO
    return found


def _recents(account, tickers: list[str]) -> Recents:
    """The list plus a name for each entry that has one.

    The name remembered at pick time first; then `company_name`, for entries
    recorded without one.
    """
    stored = accounts.load_recent_names(account.prefs)
    watchlist = str(account.watchlist)
    names = {}
    for ticker in tickers:
        if name := stored.get(ticker) or loaders.company_name(ticker, watchlist):
            names[ticker] = name
    return Recents(tickers=tickers, names=names)


@router.get("/search/recent", response_model=Recents, summary="Recently opened")
def recent(account: Account) -> Recents:
    """What the box offers an empty, focused field — the same list the app shows."""
    return _recents(account, accounts.load_recent_searches(account.prefs))


@router.post("/search/recent", response_model=Recents, summary="Record one")
def remember(
    account: Writer,
    ticker: Annotated[str, Body(embed=True, max_length=32)],
    name: Annotated[str, Body(embed=True, max_length=120)] = "",
) -> Recents:
    """Push a ticker onto the account's recent list.

    A session only, like every write here. A bearer token names nobody and any
    holder can name any account, so a token that could write this would be able
    to plant entries in anybody's search history.

    It is a JSON body rather than a form or a query, which is what makes it safe
    under cookie auth: a cross-site form post cannot set
    `Content-Type: application/json`, and a cross-site `fetch` that does gets
    preflighted — and nothing here answers a preflight.

    A symbol that does not exist is not kept: the "analyze" row hands on
    whatever was typed, and a typo should not sit in the history to be
    clicked again. Only a nameless pick is checked — a row with a name came
    from a source that already knew it.
    """
    symbol = ticker.strip().upper()
    if not name and loaders.missing(
        symbol, str(account.db), loaders.company_name(symbol, str(account.watchlist))
    ):
        return _recents(account, accounts.load_recent_searches(account.prefs))
    return _recents(
        account, accounts.push_recent_search(account.prefs, ticker, name=name)
    )
