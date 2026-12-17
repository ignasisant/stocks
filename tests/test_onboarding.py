"""The guided tour (stocks.web.onboarding) — registry and per-account state.

The module is data: the shell draws the tour, the "what's new" modal and the
walkthrough from what `api/routes/onboarding.py` and `api/routes/guide.py`
serve, and those routes are tested in test_api_onboarding.py and
test_api_guide.py. What is worth a test here:

* the **registry** has to stay consistent with the rest of the repo — every
  step lands on a page the shell answers, every release must point at real
  steps, and every step and release item must have copy in every shipped
  language. Those are exactly the mistakes a hand-edited registry (or the
  update-tutorial skill) makes, and they surface as a raw `tour.foo_body` key
  on screen.
* **`setup_state`** is shared with the Home setup card, so a change in one
  place must not silently move the other.
* **`unseen_news`** decides what a returning account is shown, which involves
  the release list and the persisted stamp — easy to get wrong and invisible
  until someone signs in for the first time.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from stocks import accounts, i18n, learn, navigation
from stocks.chat import conversations
from stocks.web import onboarding

LOCALES = Path(__file__).resolve().parents[1] / "src" / "stocks" / "web" / "locales"


def _catalog(lang: str) -> dict[str, str]:
    return json.loads((LOCALES / lang / "tour.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ registry
def test_step_ids_are_unique():
    ids = [s.id for s in onboarding.STEPS]
    assert len(ids) == len(set(ids))


def test_every_step_lands_on_a_page_the_shell_serves():
    """A typo'd path only fails when the user clicks "take me there", and then
    as a 404 on the server rather than as anything a test would see.

    Checked over `visible_steps()`, not `STEPS`: a step whose feature is not
    built into this deploy is filtered out before anyone can click it.
    """
    missing = [
        s.id
        for s in onboarding.visible_steps()
        if s.page and s.page not in navigation.SHELL_PATHS
    ]
    assert not missing, f"steps pointing at no shell page: {missing}"


def test_home_is_the_root_path_and_a_pageless_step_says_so():
    """The shell serves Home at "", so the tour must say "" or it would
    navigate to Home from Home; None is a step that goes nowhere at all."""
    assert onboarding.by_id("daily").page == ""
    assert onboarding.by_id("positions").page == "portfolio"
    assert onboarding.by_id("welcome").page is None
    assert onboarding.by_id("assistant").page is None


def test_the_guide_stops_once_at_every_section_of_the_menu():
    """Started plainly, the tour shows a newcomer round the app: one stop per
    entry of the menu and one for the assistant, which is a panel and not a
    page. A section added to the menu without a stop is a place the guide
    never mentions; two stops on one section is the long walk coming back."""
    core = [s for s in onboarding.STEPS if s.core]
    pages = [s.page for s in core if s.page is not None]
    assert sorted(pages) == sorted(d.path for d in navigation.DESTINATIONS)
    assert [s.id for s in core if s.page is None] == ["assistant"]
    # The import everything derives from comes first.
    assert core[0].id == "import"


def test_every_stop_of_the_guide_ships_on_every_deploy():
    """A stop a deploy filters out would leave the guide a section short."""
    shown = {s.id for s in onboarding.visible_steps()}
    assert all(s.id in shown for s in onboarding.STEPS if s.core)


def test_releases_reference_real_steps():
    unknown = [
        (r.version, item.slug)
        for r in onboarding.RELEASES
        for item in r.items
        if item.step is not None and onboarding.by_id(item.step) is None
    ]
    assert not unknown, f"announced features naming no step: {unknown}"


def test_news_slugs_are_unique_within_a_release():
    """The slug is half the copy key, so a duplicate silently shows one
    feature's card twice and never shows the other's."""
    dupes = [
        r.version
        for r in onboarding.RELEASES
        if len({i.slug for i in r.items}) != len(r.items)
    ]
    assert not dupes, f"releases with a repeated news slug: {dupes}"


def test_current_version_is_the_last_release():
    assert onboarding.CURRENT_VERSION == onboarding.RELEASES[-1].version


@pytest.mark.parametrize("lang", sorted(i18n.LANGUAGES))
def test_every_step_has_copy(lang):
    cat = _catalog(lang)
    missing = [
        key
        for s in onboarding.STEPS
        for key in (f"tour.{s.id}_title", f"tour.{s.id}_body")
        if key not in cat
    ]
    assert not missing, f"{lang}: steps with no copy: {missing}"


@pytest.mark.parametrize("lang", sorted(i18n.LANGUAGES))
def test_every_announced_feature_has_copy(lang):
    """Every card the news modal can page to needs a title and a body: it
    shows one feature at a time, so a missing key is the whole card."""
    cat = _catalog(lang)
    missing = [
        key
        for r in onboarding.RELEASES
        for item in r.items
        for key in (
            onboarding.NewsCard(r.version, r.date, item).title_key,
            onboarding.NewsCard(r.version, r.date, item).body_key,
        )
        if key not in cat
    ]
    assert not missing, f"{lang}: announced features with no copy: {missing}"


# A card interrupts someone who came to look at their portfolio: a heading and
# one sentence saying what to go and do. The how lives on the step it points at.
NEWS_TITLE_MAX = 40
NEWS_BODY_MAX = 120


@pytest.mark.parametrize("lang", sorted(i18n.LANGUAGES))
def test_news_cards_are_short(lang):
    cat = _catalog(lang)
    long = [
        f"{key} ({len(cat[key])})"
        for r in onboarding.RELEASES
        for item in r.items
        for key, cap in (
            (onboarding.NewsCard(r.version, r.date, item).title_key, NEWS_TITLE_MAX),
            (onboarding.NewsCard(r.version, r.date, item).body_key, NEWS_BODY_MAX),
        )
        if len(cat.get(key, "")) > cap
    ]
    assert not long, f"{lang}: news copy over its cap: {long}"


# A step is read in a popover on the way to the page: what it is and the one
# thing to do there. The full description is web/knowledge/app-features.md,
# which the chat searches.
STEP_BODY_MAX = 220


@pytest.mark.parametrize("lang", sorted(i18n.LANGUAGES))
def test_tour_steps_are_short(lang):
    cat = _catalog(lang)
    long = [
        f"{s.id} ({len(cat[key])})"
        for s in onboarding.STEPS
        if len(cat.get(key := f"tour.{s.id}_body", "")) > STEP_BODY_MAX
    ]
    assert not long, f"{lang}: step copy over {STEP_BODY_MAX} chars: {long}"


def test_catalog_has_no_copy_for_news_that_is_gone():
    """Same trap as an orphaned step: a release item that was renamed leaves
    its old copy translated in every locale and nothing pointing at it."""
    live = {
        key
        for r in onboarding.RELEASES
        for item in r.items
        for key in (
            onboarding.NewsCard(r.version, r.date, item).title_key,
            onboarding.NewsCard(r.version, r.date, item).body_key,
        )
    }
    # `tour.news_<YYYY>_<MM>_…` is the card namespace; the modal's own chrome
    # (tour.news_title, tour.news_progress) shares the prefix and is not copy
    # for a feature.
    orphans = sorted(
        key
        for key in _catalog(i18n.DEFAULT_LANG)
        if re.fullmatch(r"tour\.news_\d{4}_\d{2}_.+_(title|body)", key)
        and key not in live
    )
    assert not orphans, f"copy for features no longer announced: {orphans}"


def test_catalog_has_no_copy_for_steps_that_are_gone():
    """Orphaned copy is how a renamed step goes unnoticed: the old block stays
    translated, the new one falls back to the raw key."""
    ids = {s.id for s in onboarding.STEPS}
    orphans = sorted(
        key
        for key in _catalog(i18n.DEFAULT_LANG)
        if key.endswith("_body")
        # The release cards own the `tour.news_*` half of the namespace, and
        # have their own orphan check above.
        and not key.startswith("tour.news_")
        and key.removeprefix("tour.").removesuffix("_body") not in ids
    )
    assert not orphans, f"copy for steps no longer in the registry: {orphans}"



# ---------------------------------------------------------------- setup_state
def _paths(tmp_path: Path) -> SimpleNamespace:
    """The three files the predicates read, none of which exist yet."""
    return SimpleNamespace(
        db=tmp_path / "ledger.db",
        watchlist=tmp_path / "watchlist.yaml",
        chat=tmp_path / "chat.json",
        push=tmp_path / "push.json",
    )


def test_setup_state_reads_the_capabilities(monkeypatch, tmp_path):
    monkeypatch.setattr(onboarding, "_has_ledger", lambda prefs, paths: True)
    monkeypatch.setattr(onboarding.webpush, "devices", lambda path: 1)
    state = onboarding.setup_state(
        {"anthropic_key_enc": "…", "investor_plan": {"set": True}},
        _paths(tmp_path),
        signed_in=True,
    )
    assert state == {"login": True, "import": True, "plan": True, "ai": True,
                     "notify": True}


def test_the_start_cards_plan_is_the_tours_plan_step(tmp_path):
    step = onboarding.by_id("plan")
    for prefs in (
        {}, {"investor_plan": {"set": False}}, {"investor_plan": {"set": True}}
    ):
        state = onboarding.setup_state(prefs, _paths(tmp_path), signed_in=True)
        assert state["plan"] is step.done(prefs)


def test_setup_state_for_a_guest_has_nothing_switched_on(monkeypatch, tmp_path):
    monkeypatch.setattr(onboarding, "_has_ledger", lambda prefs, paths: True)
    monkeypatch.setattr(onboarding.webpush, "devices", lambda path: 1)
    state = onboarding.setup_state({}, _paths(tmp_path), signed_in=False)
    # The ledger check is skipped for a guest on purpose — the guest data dir
    # is shared, so its starter ledger is nobody's import.
    assert state["login"] is False and state["import"] is False
    assert state["plan"] is False and state["notify"] is False


def test_notifications_are_on_with_a_device_and_the_tour_step_agrees(
    monkeypatch, tmp_path
):
    paths = _paths(tmp_path)
    assert onboarding.setup_state({}, paths, signed_in=True)["notify"] is False
    monkeypatch.setattr(onboarding.webpush, "devices", lambda path: 2)
    assert onboarding.setup_state({}, paths, signed_in=True)["notify"] is True
    assert onboarding.by_id("notify").done({}, paths) is True
    # No account files to read: nothing is switched on.
    assert onboarding.by_id("notify").done({}, None) is False


def test_setup_state_ignores_the_keyless_free_chain(monkeypatch, tmp_path):
    monkeypatch.setattr(onboarding, "_has_ledger", lambda prefs, paths: False)
    state = onboarding.setup_state({}, _paths(tmp_path), signed_in=True)
    assert state["ai"] is False


def test_unreadable_ledger_reads_as_nothing_imported(tmp_path):
    paths = _paths(tmp_path)
    paths.db.write_text("this is not a sqlite database")
    assert onboarding._has_ledger({}, paths) is False


def test_a_missing_ledger_reads_as_nothing_imported(tmp_path):
    assert onboarding._has_ledger({}, _paths(tmp_path)) is False


# ----------------------------------------------------------------- releases
# ---------------------------------------------------------------- account_gaps


def _gap_paths(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(**vars(_paths(tmp_path)), journal=tmp_path / "journal.json")


def _keys(gaps) -> list[str]:
    return [g.key for g in gaps]


def test_gaps_lead_with_what_makes_the_figures_wrong(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding, "_connector_open", lambda: False)
    gaps = onboarding.account_gaps({}, _gap_paths(tmp_path), held={"AAPL", "KO"},
                                   unpriced=["ORGN", "SLP"])
    assert _keys(gaps) == ["unpriced", "plan", "rules", "push"]
    assert gaps[0].args == {"names": "ORGN, SLP"}
    assert gaps[0].query == {"ticker": "ORGN"}
    assert gaps[2].args == {"n": "2", "total": "2"}
    assert len(gaps) == onboarding.GAPS_SHOWN


def test_a_gap_goes_once_it_is_set_up(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding, "_connector_open", lambda: False)
    monkeypatch.setattr(onboarding.webpush, "devices", lambda path: 1)
    prefs = {"investor_plan": {"set": True}, "tax_residence": "ES",
             "investor_profile": {"set": True}}
    assert onboarding.account_gaps(prefs, _gap_paths(tmp_path), held=set()) == []
    del prefs["tax_residence"]
    assert _keys(onboarding.account_gaps(prefs, _gap_paths(tmp_path), held=set())) == [
        "tax"]


def test_the_claude_gap_needs_the_connector_and_an_address(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding.webpush, "devices", lambda path: 1)
    prefs = {"investor_plan": {"set": True}, "tax_residence": "ES",
             "investor_profile": {"set": True}}
    monkeypatch.setattr(onboarding, "_connector_open", lambda: True)
    from stocks.connector import store

    monkeypatch.setattr(store, "ledger", lambda: SimpleNamespace(
        grants_for=lambda email: []))
    paths = _gap_paths(tmp_path)
    assert onboarding.account_gaps(prefs, paths, held=set()) == []
    gaps = onboarding.account_gaps(prefs, paths, held=set(), email="a@example.com")
    assert _keys(gaps) == ["claude"]


def test_a_broken_check_reads_as_nothing_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding, "_connector_open", lambda: False)
    monkeypatch.setattr(onboarding.webpush, "devices", lambda path: 1)

    def broken(prefs):
        raise RuntimeError("bad prefs")

    monkeypatch.setattr(onboarding, "_has_plan", broken)
    prefs = {"tax_residence": "ES", "investor_profile": {"set": True}}
    assert onboarding.account_gaps(prefs, _gap_paths(tmp_path), held=set()) == []


def test_unseen_releases_are_everything_for_a_new_account():
    assert onboarding.unseen_releases({}) == onboarding.RELEASES


def test_unseen_releases_are_nothing_once_stamped_current():
    prefs = {onboarding.PREF_SEEN_VERSION: onboarding.CURRENT_VERSION}
    assert onboarding.unseen_releases(prefs) == ()


def test_unseen_releases_are_the_tail_after_the_stamp(monkeypatch):
    releases = (
        onboarding.Release(version="1.0", date="2026-01", items=()),
        onboarding.Release(version="1.1", date="2026-02", items=()),
        onboarding.Release(version="1.2", date="2026-03", items=()),
    )
    monkeypatch.setattr(onboarding, "RELEASES", releases)
    got = onboarding.unseen_releases({onboarding.PREF_SEEN_VERSION: "1.0"})
    assert [r.version for r in got] == ["1.1", "1.2"]


def test_an_unknown_stamp_shows_everything(monkeypatch):
    """A downgrade or a hand-edited prefs.json must not crash the app."""
    prefs = {onboarding.PREF_SEEN_VERSION: "not-a-version"}
    assert onboarding.unseen_releases(prefs) == onboarding.RELEASES


# ---------------------------------------------------------------- news cards

# What the modal actually pages through: one card per announced feature, so
# how much a returning account reads is how much shipped while it was away.


def test_news_copy_keys_are_built_from_the_version_and_slug():
    card = onboarding.NewsCard(
        "2026.10", "2026-10", onboarding.News(slug="thing", icon="rocket")
    )
    assert card.title_key == "tour.news_2026_10_thing_title"
    assert card.body_key == "tour.news_2026_10_thing_body"


def test_unseen_news_is_one_card_per_feature_newest_release_first(monkeypatch):
    releases = (
        onboarding.Release(
            version="1.0", date="2026-01",
            items=(onboarding.News(slug="old", icon="x"),),
        ),
        onboarding.Release(
            version="1.1", date="2026-02",
            items=(
                onboarding.News(slug="a", icon="x"),
                onboarding.News(slug="b", icon="x"),
            ),
        ),
    )
    monkeypatch.setattr(onboarding, "RELEASES", releases)
    cards = onboarding.unseen_news({})
    assert [(c.version, c.item.slug) for c in cards] == [
        ("1.1", "a"), ("1.1", "b"), ("1.0", "old"),
    ]


def test_unseen_news_stops_at_the_stamp(monkeypatch):
    releases = (
        onboarding.Release(
            version="1.0", date="2026-01",
            items=(onboarding.News(slug="old", icon="x"),),
        ),
        onboarding.Release(
            version="1.1", date="2026-02",
            items=(onboarding.News(slug="new", icon="x"),),
        ),
    )
    monkeypatch.setattr(onboarding, "RELEASES", releases)
    prefs = {onboarding.PREF_SEEN_VERSION: "1.0"}
    assert [c.item.slug for c in onboarding.unseen_news(prefs)] == ["new"]


def test_unseen_news_drops_a_feature_this_deploy_does_not_carry(monkeypatch):
    """A step filtered out of `visible_steps()` is a page that is not in the
    nav — announcing it would send the reader to a wall."""
    releases = (
        onboarding.Release(
            version="1.0", date="2026-01",
            items=(
                onboarding.News(slug="here", icon="x", step="welcome"),
                onboarding.News(slug="absent", icon="x", step="import"),
                onboarding.News(slug="stepless", icon="x"),
            ),
        ),
    )
    monkeypatch.setattr(onboarding, "RELEASES", releases)
    monkeypatch.setattr(
        onboarding, "visible_steps", lambda: (onboarding.by_id("welcome"),)
    )
    got = [c.item.slug for c in onboarding.unseen_news({})]
    # A card with no step of its own is not gated on one.
    assert got == ["here", "stepless"]


def _many_releases(monkeypatch) -> None:
    releases = tuple(
        onboarding.Release(
            version=f"1.{n}", date=f"2026-{n + 1:02d}",
            items=tuple(onboarding.News(slug=f"r{n}{x}", icon="x")
                        for x in "ab"),
        )
        for n in range(5)
    )
    monkeypatch.setattr(onboarding, "RELEASES", releases)


def test_unseen_news_deals_a_long_absence_only_the_newest_few(monkeypatch):
    """Back after ten features shipped: the newest NEWS_MAX, not ten cards
    between the reader and their portfolio."""
    _many_releases(monkeypatch)
    got = [c.item.slug for c in onboarding.unseen_news({})]
    assert onboarding.NEWS_MAX == 3
    assert got == ["r4a", "r4b", "r3a"]
    assert len(onboarding.unseen_news({}, limit=None)) == 10


def test_closing_the_capped_modal_drops_the_older_cards(monkeypatch):
    """The stamp is the newest release, so what the cap left out is never
    dealt on a later visit either."""
    _many_releases(monkeypatch)
    prefs = {onboarding.PREF_SEEN_VERSION: onboarding.RELEASES[-1].version}
    assert onboarding.unseen_news(prefs) == ()


def test_the_cap_counts_only_cards_this_deploy_announces(monkeypatch):
    releases = (
        onboarding.Release(
            version="1.0", date="2026-01",
            items=(
                onboarding.News(slug="absent", icon="x", step="import"),
                onboarding.News(slug="a", icon="x"),
                onboarding.News(slug="b", icon="x"),
                onboarding.News(slug="c", icon="x"),
            ),
        ),
    )
    monkeypatch.setattr(onboarding, "RELEASES", releases)
    monkeypatch.setattr(
        onboarding, "visible_steps", lambda: (onboarding.by_id("welcome"),)
    )
    assert [c.item.slug for c in onboarding.unseen_news({})] == ["a", "b", "c"]


@pytest.mark.parametrize(("configured", "shown"), [(False, False), (True, True)])
def test_the_email_card_waits_for_a_deploy_that_can_send(
    monkeypatch, configured, shown
):
    """The Friday email's page ships everywhere; without Resend keys no mail
    goes out, and a card announcing it would promise mail that never comes."""
    monkeypatch.setattr(onboarding.mail, "configured", lambda: configured)
    got = [c.item.slug for c in onboarding.unseen_news({}, limit=None)]
    assert ("email" in got) is shown


@pytest.mark.parametrize(
    ("origin", "shown"), [(None, False), ("https://x.example", True)]
)
def test_the_claude_card_needs_the_public_url(monkeypatch, origin, shown):
    """The connector names itself to apps by the site's public URL; without
    one it is off, Profile has no MCP tab, and neither the step nor the
    card that hands over to it is dealt."""
    from stocks.web import server

    monkeypatch.setattr(server, "public_origin", lambda: origin)
    assert ("claude" in {s.id for s in onboarding.visible_steps()}) is shown
    slugs = {(c.version, c.item.slug)
             for c in onboarding.unseen_news({}, limit=None)}
    assert (("2026.10", "claude") in slugs) is shown


# ------------------------------------------------------ explore_state (Home)

# The setup card's second strip: the three things an account that has
# connected nothing can still do today. Each detector reads state the app
# already keeps, so trying one of them costs no extra write.


@pytest.fixture
def account(tmp_path):
    """A signed-in account's own dir. The predicates are handed it, so nothing
    here has to pretend to be a session."""
    paths = accounts.paths_for("newbie@example.com", users_dir=tmp_path)
    paths.root.mkdir(parents=True, exist_ok=True)
    return paths


def test_a_freshly_seeded_account_has_tried_nothing(account):
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    assert onboarding.explore_state({}, account) == {
        "search": False, "ask": False, "watchlist": False,
    }


def test_a_looked_up_ticker_counts_as_the_search_tried(account):
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    state = onboarding.explore_state({"recent_searches": ["NVDA"]}, account)
    assert state["search"] is True


def test_an_answered_conversation_counts_as_the_assistant_tried(account):
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    conversations.save_chat(
        [{"role": "user", "content": "how is my book?"}], account.chat
    )
    assert onboarding.explore_state({}, account)["ask"] is True


def test_an_empty_conversation_does_not_count(account):
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    account.chat.write_text('{"conversations": [{"id": "a", "messages": []}]}')
    assert onboarding.explore_state({}, account)["ask"] is False


def test_a_thread_only_the_assistant_spoke_in_does_not_count(account):
    """The daily briefing writes its card as a thread of its own; that is the
    app talking, not the reader asking, and Home's "ask" chip must stay."""
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    account.chat.write_text(
        '{"conversations": [{"id": "d", "daily": "2026-11-17", "messages":'
        ' [{"role": "assistant", "content": "S&P 500 down"}]}]}'
    )
    assert onboarding.explore_state({}, account)["ask"] is False


