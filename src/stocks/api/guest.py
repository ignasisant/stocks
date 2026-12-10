"""What an anonymous caller may reach, as one list.

Nothing of the product: the app needs an account (Google sign-in), and the
landing is the only page an anonymous visitor gets. What stays open is `/me`,
which answers "guest" and names nobody, and the unauthenticated reports below.

Keyed on `(templated path, method)` exactly as the OpenAPI schema spells them —
the same strings `tests/test_api.py`'s WRITES and `tests/test_api_surface.py`'s
PUBLIC already use — because the alternative, a flag on the route, puts the
answer in fifty-odd places and the question in none.

**The default is closed and stays closed.** `api.app.gate` refuses anything not
named here, so a route added tomorrow is shut to a guest without anyone deciding
that it should be. The price of keying on a string is the opposite failure: a
*rename* silently closes a route the shell needs. That is what
`api.app._guest_surface_is_real()` checks at import, so it is a failed boot
rather than a page that will not paint.
"""

from __future__ import annotations

#: The non-reads, kept apart so "a guest may only read" stays a sentence a
#: test can check. Feedback is offered to guests because the app has always
#: offered it to them — a visitor who bounced off the pitch knowing why is worth
#: more than a login — and it writes `data/feedback/`, never the guest dir. A
#: browser error is reported from a guest's page too, because a guest's screen
#: breaks the same way; it writes one log line and nothing on disk. Both are
#: unauthenticated writes, so each carries an IP rate limit of its own; see
#: `routes/feedback.py` and `routes/client_error.py`. A page's timings
#: (`routes/vitals.py`) and what froze or hung (`routes/client_health.py`) are
#: the same shape: one log line, metered by address, and so are a launch from
#: the Home Screen and its window left short by a keyboard
#: (`routes/launch.py`).
OPEN_WRITES: frozenset[tuple[str, str]] = frozenset(
    {
        ("/v1/feedback", "POST"),
        ("/v1/client-error", "POST"),
        ("/v1/client-health", "POST"),
        ("/v1/missing-strings", "POST"),
        ("/v1/vitals", "POST"),
        ("/v1/launch", "POST"),
        ("/v1/viewport-stuck", "POST"),
    }
)

OPEN: frozenset[tuple[str, str]] = frozenset({("/v1/me", "GET")}) | OPEN_WRITES

# Deliberately absent, each for its own reason:
#
#   /v1/chat/*            spends the operator's API keys and writes chat.json.
#                         A shared answer is read at /v1/shares/ for that reason.
#   /v1/import/*          including `platforms` and `sample`: a guest has no
#                         book to import into, and the shared one is not it.
#   /v1/profile           the assistant's persona; there is no assistant.
#   POST /v1/onboarding/seen   the tour's progress is per account — writing it
#                         would hand the next visitor this one's place in it.
#   /v1/daily             a generated briefing on a per-account budget, stored
#                         in a file every visitor would share.
#   /v1/search/recent     a history a guest cannot have and must not share.
#   /v1/watchlist/tags, /suggestions, /{symbol}/alerts   somebody's own edits.
#   /v1/notify/*, /v1/account, /v1/bank/*, and every write but the one above.
