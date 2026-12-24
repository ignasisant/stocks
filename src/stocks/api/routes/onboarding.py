"""The guided tour and "what's new", as data for the shell to draw.

`web/onboarding.py` is the registry — which steps exist, which releases
shipped, and whether this account has each capability switched on. This router
serves it. Nothing here draws anything, and nothing here decides what is worth
announcing: `CLAUDE.md` sets that bar and the registry is where it is applied.

Copy is not sent. Every step and every card names its catalog keys
(`tour.<id>_title`, `tour.news_<version>_<slug>_body`), and the client already
has the catalog from `/i18n/{lang}` — shipping the strings here would be a
second copy that is stale in whichever language the reader picked.

The stamp is a write, and a real one: it is what stops the modal interrupting
the same account twice. So it is `Writer` like every other write — a bearer
token could otherwise mark an account as having read an announcement it never
saw, which is a small lie the account can never get back.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from stocks import accounts, i18n, learn, obs, userprefs
from stocks.api.deps import Account, Writer
from stocks.api.security import Who
from stocks.web import onboarding

router = APIRouter(prefix="/onboarding", tags=["onboarding"])


class TourStep(BaseModel):
    """One stop on the tour, with where it lands and whether it is switched on."""

    id: str
    icon: str
    # The page's URL path — "" is the default page, served at the root. Null
    # for a step whose target is not a page at all (the assistant panel).
    path: str | None = None
    params: dict[str, str] = {}
    # State the step wants seeded on arrival, in the registry's own words —
    # `profile_tab`, `chat_panel_open`. Deliberately not translated into query
    # parameters here: the shell puts the Profile tab in `?tab=` and opens
    # the drawer itself, so the encoding is the front end's business and the
    # intent is the API's. A client that ignores this lands on the right page
    # and the wrong tab.
    session: dict[str, str] = {}
    gated: bool = Field(
        description="Target sits behind a login; a guest reads the step anyway."
    )
    done: bool | None = Field(
        description=(
            "Whether this account has the capability switched on. Null for a "
            "step that is nothing to switch on — a page is a page, and a tick "
            "beside one would be a claim about nothing."
        )
    )
    core: bool = Field(
        description=(
            "A stop of the section guide, which is what the tour walks when "
            "it is simply started: one per menu entry, plus the assistant. "
            "The others are reached from a card or a deep link."
        )
    )
    title_key: str
    body_key: str
    cta_key: str | None = Field(
        description="Set only where the generic 'take me there' is not the label."
    )


class NewsCard(BaseModel):
    """One thing that shipped, as one card of the what's-new modal."""

    version: str
    date: str
    slug: str
    icon: str
    step: str | None = Field(
        description="The step that explains it; the card's button goes there."
    )
    title_key: str
    body_key: str


class Onboarding(BaseModel):
    version: str = Field(description="The newest release in the registry.")
    seen_version: str | None = Field(
        description="What this account was last shown; null for a new account."
    )
    tour_done: bool
    steps: list[TourStep]
    news: list[NewsCard] = Field(
        description=(
            "Everything shipped since this account's stamp, newest first — one "
            "card per feature. Empty for an account that is caught up, and "
            "for a newcomer: no book yet, or the section guide still on offer."
        )
    )
    signed_in: bool = Field(
        description=(
            "Whether the caller is a signed-in account rather than a guest "
            "reading the shared demo book. Mirrors `setup.login`, and is here "
            "on its own so a client gating the tour's locked steps need not "
            "read it out of the setup card."
        )
    )
    setup: dict[str, bool] = Field(
        description=(
            "What the account has switched on, by capability: `login`, "
            "`import`, `plan`, `ai`, `notify`. Home's start card counts the "
            "first two as its steps and marks the rest optional; Profile "
            "counts them all."
        )
    )
    explore: dict[str, bool] = Field(
        description="The three that need no setup: search, ask, watchlist."
    )


class Seen(BaseModel):
    """Stamp the account as caught up, and optionally as done with the tour."""

    model_config = {"extra": "forbid"}

    done: bool | None = None
    walked: bool | None = Field(
        default=None,
        description=(
            "The section guide was answered: walked to its end, skipped, or "
            "its Home offer turned down. Withdraws the offer and retires the "
            "tour, whatever `done` says."
        ),
    )
    finished: bool | None = Field(
        default=None,
        description=(
            "The section guide was walked to its last stop, not skipped. "
            "Answers it as `walked` does, and strikes the first-visit tips of "
            "the pages it stopped on: the guide already said what they say."
        ),
    )