def test_editing_the_seeded_watchlist_is_what_makes_it_the_users_own(account):
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    assert onboarding.explore_state({}, account)["watchlist"] is False
    account.watchlist.write_text("watchlist:\n  - ticker: NVDA\n")
    assert onboarding.explore_state({}, account)["watchlist"] is True


def test_a_missing_watchlist_reads_as_untouched_rather_than_raising(account):
    assert onboarding.explore_state({}, account)["watchlist"] is False


def test_explore_state_is_kept_apart_from_the_setup_capabilities(account):
    """Two strips, two meanings. The tour badges every connectable step from
    setup_state, so a key that drifted across would badge a step for something
    there is nothing to connect."""
    account.watchlist.write_text(accounts.STARTER_WATCHLIST)
    explore = set(onboarding.explore_state({}, account))
    setup = set(onboarding.setup_state({}, account, signed_in=True))
    assert explore == {"search", "ask", "watchlist"}
    assert setup == {"login", "import", "plan", "ai", "notify"}
    assert not explore & setup


# ---------------------------------------------------------- first-visit tips


@pytest.mark.parametrize("lang", sorted(i18n.LANGUAGES))
def test_every_page_tip_has_its_lines_and_they_are_short(lang):
    """A tip's line count is the registry's, so a missing line would draw a raw
    key and a stray one is copy nobody reads; and each is one line of help."""
    cat = _catalog(lang)
    for page, tip in onboarding.TIPS.items():
        for n in range(1, tip.lines + 1):
            key = f"tour.tip_{page}_{n}"
            assert key in cat, f"{lang}: {key} missing"
            assert len(cat[key]) <= 150, f"{lang}: {key} is {len(cat[key])} chars"
        assert f"tour.tip_{page}_{tip.lines + 1}" not in cat, f"{lang}: stray {page} line"
    shared = {"eyebrow", "title", "lesson", "ok"}
    stray = [
        key
        for key in cat
        if key.startswith("tour.tip_")
        and key.split("_")[1] not in onboarding.TIPS
        and key.removeprefix("tour.tip_") not in shared
    ]
    assert not stray, f"{lang}: copy for a tip that is gone: {stray}"


