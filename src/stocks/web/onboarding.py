"""Guided tour and per-release "what's new", both driven by one step registry.

The registry is data, and this module draws nothing: `api/routes/onboarding.py`
and `api/routes/guide.py` serve it, and the React shell renders it as the tour,
the "what's new" modal and the assistant-led walkthrough.

* **Steps** walk a new account through the app, in the order the work flows.
  Started plainly, the tour is the section guide: the `core` steps, one per
  entry of the menu (`navigation.DESTINATIONS`) plus the assistant. The rest
  are a tab or a capability inside one of those sections, reached from a
  "what's new" card or by `?tour=<id>`. For the connectable ones (ledger
  import, AI key, notifications, tax residence) a `done` predicate says whether
  this account has it switched on.
* **Releases** carry the changelog as data. Each item names the tour step it
  belongs to, so a new feature is announced and explained by the same copy.
  A newcomer is dealt none of it (`newcomer`, `news_for`): "new" means new to
  someone who knew the app, and they are still being shown round it.

Every predicate takes the account it answers for. The caller proved who that is
before reaching this module, so nothing here guesses.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from stocks import accounts, userprefs
from stocks.chat import conversations
from stocks.config import load_watchlist
from stocks.notify import mail, webpush
from stocks.portfolio import demo

# ------------------------------------------------------------- prefs / state
# prefs.json keys. `tour_seen_version` is the newest RELEASES version this
# account has been shown; `tour_done` is set once the tour is finished or
# exited, which is what stops it auto-opening on later sessions.
PREF_SEEN_VERSION = "tour_seen_version"
PREF_DONE = "tour_done"

# ------------------------------------------------------------- first steps
# What a newcomer is shown once their own book is in, and nobody else is: an
# offer of the section guide on Home (`tour_offer`) and a short "how this page
# works" tip on each page's first visit (`page_tips`, the pages still owed
# one). Both are stamped by the first *real* import (`first_book`), so an
# account that had a book before this shipped, a guest and a demo book never
# see either — the stamp is what makes someone a newcomer, not a date or a
# counter.
#
# `tour_offer` has three states. Absent: never asked. True: Home is offering
# the guide. False: answered — the guide was walked to its end, skipped or
# turned down (`guide_answered`), before the first book or after it.
#
# `tour_walked` is the guide walked to its last stop, as opposed to skipped or
# turned down. The guide stood on each of those pages and said what it is for,
# so their tips would be the same thing said twice: they are struck when it
# ends, and not owed by a first book that comes after it.
PREF_FIRST_BOOK = "first_book_at"
PREF_OFFER = "tour_offer"
PREF_TIPS = "page_tips"
PREF_WALKED = "tour_walked"

# ---------------------------------------------------------------- the start
# A new account opens on one screen, "bring your portfolio", with no menu:
# everything else in the app is about a book it does not have. `start` is
# stamped "gate" by the signup itself (`accounts.stamp_login`) and nowhere
# else, so an account older than this never meets it. "lite" is the way out
# for someone who does not invest yet, or wants to look around first: lessons,
# the watchlist, any ticker and the assistant. Neither is ever cleared: a book
# opens the app by being there (`start`), whichever of the five write paths put
# it in.
PREF_START = "start"
START_GATE = "gate"
START_LITE = "lite"

# A page's spotlight walk (`PAGE_TOURS`): the one-time "here is how this page
# is used" that dims the page and rings its parts, one at a time. Unlike a tip
# it is owed to every account, newcomer or not, because it is about a page, not
# about a first book: `page_tours_seen` is the list of the ones already walked
# or closed, and a page whose slug is not in it is owed its walk.
PREF_TOURS = "page_tours_seen"


@dataclass(frozen=True)
class Tip:
    """One page's first-visit tip: `lines` short lines of copy
    (`tour.tip_<page>_1` … `_<lines>`) and the lesson that explains the page,
    if one does. A page with no fitting lesson gets no link rather than a
    loosely related one."""

    lines: int
    lesson: str | None = None


#: The pages that teach themselves on a first visit, keyed by shell slug.
#: Import teaches itself with its own stepper, Home has the start card and
#: Learn *is* the explanation, so none of the three carries a tip.
TIPS: dict[str, Tip] = {
    "portfolio": Tip(3, "total-return"),
    # Today and Review have no tip: their spotlight walk (`PAGE_TOURS`) says the same
    # pointing at the thing itself, and both on a first visit is one too many.
    "ticker": Tip(3, "what-is-a-stock"),
    "sentiment": Tip(2, "volatility-and-drawdown"),
    "sector": Tip(2),
    "earnings": Tip(2, "market-hours"),
    "profile": Tip(2),
}


#: The walks, by key: a shell slug, or `slug:tab` for a tab with a screen of
#: its own (Sell or add → History). The steps themselves
#: (what each rings, in what order) live with the page in the frontend
#: (`shell/pageTours.ts`); the server only needs to know which pages exist so
#: that a slug it was never told about is refused.
PAGE_TOURS: frozenset[str] = frozenset(
    {"plan", "review", "review:journal", "today"}
)


def tours_seen(prefs: dict) -> list[str]:
    """The page walks this account has already had, in registry order."""
    stored = prefs.get(PREF_TOURS)
    if not isinstance(stored, list):
        return []
    return sorted(page for page in PAGE_TOURS if page in stored)


def tour_seen(prefs_path, page: str) -> list[str]:
    """Record one page's walk as done, under the prefs lock, and return the
    list. An addition rather than a client-sent list, for the same reason as
    `tip_seen`: two devices closing different pages must not undo each other."""
    with accounts.prefs_lock(prefs_path):
        seen = tours_seen(accounts.stored_prefs(prefs_path))
        if page not in seen:
            seen = sorted([*seen, page])
            accounts.update_prefs(prefs_path, {PREF_TOURS: seen})
    return seen


def first_book(prefs_path) -> bool:
    """Stamp a newcomer's first steps, once: the guide's offer and every page tip.

    Called where a write puts the account's first real rows in. Set if absent,
    never again: undoing that import and importing anew must not hand back an
    offer the reader already turned down. Returns whether it stamped.

    An account that answered the guide while it had no book (walked it from
    the welcome, or skipped it) is not offered it a second time. It is caught
    up with the releases instead: nothing was announced to it while it had no
    book (`newcomer`), and what shipped meanwhile must not fall on it now.
    One that walked it to the end is owed no tip for a page the guide stopped
    on (`PREF_WALKED`); one that skipped it is owed them all.
    """
    with accounts.prefs_lock(prefs_path):
        stored = accounts.stored_prefs(prefs_path)
        if PREF_FIRST_BOOK in stored:
            return False
        shown = guided_pages() if stored.get(PREF_WALKED) else frozenset()
        changes: dict = {
            PREF_FIRST_BOOK: datetime.now(UTC).date().isoformat(),
            PREF_TIPS: [page for page in TIPS if page not in shown],
        }
        if PREF_OFFER in stored:
            changes[PREF_SEEN_VERSION] = CURRENT_VERSION
        else:
            changes[PREF_OFFER] = True
        accounts.update_prefs(prefs_path, changes)
    return True


def first_rows(paths, *, empty_before: bool) -> bool:
    """`first_book` for a ledger edit that may have been the account's first
    real rows (a row typed into the ledger, one added through the connector):
    `empty_before` is what `demo.has_real` said before the write."""
    if not empty_before or not _has_ledger({}, paths):
        return False
    return first_book(paths.prefs)


def start(prefs: dict, db) -> str | None:
    """"gate", "lite", or None for the whole app.

    None for every account not stamped at signup, and for a stamped one with
    a row of its own in the book. Undoing the import that opened the app puts
    the gate back while it is still that first try; an account that has had a
    book for longer and empties it keeps the app it knows.
    """
    stored = prefs.get(PREF_START)
    if stored not in (START_GATE, START_LITE):
        return None
    try:
        if demo.has_real(db):
            return None
    except Exception:
        return None  # an unreadable ledger must not lock its reader out
    first = str(prefs.get(PREF_FIRST_BOOK) or "")
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    return None if first and first < yesterday else stored


def choose_start(prefs_path, to: str) -> dict:
    """Move a stamped account between the gate and the lite app; the prefs as
    stored after it. One that was never stamped is left as it is."""
    with accounts.prefs_lock(prefs_path):
        stored = accounts.stored_prefs(prefs_path)
        if PREF_START not in stored:
            return stored
        return accounts.update_prefs(prefs_path, {PREF_START: to})


def guided_pages() -> frozenset[str]:
    """The pages the section guide stops on, as shell slugs."""
    return frozenset(step.page for step in visible_steps() if step.core and step.page)


def guide_answered(prefs_path, *, finished: bool = False) -> None:
    """The section guide was walked to its end, skipped or turned down.

    The one door out of being a newcomer, so everything that has to happen on
    the way out happens together: the Home offer is withdrawn, the tour stops
    opening by itself, and the account is caught up with the releases, which
    is what keeps the "what's new" it was spared from falling on it later.

    `finished` is the first of the three: every stop was shown. The tips of
    the pages it stopped on are struck with it (`PREF_WALKED`). Skipped or
    turned down, the reader saw none of them and every tip stays owed.
    """
    changes: dict = {
        PREF_OFFER: False,
        PREF_DONE: True,
        PREF_SEEN_VERSION: CURRENT_VERSION,
    }
    with accounts.prefs_lock(prefs_path):
        if finished:
            stored = accounts.stored_prefs(prefs_path)
            changes[PREF_WALKED] = True
            if isinstance(stored.get(PREF_TIPS), list):
                shown = guided_pages()
                changes[PREF_TIPS] = [p for p in owed_tips(stored) if p not in shown]
        accounts.update_prefs(prefs_path, changes)


def owed_tips(prefs: dict) -> list[str]:
    """The pages whose tip this account is still owed, in registry order."""
    stored = prefs.get(PREF_TIPS)
    if not isinstance(stored, list):
        return []
    return [page for page in TIPS if page in stored]


def tip_seen(prefs_path, page: str) -> list[str]:
    """Strike one page off the owed list, under the prefs lock, and return the
    rest. A removal rather than a client-sent list: a phone and a laptop each
    dismissing a different page must not put the other one back."""
    with accounts.prefs_lock(prefs_path):
        owed = [p for p in owed_tips(accounts.stored_prefs(prefs_path)) if p != page]
        accounts.update_prefs(prefs_path, {PREF_TIPS: owed})
    return owed


@dataclass(frozen=True)
class Step:
    """One stop on the tour.

    Copy comes from the catalog by convention — `tour.<id>_title`,
    `tour.<id>_body`, and an optional `tour.<id>_cta` overriding the generic
    "take me there" label — so adding a step means adding a registry entry
    plus its keys in every locale, and nothing else.

    `page` is the URL path the step lands on ("" is Home, None is no page at
    all); `query` are query parameters to land with (the Portfolio tabs ride
    `?tab=`), and `session` is client state to seed on arrival (the Profile
    tabs and the assistant drawer).
    """

    id: str
    icon: str
    page: str | None = None
    query: dict[str, str] | None = None
    session: dict[str, object] = field(default_factory=dict)
    # Whether the step's target needs a signed-in account. Guests still read
    # the step; its button is disabled with a sign-in hint instead.
    gated: bool = False
    # Whether this account has the feature switched on, given its prefs and
    # paths. None for steps that are nothing to switch on (a page is a page).
    # Every surface goes through these same predicates: two implementations of
    # "has this account imported anything" is two answers to one question, and
    # the one on screen would be whichever surface the reader happened to open.
    done: Callable[[dict, object], bool] | None = None
    # A stop of the section guide, which is what the tour is when it is simply
    # started: one per entry of the menu, plus the assistant, so a newcomer is
    # shown every place the app has and nothing twice. The rest are a tab or a
    # capability inside one of those sections; they stay stops — a "what's new"
    # card lands on one and `?tour=<id>` opens one — but the guide does not
    # walk them. A test holds the two lists together.
    core: bool = False


def _has_ledger(_prefs: dict, paths) -> bool:
    # Demo rows are for looking: seeding them is not an import, and reading
    # them as one ticked the import step and hid the start card's next move.
    try:
        return demo.has_real(paths.db)
    except Exception:
        return False  # unreadable/missing ledger reads as "nothing imported"


def _has_watchlist(_prefs: dict, paths) -> bool:
    """Whether this account follows anything yet.

    Reads the list rather than prefs: the watchlist is a YAML file, and it is
    filled by the Watchlist tab, the assistant and the focus examples alike —
    any of which should tick the step off.
    """
    try:
        return bool(load_watchlist(paths.watchlist))
    except Exception:
        return False  # unreadable/missing list reads as "nothing followed"


def _has_ai_key(prefs: dict, _paths=None) -> bool:
    """A BYOK provider key saved to prefs (encrypted).

    The keyless MyBrainStock free chain deliberately does not count: the step is
    about connecting your own provider, which is what lifts the daily cap.
    """
    return any(k.endswith("_key_enc") for k in prefs)


def _has_push(_prefs: dict, paths=None) -> bool:
    """At least one device of this account receives notifications (Web Push)."""
    if paths is None:
        return False
    try:
        return webpush.devices(paths.push) > 0
    except Exception:
        return False  # unreadable/missing subscriptions read as "none"


# The tour, in order. Sequenced as the work actually flows — get the ledger in,
# read what it derives, then the market tools, then the assistant and the
# account — rather than following the nav. The `core` ones are the section
# guide; each is followed by the tabs and capabilities that live inside it.
STEPS: tuple[Step, ...] = (
    Step(id="welcome", icon="waving_hand"),
    Step(
        id="import",
        icon="upload_file",
        page="import_transactions",
        gated=True,
        done=_has_ledger,
        core=True,
    ),
    # Home. The id is the daily card's, which is what the step explained when
    # it was written and what the cards of five releases name; the stop is the
    # page that card opens. Not gated: a guest's Home is a page too.
    Step(id="daily", icon="home", page="", core=True),
    # Allocation, landing on its first tab. The four after it are its tabs.
    Step(
        id="positions",
        icon="pie_chart",
        page="portfolio",
        query={"tab": "positions"},
        core=True,
    ),
    Step(
        id="risk",
        icon="show_chart",
        page="portfolio",
        query={"tab": "risk"},
    ),
    Step(
        id="projection",
        icon="trending_up",
        page="portfolio",
        query={"tab": "projection"},
    ),
    Step(
        id="tax",
        icon="receipt_long",
        page="portfolio",
        query={"tab": "tax"},
        done=lambda prefs, _paths=None: bool(prefs.get("tax_residence")),
    ),
    Step(
        id="income",
        icon="payments",
        page="portfolio",
        query={"tab": "dividends"},
    ),
    Step(id="review", icon="swap_vert", page="review", core=True),
    # Its «Historial» tab: what the read proposed before and what became of
    # it. Was Profile's «Diario» tab.
    Step(
        id="journal",
        icon="history_edu",
        page="review",
        query={"tab": "journal"},
        gated=True,
    ),
    # Mi plan, a page of its own under Portfolio: the plan is its stop, the
    # investor profile its first tab. Both were Profile tabs.
    Step(
        id="plan",
        icon="flag",
        page="plan",
        query={"tab": "goals"},
        gated=True,
        core=True,
        done=lambda prefs, _paths=None: _has_plan(prefs),
    ),
    # Portfolios shared with this account, and (from Settings) the ones it
    # shares. An entry of the menu, so a guide stop of its own.
    Step(id="shared", icon="group", page="shared", gated=True, core=True),
    Step(
        id="investor",
        icon="person",
        page="plan",
        query={"tab": "profile"},
        gated=True,
        done=lambda prefs, _paths=None: userprefs.profile_is_set(prefs),
    ),
    # The rules: the checklist every buy is held to and each holding's exit
    # rules and buy zone, which were the journal's.
    Step(
        id="rules",
        icon="checklist",
        page="plan",
        query={"tab": "rules"},
        gated=True,
    ),
    Step(
        id="today",
        icon="wb_sunny",
        page="today",
        gated=True,
        core=True,
    ),
    Step(id="market", icon="query_stats", page="ticker", core=True),
    # Was a Profile tab; a menu entry of its own now, so a stop of the guide.
    Step(
        id="watchlist",
        icon="visibility",
        page="watchlist",
        gated=True,
        done=_has_watchlist,
        core=True,
    ),
    Step(id="pulse", icon="speed", page="sentiment", core=True),
    Step(id="sector", icon="donut_small", page="sector", core=True),
    Step(id="earnings", icon="calendar_month", page="earnings", core=True),
    Step(id="learn", icon="school", page="learn", core=True),
    Step(
        id="assistant",
        icon="auto_awesome",
        session={"chat_panel_open": True},
        gated=True,
        done=_has_ai_key,
        core=True,
    ),
    # Settings (the `profile` page), on whichever tab it opens. The three
    # after it are its tabs.
    Step(
        id="profile",
        icon="account_circle",
        page="profile",
        gated=True,
        core=True,
    ),
    Step(
        id="notify",
        icon="notifications",
        page="profile",
        session={"profile_tab": "notify"},
        gated=True,
        done=_has_push,
    ),
    # Its own Settings tab: asking about the book from inside Claude, ChatGPT
    # or any other MCP app is somewhere the app could not be reached from at
    # all, and a card at the foot of Preferences was a place nobody went. The
    # id stays "claude", the app it first explained: the October card and
    # stored progress name it. Only where the deploy serves the connector
    # (`visible_steps`).
    Step(
        id="claude",
        icon="hub",
        page="profile",
        session={"profile_tab": "mcp"},
        gated=True,
    ),
    Step(
        id="prefs",
        icon="tune",
        page="profile",
        session={"profile_tab": "prefs"},
        gated=True,
    ),
)


# ------------------------------------------------------------------ releases
@dataclass(frozen=True)
class News:
    """One shipped feature, as one card in the "what's new" modal.

    The modal interrupts someone who came to look at their portfolio, so a
    card has to be somewhere new to go: a new section, page or tab, a screen
    rebuilt under them, or something they could not do at all before. One
    more of a kind that already ships — another broker, another jurisdiction,
    another field — belongs in the existing step's `_body` copy and nowhere
    here. See the update-tutorial skill, which is where that call is made.

    Copy comes from the catalog by convention, keyed off the release version
    and this slug — `tour.news_<version with dots as underscores>_<slug>_title`
    and `_body` — so announcing a feature is one registry line plus its copy in
    every locale. `step` names the tour step that explains it, which is what
    turns an announcement into somewhere to go; a feature whose step this
    deploy does not carry is not announced at all (see `unseen_news`).
    `needs`, when set, is the same gate for a feature whose page ships on
    every deploy but which only works once configured.

    """

    slug: str
    icon: str
    step: str | None = None
    needs: Callable[[], bool] | None = None

    def announced(self, steps: set[str]) -> bool:
        """Whether this deploy has the feature to send a reader to."""
        if self.needs is not None and not self.needs():
            return False
        return self.step is None or self.step in steps


@dataclass(frozen=True)
class Release:
    """One shipped version, as the "what's new" modal pages through it.

    Versions are date-based (`YYYY.MM`) on purpose: the tour's notion of "new"
    is about what the user can see change, which has no relation to the package
    version in pyproject.toml. `items` are the features announced, one card
    each, in the order the modal shows them.
    """

    version: str
    date: str
    items: tuple[News, ...]


def _news_key(version: str, slug: str, part: str) -> str:
    return f"tour.news_{version.replace('.', '_')}_{slug}_{part}"


@dataclass(frozen=True)
class NewsCard:
    """A `News` bound to the release it shipped in — one card of the modal.

    Built by `unseen_news`, which is the only thing that decides how many
    cards an account is owed and in what order.
    """

    version: str
    date: str
    item: News

    @property
    def title_key(self) -> str:
        return _news_key(self.version, self.item.slug, "title")

    @property
    def body_key(self) -> str:
        return _news_key(self.version, self.item.slug, "body")


# Oldest first; the newest entry's version is what an account gets stamped
# with. Add to the end when a release ships — see the update-tutorial skill.
#
# A release is a handful of cards, not a list of the month's work: what a
# returning account has to page through is exactly what is written here. The
# three below were written before that rule and read like a changelog, three
# months of work card by card. They were cut back in September 2026 to the ones
# that are somewhere new to go, dropping the fixes, the polish and the
# "one more broker / jurisdiction / column" items. What those carried is in
# the step copy for their feature, where it is read on the way to the thing
# itself rather than in a card: the tax step names all twelve jurisdictions,
# the import step every broker it reads.
def _connector_open() -> bool:
    from stocks.web.server import connector_open

    return connector_open()


RELEASES: tuple[Release, ...] = (
    Release(
        version="2026.09",
        date="2026-09",
        items=(
            News(slug="tax", icon="receipt_long", step="tax"),
            News(slug="daily", icon="tips_and_updates", step="daily"),
            News(slug="fees", icon="percent", step="income"),
            News(slug="demo", icon="science", step="import"),
            News(slug="pulse", icon="speed", step="pulse"),
            News(slug="profile", icon="tune", step="prefs"),
            News(slug="watchlist", icon="playlist_add", step="watchlist"),
        ),
    ),
    Release(
        version="2026.09.1",
        date="2026-09",
        items=(
            News(slug="voice", icon="mic", step="assistant"),
        ),
    ),
    Release(
        version="2026.09.2",
        date="2026-09",
        items=(
            News(slug="splitfix", icon="call_split", step="import"),
            News(slug="transfers", icon="swap_horiz", step="import"),
            News(slug="sectors", icon="donut_small", step="sector"),
        ),
    ),
    Release(
        version="2026.09.3",
        date="2026-09",
        items=(
            # One card for eight rebuilt screens, not eight cards: to the
            # reader this is one thing — the app looks different. No step:
            # there is no one place to send them, they are already standing
            # in it. The card says where the previous version went.
            News(slug="newapp", icon="rocket_launch"),
        ),
    ),
    Release(
        version="2026.09.4",
        date="2026-09",
        items=(
            News(slug="sector_tech", icon="donut_small", step="sector"),
            News(slug="projection", icon="trending_up", step="projection"),
        ),
    ),
    Release(
        version="2026.09.5",
        date="2026-09",
        items=(
            # One card: each line's analysis is the new thing to do. The card's memory
            # and its new triggers (rate decisions, the tax calendar, results)
            # are the daily step's body, not cards of their own.
            News(slug="daily_more", icon="tips_and_updates", step="daily"),
        ),
    ),
    Release(
        version="2026.09.6",
        date="2026-09",
        items=(
            # A screen rebuilt under the reader: the importer they knew is now
            # four numbered steps with the book in a rail beside them. Nothing
            # it does is new, so no step of its own — the import step's card.
            News(slug="import", icon="upload_file", step="import"),
        ),
    ),
    Release(
        version="2026.09.7",
        date="2026-09",
        items=(
            # One card: a sale simulated through the tax engine is something
            # the app could not do anywhere before. The rest of that change —
            # actions that wait for Confirm, the bull/bear debate, page links
            # under an answer — is the assistant step's body, not cards.
            News(slug="whatif", icon="calculate", step="assistant"),
        ),
    ),
    Release(
        version="2026.10",
        date="2026-10",
        items=(
            # One card: an assistant that carries what the reader told it from
            # one conversation to the next is something it could not do at all.
            # How it learns (asked or in passing), the Undo under the answer,
            # earlier threads brought back and the list in Settings are one
            # capability — the assistant step's body, not cards of their own.
            News(slug="memory", icon="psychology", step="assistant"),
            # One card: a question answered every morning before it is typed
            # is something the card could not do, and the card itself was
            # rebuilt under the reader (Portfolio, alerts, worth a look,
            # routines). The sections and the chart are the daily step's body.
            News(slug="routines", icon="tips_and_updates", step="daily"),
            # One card: reading the book from inside Claude is somewhere the
            # app could not be reached from at all. It is set up and revoked
            # on Profile's Claude tab, so the card hands over to that step; the
            # tools, the drawn view and the consent screen are the step's
            # body, not cards of their own.
            News(slug="claude", icon="hub", step="claude"),
        ),
    ),
    Release(
        version="2026.10.1",
        date="2026-10",
        items=(
            # One card: the ledger could not be corrected anywhere but a wipe
            # and a re-import. The kinds of edit, the book check, the
            # chat's typed yes and the transfers the import now recognises are the
            # assistant and import steps' bodies; Claude editing through the
            # connector is a sentence on the claude card, not a card.
            News(slug="fixbook", icon="build", step="assistant"),
        ),
    ),
    Release(
        version="2026.10.2",
        date="2026-10",
        items=(
            # One card: Home was rebuilt under the reader — its order is now
            # theirs to set, and it opens on the market. The Market strip and
            # the four cards brought over from Portfolio and the Pulse are what
            # the editor offers, so they are this card's body, not cards of
            # their own; the daily step is Home's tour stop.
            News(slug="home", icon="dashboard_customize", step="daily"),
            # One card: the daily card was rebuilt around the reader's brief —
            # what they write decides its sections, edited from the card's own
            # pencil. The sources a line can draw on (events, insiders, exits,
            # indices) are the daily step's body, not cards of their own.
            News(slug="brief", icon="edit_note", step="daily"),
        ),
    ),
    Release(
        version="2026.10.3",
        date="2026-10",
        items=(
            # One card: a coin's page was rebuilt around what a coin is read
            # by — its peak, its cycle, the leverage on it, the reader's own
            # holding. The cells and markers inside those cards are this
            # card's body and the market step's, not cards of their own.
            News(slug="crypto", icon="currency_bitcoin", step="market"),
        ),
    ),
    Release(
        version="2026.10.4",
        date="2026-10",
        items=(
            # One card: a share's page gained a section of its own — what the
            # sell side says, where it puts the price and which way it is
            # revising earnings. The blocks inside it are this card's body and
            # the market step's, not cards of their own.
            News(slug="analysts", icon="query_stats", step="market"),
        ),
    ),
    Release(
        version="2026.10.5",
        date="2026-10",
        items=(
            # A page of its own: the book judged name by name, and outside
            # names weighed beside it. The map, the tax and the typed tickers
            # are this card's body, not cards of their own.
            News(slug="review", icon="swap_vert", step="review"),
        ),
    ),
    Release(
        version="2026.10.6",
        date="2026-10",
        items=(
            # A tab of its own: what the app proposed, kept with its figures
            # and its fate. The ticker header's chip and the chat tool read
            # the same record and are this card's step body, not cards.
            News(slug="journal", icon="history_edu", step="journal"),
            # A page of its own: the day's alerts, news, insiders, comparisons
            # and the market read. Home's briefing card is now its teaser,
            # which is this card's step body, not a card.
            News(slug="today", icon="wb_sunny", step="today"),
        ),
    ),
    Release(
        version="2026.10.7",
        date="2026-10",
        items=(
            # Something the ticker page could not do at all: one listing over
            # the indices, its sector or a rival, in the reader's money. More
            # names or ranges on the card are its step body, not cards.
            News(slug="compare", icon="show_chart", step="market"),
        ),
    ),
    Release(
        version="2026.10.8",
        date="2026-10",
        items=(
            # Something the reader could not do at all: write down, per
            # holding, where they would sell — and have the daily card hold
            # them to it. The panel, the chat card and the card's lines are
            # this card's step body, not cards of their own.
            News(slug="criteria", icon="flag", step="journal"),
        ),
    ),
    Release(
        version="2026.10.9",
        date="2026-10",
        items=(
            # A screen rebuilt under the user: the statement preview in the
            # chat (counts, touch rows with an inline fix, "Open wide" on a
            # computer). The phone header and the failed-turn notice are
            # sentences in the assistant's app-features section, not cards.
            News(slug="chatimport", icon="upload_file", step="assistant"),
        ),
    ),
    Release(
        version="2026.10.10",
        date="2026-10",
        items=(
            # Somewhere new to go: the Learn page, paths of lessons and a
            # glossary, open to a guest.
            News(slug="learn", icon="school", step="learn"),
            # Something they could not see at all before: who is short a
            # share (the EU registers' named holders, FINRA short volume,
            # short interest). The positioning tab, options figures, rating
            # changes and coin on-chain cards are one more of a kind on pages
            # that already have a step: sentences in app-features, no cards.
            News(slug="shorts", icon="trending_down", step="market"),
        ),
    ),
    Release(
        version="2026.10.11",
        date="2026-10",
        items=(
            # Somewhere new to go: the Profile "My plan" tab. Review obeying
            # it (caps, mix notes, new money sized to the contribution) is
            # what the plan does, so it rides on this card, not one of its own.
            News(slug="plan", icon="flag", step="plan"),
            # A capability there was none of: the app reaching a device when
            # an answer is done. Lives on the Notifications tab, so it rides
            # on the notify step rather than a step of its own.
            News(slug="push", icon="notifications_active", step="notify"),
        ),
    ),
    Release(
        version="2026.10.12",
        date="2026-10",
        items=(
            # A capability there was none of: choosing when the daily summary
            # goes out (a time of one's own or the US close), each one kept as
            # a conversation under "Scheduled" in the chat. Rides on the notify
            # step, whose tab links to where the times are set.
            News(slug="scheduled", icon="schedule", step="notify"),
        ),
    ),
    Release(
        version="2026.11",
        date="2026-11",
        items=(
            # A capability there was none of: an answer sent out as a link
            # (amounts hidden by default) that opens the app with the chat on
            # it, for a guest too. Lives in the chat, so it rides on the
            # assistant step.
            News(slug="share", icon="share", step="assistant"),
        ),
    ),
    Release(
        version="2026.11.1",
        date="2026-11",
        items=(
            # A channel there was none of: the week by email on Fridays, to
            # every account with an import and no device needed. It arrives
            # unasked, so the card says where it is switched off: the notify
            # step's tab, which holds the Email card. Held back until the
            # deploy can send: a card for mail that never comes is a promise.
            News(
                slug="email", icon="mail", step="notify", needs=lambda: mail.configured()
            ),
        ),
    ),
    Release(
        version="2026.11.2",
        date="2026-11",
        items=(
            # A line there was none of: what a buy or an add has to meet, held
            # against every move Review proposes and counted on a company's
            # page. It is a block of the plan tab, so it rides on that step.
            # The per-name buy rules beside it are one more kind of the exit
            # rules the journal already holds: a word in its step, no card.
            News(slug="entry", icon="checklist", step="plan"),
        ),
    ),
    Release(
        version="2026.11.3",
        date="2026-11",
        items=(
            # A screen rebuilt under the reader: a company's page now opens
            # on the read (six answers, each a link to its card) under a
            # pinned strip of section tabs, so where things sit has moved.
            # The rest of the rebuild (opinions side by side, rivals filled
            # in, Compare from the book's first day) is a sentence in the
            # market step's knowledge, no card of its own.
            News(slug="ticker", icon="query_stats", step="market"),
            # Sell or add rebuilt: the answer opens the page (the moves in
            # one line beside what they free, take and cost in tax), the
            # verdict split under it, then what to move beside the near
            # misses; the table groups by verdict with the holds folded.
            News(slug="review", icon="swap_vert", step="review"),
            # Sectors rebuilt: chips with each scan's age and the reader's
            # weight replace the select, the reader's own names are placed
            # in the ranking, and ticked rows go to Sell or add together.
            News(slug="sector", icon="donut_small", step="sector"),
        ),
    ),
    Release(
        version="2026.11.4",
        date="2026-11",
        items=(
            # Today rebuilt: the market's read opens the page (a line per
            # topic, the regime dial, a strip of quotes), the book against
            # the index now opens from the book's first day on the same
            # money, and the sections sit in pairs under pill tabs.
            # The rest of the app-wide restyle (Home, Allocation, Import,
            # Profile, Calendar) changed shape, not where things are, and gets
            # no card. Neither does the tax tab's loss-harvest list: the chat
            # already did it, and the section hides when nothing qualifies.
            News(slug="today", icon="wb_sunny", step="today"),
        ),
    ),
    Release(
        version="2026.11.5",
        date="2026-11",
        items=(
            # A holding's own rows, on its page: no screen listed them before
            # (Home shows the book's last five; the chat had to be asked), so
            # reconciling a fund's contributions against a statement had
            # nowhere to go. A section of the ticker page, so the market step.
            News(slug="transactions", icon="receipt_long", step="market"),
        ),
    ),
    Release(
        version="2026.11.6",
        date="2026-11",
        items=(
            # Buying the whole sector instead of a podium name had nowhere to
            # go: each sector page now lists its UCITS ETFs and (in Spain,
            # traspasable) funds with cost, purity, concentration, overlap
            # with the podium and returns in the reader's money. A section of
            # the sector page, so the sector step.
            News(slug="funds", icon="account_balance", step="sector"),
        ),
    ),
    Release(
        version="2026.11.7",
        date="2026-11",
        items=(
            # Home's watchlist card rebuilt under the reader: the collapsible
            # groups became chips, and a «Now» block on top reads the whole
            # list for what needs a look today (buy rule met, an odd move,
            # results this week, a zone getting close). The card lives on
            # Home, so the button lands there, not on the Profile editor.
            News(slug="watchlist", icon="format_list_bulleted", step="daily"),
        ),
    ),
    Release(
        version="2026.11.8",
        date="2026-11",
        items=(
            # Something the journal could not do: every holding at once,
            # heaviest first, with which exit and buy rules it has, which it
            # lacks and which are due a second look, drafted from the row.
            # Shipped in the journal; it is Mi plan's Reglas tab now.
            News(slug="rules", icon="checklist", step="rules"),
        ),
    ),
    Release(
        version="2026.12",
        date="2026-12",
        items=(
            # One card for the whole Profile split: the watchlist, the plan
            # and the investor profile, the journal and what is left of
            # Profile (Settings) each moved to where it belongs. To the reader
            # it is one thing, "where did my Profile go", so one card, sent to
            # Mi plan, the page with the most in it. The guided tour moving to
            # Learn is a line in that step's body, not a card.
            News(slug="split", icon="dashboard_customize", step="plan"),
            # The company page gained a run of cards that answer what the
            # price alone cannot (what results did to it, what it can lose,
            # where it sits, what it prices in). One card, sent to the page's
            # existing step; each card's detail is app-features.md.
            News(slug="deeper", icon="query_stats", step="market"),
            # A page to go to ("Shared portfolios") and a capability that did not
            # exist: letting named people read your book. One card.
            News(slug="shared", icon="group", step="shared"),
        ),
    ),
    Release(
        version="2026.12.1",
        date="2026-12",
        items=(
            # The import rebuilt under the reader: one question per screen
            # where there was a table of everything, and every row can be
            # corrected in place. The new account's first screen is the same
            # flow and is announced to nobody: they have seen no other.
            News(slug="import", icon="upload_file", step="import"),
        ),
    ),
    Release(
        version="2026.12.2",
        date="2026-12",
        items=(
            # Something nobody could do before: show the app without showing
            # what they have. The quick dates, the held ticker's menu and the
            # icon's shortcuts are faster ways to what was there: no card. The
            # card points at the eye itself (`data-news`, `AmountsToggle`).
            News(slug="amounts", icon="visibility_off", step="positions"),
        ),
    ),
)

#: The answers to the first-run wizard's "how did you hear of us" (`Welcome`,
#: `SOURCES`: a card missing here is logged but not kept).
HEARD_FROM = frozenset({
    "friend", "search", "ai", "tiktok", "instagram", "youtube", "x", "forum",
    "other",
})

CURRENT_VERSION = RELEASES[-1].version


# --------------------------------------------------------------- shared state
def _has_searched(prefs: dict) -> bool:
    """Whether this account has ever looked a ticker up in the top bar."""
    return bool(prefs.get("recent_searches"))


def _has_asked(_prefs: dict, paths) -> bool:
    """Whether the reader has put a question to the assistant.

    A turn of theirs, not any turn: the daily briefing and the scheduled
    routines write threads the assistant alone speaks in, and counting those
    took the "ask" chip off Home before the reader had asked anything.
    """
    try:
        book = conversations.load_book(paths.chat)
    except Exception:
        return False
    return any(
        m.get("role") == "user"
        for c in book.get("conversations", [])
        for m in c.get("messages") or []
    )


def _watchlist_is_own(_prefs: dict, paths) -> bool:
    """Whether the watchlist has been touched since it was seeded.

    Compared against the seed text rather than tracked with a flag, so it is
    also true for the accounts that predate this and for one restored from the
    bucket. An account that edits its way back to the exact seed reads as
    untouched, which is a shrug, not a bug.
    """
    try:
        return paths.watchlist.read_text() != accounts.STARTER_WATCHLIST
    except OSError:
        return False


def explore_state(prefs: dict, paths) -> dict[str, bool]:
    """Which of the no-setup-required things this account has actually tried.

    Separate from `setup_state`: those are capabilities to switch on, and
    an account with none of them connected can still do all three of these
    right now — the search, the assistant's free chain and the watchlist
    editor need no key, no import and no statement. On a first visit they are
    the shortest path from "signed in" to "this is useful", which is exactly
    what a checklist of things still to connect fails to say.
    """
    return {
        "search": _has_searched(prefs),
        "ask": _has_asked(prefs, paths),
        "watchlist": _watchlist_is_own(prefs, paths),
    }


def _has_plan(prefs: dict) -> bool:
    """Saved once, by the form or the chat's plan builder."""
    return bool((prefs.get("investor_plan") or {}).get("set"))