def _step(step: onboarding.Step, prefs: dict, paths) -> TourStep:
    return TourStep(
        id=step.id,
        icon=step.icon,
        path=step.page,
        params=dict(step.query or {}),
        session={k: str(v) for k, v in (step.session or {}).items()},
        gated=step.gated,
        done=None if step.done is None else bool(step.done(prefs, paths)),
        core=step.core,
        title_key=f"tour.{step.id}_title",
        body_key=f"tour.{step.id}_body",
        cta_key=(
            f"tour.{step.id}_cta"
            if i18n.has(f"tour.{step.id}_cta")
            else None
        ),
    )


@router.get("", response_model=Onboarding, summary="The tour, and what is new")
def state(account: Account, caller: Who) -> Onboarding:
    """Everything a client needs to draw the tour and the what's-new modal.

    One call because the two are one registry and one account state: a client
    that fetched the steps and the cards separately could draw a card pointing
    at a step this deploy does not carry.
    """
    prefs = accounts.load_prefs(account.prefs)
    steps = onboarding.visible_steps()
    signed_in = caller.kind != "guest"
    return Onboarding(
        version=onboarding.CURRENT_VERSION,
        seen_version=prefs.get(onboarding.PREF_SEEN_VERSION),
        tour_done=bool(prefs.get(onboarding.PREF_DONE)),
        steps=[_step(s, prefs, account) for s in steps],
        news=[
            NewsCard(
                version=card.version,
                date=card.date,
                slug=card.item.slug,
                icon=card.item.icon,
                step=card.item.step,
                title_key=card.title_key,
                body_key=card.body_key,
            )
            for card in onboarding.news_for(prefs, account)
        ],
        signed_in=signed_in,
        # Reported from the real caller. This route is guest-open, and it used
        # to answer `signed_in=True` unconditionally — so an anonymous visitor
        # saw "Google sign-in ✓ Active" on the setup card of a demo book. A
        # token caller names an account that exists, which is what the tick
        # means; only a guest has no sign-in to report.
        setup=onboarding.setup_state(prefs, account, signed_in=signed_in),
        explore=onboarding.explore_state(prefs, account),
    )


@router.post("/seen", response_model=Onboarding, summary="Mark it read")
def seen(body: Seen, account: Writer, caller: Who) -> Onboarding:
    """Stamp this account as caught up with the current release.

    Every way out of the modal stamps it — finishing, dismissing, closing —
    because the card was interrupting somebody who came to look at their
    portfolio, and showing it a second time is worse than not showing it at
    all. `done` additionally retires the guided tour, which is what stops it
    auto-opening on later sessions; the first-run wizard sends it once
    answered (its last screen reached), not when it opens, so it stays owed
    across reloads until then.

    `walked` is the section guide answered — finished, skipped, or its Home
    offer turned down. It is a field of this route rather than a setting so
    that the offer cannot be withdrawn without the stamp: an account that said
    "not now" and was left on an old stamp would be dealt, on its next visit,
    every card it had been spared while it was new. `finished` is the first
    of those three, and the only one that also strikes page tips.
    """
    if body.walked or body.finished:
        onboarding.guide_answered(account.prefs, finished=bool(body.finished))
        return state(account, caller)
    changes: dict = {onboarding.PREF_SEEN_VERSION: onboarding.CURRENT_VERSION}
    if body.done is not None:
        changes[onboarding.PREF_DONE] = body.done
    accounts.update_prefs(account.prefs, changes)
    return state(account, caller)


# ---------------------------------------------------------------- the start


class StartAt(BaseModel):
    """Which of the two first screens a new account is on."""

    model_config = {"extra": "forbid"}

    to: Literal["gate", "lite", "look"] = Field(
        description=(
            "`lite` is \"I don't invest yet\", `look` \"let me look around first\" "
            "from somebody who does: both open the smaller app, and the log tells "
            "them apart. `gate` goes back to the import."
        )
    )


class Started(BaseModel):
    start: Literal["gate", "lite"] | None = Field(
        description="Null when the whole app is open: a book, or an older account."
    )


@router.post("/start", response_model=Started, summary="Import first, or look around")
def choose_start(body: StartAt, account: Writer) -> Started:
    """Open the lessons, watchlist and tickers without a book, or go back."""
    stored = onboarding.choose_start(
        account.prefs, "gate" if body.to == "gate" else "lite")
    now = onboarding.start(stored, account.db)
    obs.event("start.chosen", to=body.to, start=now or "open")
    return Started.model_validate({"start": now})


# ------------------------------------------------------------ first-run wizard
# What the full-screen first-run flow (`Welcome`) tells the log: which screen a
# newcomer saw, and whether they answered it, skipped it or finished. It is the
# only way to learn who the audience is — language, residence, whether they use
# an AI — and where they leave. `stocks logs wizard` reads it back.