def test_every_page_tip_names_a_page_the_shell_serves():
    assert set(onboarding.TIPS) <= set(navigation.SHELL_PATHS)


@pytest.mark.parametrize("lang", learn.LANGS)
def test_every_tip_lesson_exists_in_every_language(lang):
    for page, tip in onboarding.TIPS.items():
        if tip.lesson:
            assert learn.lesson(tip.lesson, lang) is not None, f"{lang}: {page}"


def test_the_first_book_stamps_a_newcomer_once(tmp_path):
    prefs = tmp_path / "prefs.json"
    prefs.write_text(json.dumps({"currency": "EUR"}))
    assert onboarding.first_book(prefs) is True
    stored = json.loads(prefs.read_text())
    assert stored[onboarding.PREF_OFFER] is True
    assert stored[onboarding.PREF_TIPS] == list(onboarding.TIPS)
    assert stored["currency"] == "EUR"
    # Answered and read since: a later "first" import must not raise them again.
    onboarding.tip_seen(prefs, "portfolio")
    accounts.update_prefs(prefs, {onboarding.PREF_OFFER: False})
    assert onboarding.first_book(prefs) is False
    stored = json.loads(prefs.read_text())
    assert stored[onboarding.PREF_OFFER] is False
    assert "portfolio" not in stored[onboarding.PREF_TIPS]