def setup_state(prefs: dict, paths, *, signed_in: bool) -> dict[str, bool]:
    """Which connectable capabilities this account has switched on.

    One source of truth for the Home setup card and the tour's per-step
    badges — they used to compute this twice and could disagree. A guest's
    ledger is never read: the guest data dir is shared by every anonymous
    visitor, so whatever sits there is nobody's import.
    """
    return {
        "login": signed_in,
        "import": _has_ledger(prefs, paths) if signed_in else False,
        "plan": _has_plan(prefs) if signed_in else False,
        "ai": _has_ai_key(prefs, paths),
        "notify": _has_push(prefs, paths) if signed_in else False,
    }


@dataclass(frozen=True)
class Gap:
    """One thing this account has not set up, with the page that sets it.

    Copy is `email.gap_<key>` (filled with `args`, real counts from the book)
    and `email.gap_<key>_cta`; `page`/`query` are the app path the button
    opens (`notify.links.page_url`).
    """

    key: str
    page: str
    query: dict[str, str] = field(default_factory=dict)
    args: dict[str, str] = field(default_factory=dict)


#: A ledger whose newest row is older than this reads as not kept up to date.
STALE_LEDGER_DAYS = 30
GAPS_SHOWN = 4


def account_gaps(
    prefs: dict,
    paths,
    *,
    email: str | None = None,
    held: set[str] | None = None,
    unpriced: list[str] | tuple[str, ...] = (),
    today=None,
    lang: str = "en",
) -> list[Gap]:
    """What this account has not configured yet, most consequential first.

    First what makes its own figures wrong (records to fix, names without a
    price, a ledger left behind), then what it is missing out on. At most
    `GAPS_SHOWN`; empty when nothing is missing. Each check fails alone and
    reads as "nothing missing" — a broken check must not nag.

    `held` and `unpriced` come from the caller's book when it has one (the
    weekly email already replayed it); `held` is read here otherwise.
    """
    from datetime import date

    today = today or date.today()
    gaps: list[Gap] = []

    def check(fn) -> None:
        try:
            gap = fn()
        except Exception:  # noqa: BLE001 — one check, one silent miss
            return
        if gap is not None:
            gaps.append(gap)

    rows: list = []
    try:
        from stocks.portfolio.ledger import all_transactions

        rows = demo.without(all_transactions(paths.db))
    except Exception:  # noqa: BLE001 — unreadable ledger reads as empty
        rows = []

    def fixes() -> Gap | None:
        from stocks import loaders
        from stocks.portfolio import doctor
        from stocks.portfolio import held as held_sales

        if not rows:
            return None
        n = len(held_sales.ready(paths.db)) + len(held_sales.reuploads(rows, paths.db))
        n += len(doctor.fixable(rows, resolve=loaders.display_symbol))
        return Gap("fixes", "import_transactions", args={"n": str(n)}) if n else None

    def prices() -> Gap | None:
        if not unpriced:
            return None
        return Gap("unpriced", "ticker", {"ticker": unpriced[0]},
                   {"names": ", ".join(unpriced)})

    def stale() -> Gap | None:
        if not rows:
            return None
        newest = max(date.fromisoformat(r.date[:10]) for r in rows)
        if (today - newest).days <= STALE_LEDGER_DAYS:
            return None
        from stocks.notify.render import date_line

        return Gap("stale", "import_transactions",
                   args={"date": date_line(newest, lang)})

    def plan() -> Gap | None:
        return None if _has_plan(prefs) else Gap("plan", "plan", {"tab": "goals"})

    def rules() -> Gap | None:
        from stocks.chat import journal

        names = held
        if names is None:
            from stocks.views.briefing import held_symbols

            names = held_symbols(paths)
        if not names:
            return None
        live = journal.criteria(journal.load(paths.journal), side="exit")
        ruled = {e.ticker.upper() for e in live}
        bare = sorted(t for t in names if t.upper() not in ruled)
        if not bare:
            return None
        return Gap("rules", "portfolio", {"tab": "positions"},
                   {"n": str(len(bare)), "total": str(len(names))})

    def push() -> Gap | None:
        if _has_push(prefs, paths):
            return None
        return Gap("push", "profile", {"tab": "notify"})

    def tax() -> Gap | None:
        if prefs.get("tax_residence"):
            return None
        return Gap("tax", "portfolio", {"tab": "tax"})

    def investor() -> Gap | None:
        if (prefs.get("investor_profile") or {}).get("set"):
            return None
        return Gap("investor", "plan", {"tab": "profile"})

    def connector() -> Gap | None:
        if not email or not _connector_open():
            return None
        from stocks.connector import store

        if store.ledger().grants_for(email):
            return None
        return Gap("claude", "profile", {"tab": "mcp"})

    for fn in (fixes, prices, stale, plan, rules, push, tax, investor, connector):
        if len(gaps) >= GAPS_SHOWN:
            break
        check(fn)
    return gaps