WizardStep = Literal[
    "lang", "you", "residence", "source", "ai", "which", "connect", "memo", "review",
    "risk", "horizon", "knowledge", "focus", "constraints", "notes", "done", "all",
]

#: The longest honest answer: every interest ticked, joined by commas.
WIZARD_VALUE_MAX = len(",".join(userprefs.PROFILE_FOCUS))


class WizardEvent(BaseModel):
    """One thing that happened on one screen of the first-run wizard."""

    model_config = {"extra": "forbid"}

    step: WizardStep
    action: Literal["shown", "answered", "skipped", "finished"]
    value: str | None = Field(
        default=None,
        max_length=WIZARD_VALUE_MAX,
        pattern=r"^[a-z0-9_,.-]*$",
        description=(
            "The answer, as a closed token (a language code, `yes`, `claude`, "
            "`balanced`, interests joined by commas). Never free text: the "
            "pasted memory and the notes are not sent, and the pattern refuses "
            "anything that looks like prose."
        ),
    )
    ms: int | None = Field(
        default=None, ge=0, le=3_600_000,
        description="Milliseconds the screen was open before this action.",
    )


@router.post("/wizard", status_code=status.HTTP_204_NO_CONTENT,
             summary="Note a step of the first-run wizard")
def wizard(body: WizardEvent, account: Writer) -> None:
    """Log `wizard.step`. Only "how did you hear of us" is also kept on the
    account: the log is gone in 30 days, and that answer is asked once."""
    obs.event("wizard.step", step=body.step, action=body.action,
              value=body.value, ms=body.ms)
    if (body.step == "source" and body.action == "answered"
            and body.value in onboarding.HEARD_FROM):
        accounts.update_prefs(account.prefs, {"heard_from": body.value})


# ------------------------------------------------------------ first-visit tips
# A newcomer's "how this page works", one per page (`onboarding.TIPS`). Whether
# a page still owes one rides `/prefs` (`page_tips`), so deciding costs no
# request; only a tip actually drawn asks here, for its lesson's title.


class TipLesson(BaseModel):
    id: str
    title: str
    minutes: int


class Tip(BaseModel):
    page: str
    lines: int = Field(description="Copy lines, `tour.tip_<page>_1` onwards.")
    lesson: TipLesson | None = Field(
        description="The lesson that explains the page; null when none does."
    )


class TipsOwed(BaseModel):
    page_tips: list[str] = Field(description="Pages still owed their tip.")


def _tip_page(screen: str) -> onboarding.Tip:
    tip = onboarding.TIPS.get(screen)
    if tip is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no tip for page {screen!r}")
    return tip


# The path names the page `screen`: `page` is a paging word every list route
# reserves (`test_paging_is_limit_offset_everywhere`).


@router.get("/tips/{screen}", response_model=Tip, summary="One page's first-visit tip")
def tip(
    screen: str, lang: Annotated[str, Query(min_length=2, max_length=8)] = "en"
) -> Tip:
    found = _tip_page(screen)
    lesson = learn.lesson(found.lesson, lang) if found.lesson else None
    return Tip(
        page=screen,
        lines=found.lines,
        lesson=None if lesson is None else TipLesson(
            id=lesson.id, title=lesson.title, minutes=lesson.minutes
        ),
    )


@router.post("/tips/{screen}", response_model=TipsOwed, summary="Mark a page's tip read")
def tip_read(screen: str, account: Writer) -> TipsOwed:
    """"Got it": this page's tip is not shown again, on any device."""
    _tip_page(screen)
    return TipsOwed(page_tips=onboarding.tip_seen(account.prefs, screen))


# ----------------------------------------------------------- page spotlight walks
# One page's "here is how it is used", walked once per account with the page
# dimmed and its parts ringed in turn (`onboarding.PAGE_TOURS`). The steps are
# the page's own, in the frontend; whether the walk is still owed rides
# `/prefs` (`page_tours_seen`), so only the closing write asks here.


class ToursSeen(BaseModel):
    page_tours_seen: list[str] = Field(description="Pages whose walk is done.")


@router.post(
    "/page-tours/{screen}", response_model=ToursSeen, summary="Mark a page's walk done"
)
def page_tour_seen(screen: str, account: Writer) -> ToursSeen:
    """Walked to its end or closed: this page's walk is not offered again, on
    any device. The reader can still open it by hand from the page's header."""
    if screen not in onboarding.PAGE_TOURS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no walk for page {screen!r}")
    return ToursSeen(page_tours_seen=onboarding.tour_seen(account.prefs, screen))