def test_a_guide_answered_before_the_first_book_is_not_offered_again(tmp_path):
    """Walked from the welcome, or skipped, while the account had no book: the
    import that follows owes the page tips, not a second offer. And it catches
    the account up, since nothing was announced to it while it had no book."""
    prefs = tmp_path / "prefs.json"
    prefs.write_text(json.dumps({onboarding.PREF_SEEN_VERSION: "2026.09"}))
    onboarding.guide_answered(prefs)
    accounts.update_prefs(prefs, {onboarding.PREF_SEEN_VERSION: "2026.09"})
    assert onboarding.first_book(prefs) is True
    stored = json.loads(prefs.read_text())
    assert stored[onboarding.PREF_OFFER] is False
    assert stored[onboarding.PREF_TIPS] == list(onboarding.TIPS)
    assert stored[onboarding.PREF_SEEN_VERSION] == onboarding.CURRENT_VERSION


def test_a_guide_walked_to_its_end_strikes_the_tips_of_its_pages(tmp_path):
    """The guide stood on each page and said what it is for; a tip there
    afterwards is the same thing twice. A skip showed none of them."""
    shown = onboarding.guided_pages()
    assert shown & set(onboarding.TIPS), "the guide stops on no page with a tip"
    prefs = tmp_path / "prefs.json"
    prefs.write_text("{}")
    onboarding.first_book(prefs)
    onboarding.guide_answered(prefs)
    assert json.loads(prefs.read_text())[onboarding.PREF_TIPS] == list(onboarding.TIPS)
    onboarding.guide_answered(prefs, finished=True)
    stored = json.loads(prefs.read_text())
    assert stored[onboarding.PREF_TIPS] == [p for p in onboarding.TIPS if p not in shown]
    assert stored[onboarding.PREF_OFFER] is False