def visible_steps() -> tuple[Step, ...]:
    """The steps this deploy serves.

    Every step ships on every deploy but `claude`, which needs the connector
    (`_connector_open`). Filtered here, once, rather than at each call site —
    and a "what's new" card pointing at a step this drops is dropped with it.
    """
    if _connector_open():
        return STEPS
    return tuple(s for s in STEPS if s.id != "claude")


def by_id(step_id: str) -> Step | None:
    return next((s for s in STEPS if s.id == step_id), None)


# The most "what's new" cards one visit deals, however long the account was
# away: the modal stands between the reader and their portfolio.
NEWS_MAX = 3


def unseen_releases(prefs: dict) -> tuple[Release, ...]:
    """Releases newer than the version this account was last shown.

    Compared by position in RELEASES, not by parsing the version string: the
    list is the ordering, and an unknown stamp (a downgrade, a hand-edited
    prefs.json) reads as "show everything" rather than crashing.
    """
    seen = prefs.get(PREF_SEEN_VERSION)
    versions = [r.version for r in RELEASES]
    if seen not in versions:
        return RELEASES
    return RELEASES[versions.index(seen) + 1 :]


def unseen_news(prefs: dict, *, limit: int | None = NEWS_MAX
                ) -> tuple[NewsCard, ...]:
    """The features shipped since this account's stamp, newest first, at most
    `limit` of them (`NEWS_MAX`; None for every one).

    The modal pages through these one card at a time. Without a cap, how much
    a returning account read was how much shipped while it was away, and an
    account back after months opened the app on twenty cards before its own
    portfolio. So it gets the newest few; closing the modal stamps it current
    (`/onboarding/seen`), and the older ones are never dealt. What they
    announced is still in the tour, on the step each one pointed at.

    A card whose step is not in `visible_steps()` is dropped before the cap: a
    deploy that does not carry the feature must not announce it, nor spend a
    place on it. A card with no step at all (something with no tour stop of
    its own) is always shown.
    """
    shown = {s.id for s in visible_steps()}
    cards = tuple(
        NewsCard(version=rel.version, date=rel.date, item=item)
        for rel in reversed(unseen_releases(prefs))
        for item in rel.items
        if item.announced(shown)
    )
    return cards if limit is None else cards[:limit]


def newcomer(prefs: dict, paths) -> bool:
    """Whether this account is still being shown round the app.

    No book of its own yet, or the section guide still on offer. Decided from
    the account's state rather than from the stamp: the welcome stamps an
    account as soon as it is answered, so by the stamp a newcomer was a
    returning reader from its first day on, and every release since opened
    "what's new" on someone who had not seen what was old.
    """
    return bool(prefs.get(PREF_OFFER)) or not _has_ledger(prefs, paths)


def news_for(prefs: dict, paths) -> tuple[NewsCard, ...]:
    """The "what's new" cards this account is dealt now: `unseen_news`, and
    none at all for a newcomer. Leaving that state (`guide_answered`,
    `first_book`) catches the account up, so what it was spared stays spared."""
    return () if newcomer(prefs, paths) else unseen_news(prefs)
