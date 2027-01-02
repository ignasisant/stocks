"""Ledger vocabulary in the reader's language.

A transaction is stored in one vocabulary and one only: English column names
(`quantity`, `fee`) and canonical action verbs (`buy`, `split`). The ledger,
the parsers, the CLI and every test agree on those words, and nothing here
changes that — the import previews are simply the one screen where a reader
meets them, so they are translated on the way out and nowhere else.

Validation issues work the same way: `validate.Issue` carries a catalog key
and its parameters, and `issue_text` renders it here instead of the English
fallback the CLI prints. `lang` is the request's language; None reads as
English.
"""

from __future__ import annotations

from collections.abc import Iterable

from stocks.i18n import has
from stocks.i18n import translate as _t
from stocks.portfolio import (
    clicktrade,
    degiro,
    formats,
    ibkr,
    ibkr_cells,
    revolut,
    trade_republic,
)
from stocks.portfolio.validate import SPLIT_BOOKED


def action_label(action: str, lang: str | None = None) -> str:
    """"buy" -> "compra". Unknown verbs pass through unchanged."""
    key = f"import.action_{action}"
    return _t(key, lang) if has(key) else action


def issue_text(issue, lang: str | None = None) -> str:
    """One validation issue in the reader's language."""
    params = dict(issue.params)
    if "action" in params:
        params["action"] = action_label(params["action"], lang)
    return _t(issue.key, lang, **params)


def issues_text(issues: Iterable, lang: str | None = None) -> str:
    return "; ".join(issue_text(i, lang) for i in issues)


# A skipped row's reason, as the parsers word it, to the catalog stem that says
# it in the reader's language — `<stem>` names the kind of row, `<stem>_note`
# why it stayed out — and whether it leaves the reader a step to take by hand.
# Matched whole, never by prefix: Revolut's "reward —" is a cash credit and
# Revolut crypto's is an acquisition. A reason missing here still shows, in the
# parser's English.
SKIP_REASONS: dict[str, tuple[str, bool]] = {
    "cash movement — not position-affecting": ("import.skip_cash", False),
    "reward — cash credit, not position-affecting": ("import.skip_reward", False),
    "interest — cash credit, not position-affecting": ("import.skip_interest", False),
    "currency conversion — not position-affecting": ("import.skip_fx", False),
    "fee row — add manually if you want it in cost basis": ("import.skip_fee", False),
    "unrecognised type — not imported": ("import.skip_unknown", False),
    formats.SET_ASIDE: ("import.skip_set_aside", False),
    "not a stock/ETF trade": ("import.skip_not_stock", False),
    "moved in or out of staking — the same coins, no acquisition and no "
    "disposal; nothing to import": ("import.skip_staking", False),
    "accrued dividend — not cash yet; it imports from the Dividends section "
    "of the statement covering its pay date": ("import.skip_accrued", False),
    "corporate action — not auto-imported; add it by hand": (
        "import.skip_corporate", True),
    "share transfer — not auto-imported; add the shares by hand with what "
    "they cost": ("import.skip_transfer", True),
    "account fee — no position to book it on": ("import.skip_account_fee", False),
    "dividend reversal — cancels a payment in this file; neither is booked": (
        "import.skip_reversal", False),
    "dividend reversal — the payment it cancels is not in this file; delete "
    "that dividend by hand if it is in your book": (
        "import.skip_reversal_alone", True),
    "dividend reversal — the payment it cancels is in your book; delete that "
    "dividend by hand": (
        "import.skip_reversal_booked", True),
    "withholding tax — reversed by the broker; not applied": (
        "import.skip_tax_reversed", False),
    ibkr.TAX_APPLIED: ("import.skip_tax_applied", False),
    **dict.fromkeys((
        "deposit — cash into the account, not a position move",
        "withdrawal — cash out of the account, not a position move",
    ), ("import.skip_cash", False)),
    "interest on the cash balance — not a position move": (
        "import.skip_interest", False),
    "adjustment — a cash-account correction, not a position move": (
        "import.skip_cash_adjustment", False),
    "stock split — ratio derived at validation, or add manually": (
        "import.skip_split",
        True,
    ),
    SPLIT_BOOKED: ("import.skip_split_booked", False),
    revolut.DIV_TAX: ("import.skip_div_tax", True),
    revolut.DIV_TAX_PAIRED: ("import.skip_div_tax_paired", False),
    "result adjustment — review manually": ("import.skip_adjustment", True),
    "reward — an acquisition at market value (taxable income in Spain); add "
    "manually as a buy at the reward-day price": ("import.skip_coin_reward", True),
    "coin-to-coin exchange — fiscally a sell plus a buy; add both legs "
    "manually at the exchange-day prices": ("import.skip_coin_swap", True),
    "transfer — moves coins without a price; adjust manually if it was a "
    "disposal": ("import.skip_coin_transfer", True),
    "withholding tax — set it as the fee on the matching dividend row for the "
    "double-tax credit": ("import.skip_withholding", True),
    degiro.WRONG_PORTFOLIO: ("import.skip_degiro_portfolio", True),
    degiro.WRONG_ACCOUNT: ("import.skip_degiro_account", True),
    degiro.ACCOUNT_TRADE: ("import.skip_degiro_trade", True),
    degiro.DIVIDEND_UNSETTLED: ("import.skip_div_unsettled", True),
    ibkr.EMPTY: ("import.skip_ibkr_empty", True),
    clicktrade.EMPTY: ("import.skip_empty_report", True),
    trade_republic.EMPTY: ("import.skip_empty_report", True),
    ibkr_cells.MIXED: ("import.skip_ibkr_mixed", True),
    ibkr_cells.AMBIGUOUS: ("import.skip_ibkr_ambiguous", True),
    trade_republic.TAX: ("import.skip_tax", False),
    trade_republic.REDEMPTION: ("import.skip_redemption", False),
    trade_republic.REVERSED: ("import.skip_div_reversed", False),
    # Any crypto exchange's export (crypto_map).
    **dict.fromkeys((
        "cash deposit, nothing to book", "cash withdrawal, nothing to book",
        "cash fee, nothing to book", "cash interest is not tracked",
        "currency exchange, no crypto",
    ), ("import.skip_crypto_cash", False)),
    "moves coins inside the exchange, nothing to book": (
        "import.skip_crypto_internal", False),
    "not a crypto asset": ("import.skip_crypto_not_coin", False),
    "could not be valued that day": ("import.skip_crypto_unpriced", True),
    "fee could not be valued, left out": ("import.skip_crypto_fee", True),
    "coin code not supported": ("import.skip_crypto_unsupported", True),
    **dict.fromkeys((
        "date not recognised", "transaction type not recognised",
        "trade direction unclear", "trade without its price or total",
        "trade without its other side", "conversion without both sides",
        "several assets traded at once, book by hand", "no quantity or asset",
        "fee larger than the trade",
    ), ("import.skip_crypto_unreadable", True)),
}


def skip_reason(reason: str) -> tuple[str | None, bool]:
    """(catalog stem, needs a step by hand) for a skip's reason; no stem for
    one nobody has named yet."""
    return SKIP_REASONS.get(reason, (None, False))


def skip_text(reason: str, lang: str | None = None) -> str:
    """A skip's reason in the reader's language, the parser's own when unnamed."""
    stem, _ = skip_reason(reason)
    if stem is None:
        return reason
    return f"{_t(stem, lang)} — {_t(f'{stem}_note', lang)}"