def test_a_guide_walked_before_the_first_book_owes_no_tip_for_its_pages(tmp_path):
    """The other order: walked from the welcome, then the import. Skipped
    there instead, every tip is owed (the test above this pair)."""
    prefs = tmp_path / "prefs.json"
    prefs.write_text("{}")
    onboarding.guide_answered(prefs, finished=True)
    assert onboarding.PREF_TIPS not in json.loads(prefs.read_text())
    assert onboarding.first_book(prefs) is True
    stored = json.loads(prefs.read_text())
    shown = onboarding.guided_pages()
    assert stored[onboarding.PREF_TIPS] == [p for p in onboarding.TIPS if p not in shown]
    assert stored[onboarding.PREF_OFFER] is False


def test_answering_the_guide_leaves_nothing_owed(tmp_path):
    prefs = tmp_path / "prefs.json"
    prefs.write_text(json.dumps({
        onboarding.PREF_OFFER: True, onboarding.PREF_SEEN_VERSION: "2026.09",
    }))
    onboarding.guide_answered(prefs)
    stored = json.loads(prefs.read_text())
    assert stored[onboarding.PREF_OFFER] is False
    assert stored[onboarding.PREF_DONE] is True
    assert onboarding.unseen_news(stored) == ()


# ---------------------------------------------------------------- newcomers
OLD = {onboarding.PREF_SEEN_VERSION: "2026.09"}


