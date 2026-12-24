"""Sharing a book with named people: the owner's list, the viewer's inbox, and
what a viewer is allowed to see.

`SharedBook` is a whitelist, not a filter. Every field a viewer can receive is
declared here, and each one that is money sits in `SharedAmounts` or on an
`amounts`-only field, so "what does the percentage preset send" is answered by
reading this file rather than by following a route's code.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Facets(BaseModel):
    composition: Literal["count", "weights"] = Field(
        default="weights",
        description="`count`: how many positions and nothing else. `weights`: "
        "each name and its share of the book.",
    )
    performance: bool = Field(
        default=True, description="Returns in percent: TWR, IRR, each name's move."
    )
    amounts: bool = Field(
        default=False,
        description="Money figures: value, cost, gain, shares, money put in. "
        "Only with `weights`.",
    )


class Grant(BaseModel):
    """One person the owner lets read the book."""

    id: str
    viewer: str | None = Field(
        default=None, description="None while a link nobody has opened yet."
    )
    preset: str = Field(description="`percent`, `all` or `custom`.")
    facets: Facets
    status: Literal["pending", "accepted", "open", "expired"] = Field(
        description="`open`: a link waiting to be opened. `expired`: that link ran out."
    )
    created: str
    accepted: str | None = None
    expires: str | None = Field(
        default=None, description="When an open link stops working."
    )


class GrantIn(BaseModel):
    email: str = Field(max_length=254)
    preset: str = Field(default="percent", max_length=16)
    facets: Facets | None = Field(
        default=None, description="Only read when `preset` is `custom`."
    )


class GrantPatch(BaseModel):
    preset: str = Field(max_length=16)
    facets: Facets | None = None


class LinkIn(BaseModel):
    """A link carries the same choice an invitation does, minus the address."""

    preset: str = Field(default="percent", max_length=16)
    facets: Facets | None = Field(
        default=None, description="Only read when `preset` is `custom`."
    )


class LinkMade(BaseModel):
    grant: Grant
    token: str = Field(
        description="Shown once: only its hash is kept. The page puts it in "
        "`/shared?join=<token>`."
    )


class LinkToken(BaseModel):
    """In the body, not the URL: a path or query lands in access logs."""

    token: str = Field(max_length=64)


class LinkPreview(BaseModel):
    owner: str
    preset: str
    facets: Facets


class Offer(BaseModel):
    """What someone else lets the signed-in reader see (or has offered)."""

    id: str
    owner: str
    preset: str
    facets: Facets
    status: Literal["pending", "accepted"]
    created: str
    accepted: str | None = None


class PositionAmounts(BaseModel):
    shares: float
    cost: float
    value: float | None = None
    pnl: float | None = None


class SharedPosition(BaseModel):
    ticker: str
    weight: float | None = None
    # performance
    pnl_pct: float | None = None
    day_pct: float | None = None
    week_pct: float | None = None
    month_pct: float | None = None
    amounts: PositionAmounts | None = None


class SharedPerformance(BaseModel):
    start: str | None = None
    end: str | None = None
    twr_cumulative: float | None = None
    twr_annualised: float | None = None
    twr_is_annual: bool = True
    twr_volatility: float | None = None
    twr_max_drawdown: float | None = None
    irr: float | None = None
    irr_annualised: bool = True
    pnl_pct: float | None = Field(
        default=None, description="Value against cost over the priced rows."
    )


class SharedAmounts(BaseModel):
    value: float
    cost: float
    pnl: float
    injected: float | None = None


class SharedBook(BaseModel):
    grant: str
    owner: str
    facets: Facets
    base: str
    count: int
    unpriced: int = 0
    positions: list[SharedPosition] = Field(default_factory=list)
    performance: SharedPerformance | None = None
    amounts: SharedAmounts | None = None