def test_an_account_with_no_book_is_dealt_no_news(tmp_path, monkeypatch):
    """The welcome stamps an account on its first load, so by the stamp alone
    it is a returning reader the day after: every release since then opened
    "what's new" on someone who had not yet seen what was old."""
    monkeypatch.setattr(onboarding, "_has_ledger", lambda prefs, paths: False)
    assert onboarding.unseen_news(OLD)
    assert onboarding.newcomer(OLD, _paths(tmp_path)) is True
    assert onboarding.news_for(OLD, _paths(tmp_path)) == ()


def test_an_account_still_offered_the_guide_is_dealt_no_news(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding, "_has_ledger", lambda prefs, paths: True)
    prefs = {**OLD, onboarding.PREF_OFFER: True}
    assert onboarding.news_for(prefs, _paths(tmp_path)) == ()


@pytest.mark.parametrize("offer", [{}, {onboarding.PREF_OFFER: False}])
def test_an_account_that_knows_the_app_is_dealt_what_shipped(
    tmp_path, monkeypatch, offer
):
    """A book, and no guide on offer: never offered one (the book predates
    it) or answered it. That is the reader "what's new" is for."""
    monkeypatch.setattr(onboarding, "_has_ledger", lambda prefs, paths: True)
    prefs = {**OLD, **offer}
    assert onboarding.newcomer(prefs, _paths(tmp_path)) is False
    assert onboarding.news_for(prefs, _paths(tmp_path)) == onboarding.unseen_news(prefs)


def test_an_account_that_was_never_stamped_owes_no_tips():
    assert onboarding.owed_tips({}) == []
    assert onboarding.owed_tips({onboarding.PREF_TIPS: "portfolio"}) == []
    tips = {onboarding.PREF_TIPS: ["profile", "x", "portfolio"]}
    assert onboarding.owed_tips(tips) == ["portfolio", "profile"]


def test_every_page_walk_names_a_page_the_shell_serves():
    pages = {key.split(":")[0] for key in onboarding.PAGE_TOURS}
    assert pages <= set(navigation.SHELL_PATHS)


def test_page_walks_seen_ignore_junk_and_unknown_pages():
    assert onboarding.tours_seen({}) == []
    assert onboarding.tours_seen({onboarding.PREF_TOURS: "plan"}) == []
    assert onboarding.tours_seen({onboarding.PREF_TOURS: ["x", "plan"]}) == ["plan"]
