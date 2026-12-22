"""The account's settings over HTTP: what it may change, and who may change it.

The settings themselves are ordinary values in prefs.json. What is tested here
is everything the route decides on top of them:

* a write needs a session — a bearer token is refused, because it names nobody
  and any holder can name any account;
* only an allowlisted key is writable, and a key outside it is refused by name
  rather than dropped on the floor, so a client never believes it saved
  something it did not;
* a patch changes the keys it sent and nothing else, which is what keeps a
  another tab's concurrent save from being wiped;
* null is a real value — "auto" — and is not the same as leaving a field out.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app
from tests.patching import patch_loaders

TOKEN = "s3cret-token"
EMAIL = "holder@example.com"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WHO = {"account": EMAIL}


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.watchlist.write_text("watchlist:\n  - ticker: AAPL\n")
    paths.prefs.write_text(
        json.dumps(
            {
                "currency": "EUR",
                "language": "es",
                "recent_searches": ["NVDA"],
                "first_seen": "2024-01-01T00:00:00Z",
                "last_seen": "2026-10-01",
            }
        )
    )
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for", lambda email, owner=None, users_dir=users: paths
    )
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    # Nothing in a test should reach the bucket.
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    return paths


@pytest.fixture
def signed_in(client, sign_in):
    """A browser session for EMAIL — what a write needs, since a token cannot."""
    return sign_in(client, EMAIL)


# --------------------------------------------------------------------- reading


def test_the_view_is_the_settings_and_not_the_stored_file(client, account):
    """Signup accounting and the recent-search list are not settings anybody
    edits on a settings screen."""
    payload = client.get("/v1/prefs", params=WHO, headers=AUTH).json()
    assert payload["currency"] == "EUR"
    assert payload["language"] == "es"
    assert "first_seen" not in payload
    assert "recent_searches" not in payload


def test_the_last_visit_stays_on_the_server(client, account):
    """The reminder's clock: the server stamps it, no client renders it."""
    payload = client.get("/v1/prefs", params=WHO, headers=AUTH).json()
    assert "last_seen" not in payload


# --------------------------------------------------------------------- writing


def test_a_token_cannot_change_anybody_settings(client, account):
    response = client.patch(
        "/v1/prefs", params=WHO, headers=AUTH, json={"currency": "USD"}
    )
    assert response.status_code == 403
    assert json.loads(account.prefs.read_text())["currency"] == "EUR"


def test_a_session_changes_only_what_it_sent(client, account, signed_in):
    """The file is the unit the app stores: a patch that rewrote it whole would
    drop whatever a concurrent request had just saved beside it."""
    response = signed_in.patch("/v1/prefs", json={"currency": "USD"})
    assert response.status_code == 200
    assert response.json()["currency"] == "USD"
    stored = json.loads(account.prefs.read_text())
    assert stored["currency"] == "USD"
    assert stored["language"] == "es"  # untouched
    assert stored["recent_searches"] == ["NVDA"]  # untouched
    assert stored["last_seen"] == "2026-10-01"  # untouched


def test_a_key_outside_the_allowlist_is_refused_by_name(client, account, signed_in):
    """Dropping it silently would let a client believe it saved something it
    did not — and this particular key would forge a signup date."""
    response = signed_in.patch("/v1/prefs", json={"first_seen": "1999-01-01"})
    assert response.status_code == 422
    assert "first_seen" in response.text
    assert json.loads(account.prefs.read_text())["first_seen"] == "2024-01-01T00:00:00Z"


def test_the_last_visit_is_not_writable(client, account, signed_in):
    """Stamped by sign-in, not asserted by a client: a raw write would hold
    off — or bring on — the reminder a quiet account gets."""
    response = signed_in.patch("/v1/prefs", json={"last_seen": "2030-01-01"})
    assert response.status_code == 422
    assert json.loads(account.prefs.read_text())["last_seen"] == "2026-10-01"


def test_null_means_auto_and_is_not_the_same_as_omitting(client, account, signed_in):
    """Clearing a setting is a real edit; leaving the field out is not."""
    saved = signed_in.patch("/v1/prefs", json={"language": None}).json()
    assert saved["language"] is None
    assert json.loads(account.prefs.read_text())["language"] is None


def test_an_empty_patch_is_refused_rather_than_answered(client, account, signed_in):
    assert signed_in.patch("/v1/prefs", json={}).status_code == 422


# ------------------------------------------------------------------ validation


@pytest.mark.parametrize(
    "body",
    [
        {"currency": "XBT"},
        {"language": "fr"},  # no catalog ships for it
        {"tax_residence": "JP"},  # no rules are modelled for it
        {"tax_filing_status": "whatever"},
        {"tax_other_income": -1.0},
        {"tax_church_rate": 9.0},  # a percentage where a fraction belongs
        {"tax_subnational_rate": -0.1},
    ],
)
def test_a_value_the_app_cannot_honour_is_refused(client, account, signed_in, body):
    assert signed_in.patch("/v1/prefs", json=body).status_code == 422


def test_a_rate_is_read_as_a_fraction(client, account, signed_in):
    """0.09 is a church-tax rate; 9 would multiply a tax bill by a hundred."""
    assert signed_in.patch("/v1/prefs", json={"tax_church_rate": 0.09}).json()[
        "tax_church_rate"
    ] == pytest.approx(0.09)


def test_residence_and_status_can_move_together(client, account, signed_in):
    """Validating the status against the new country alone would refuse a filer
    moving from Spain — which distinguishes none — to the US, which does."""
    response = signed_in.patch(
        "/v1/prefs", json={"tax_residence": "us", "tax_filing_status": "mfj"}
    )
    assert response.status_code == 200
    assert response.json()["tax_residence"] == "US"
    assert response.json()["tax_filing_status"] == "mfj"


def test_auto_residence_is_stored_as_nothing_chosen(client, account, signed_in):
    """"auto" is how the UI spells it; None is how the resolver reads it, and
    storing the string would make `tax.normalize("auto")` the country."""
    assert signed_in.patch("/v1/prefs", json={"tax_residence": "auto"}).json()[
        "tax_residence"
    ] is None


def test_a_form_post_cannot_masquerade_as_a_patch(client, account, signed_in):
    """The CSRF argument in one line: a cross-site form cannot send JSON, and a
    cross-site fetch that does gets preflighted against nothing."""
    response = signed_in.patch(
        "/v1/prefs",
        data={"currency": "USD"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 422
    assert json.loads(account.prefs.read_text())["currency"] == "EUR"


def test_the_written_settings_are_what_the_tax_engine_then_reads(
    client, account, signed_in
):
    """The round trip that matters: a setting saved here has to change the rules
    the tax endpoint applies, not just a field in a JSON file."""
    from stocks.portfolio.tax import prefs as tax_prefs

    signed_in.patch("/v1/prefs", json={"tax_residence": "UK"})
    code, how = tax_prefs.resolve(tax_prefs.load(account.prefs))
    assert (code, how) == ("UK", "chosen")


# ------------------------------------------------------------ the daily summary


def test_an_untouched_summary_reads_on_because_it_is_on(client, account):
    """The scheduler (`notify.schedule.slot`) sends it unless switched off; a
    client drawing the switch off beside it would ship a lie."""
    payload = client.get("/v1/prefs", params=WHO, headers=AUTH).json()
    assert payload["notify_briefing"] is True
    assert payload["schedules"]["briefing"]["close"] is False


def test_the_retired_runs_are_not_settings_any_more(client, account, signed_in):
    """The evening numbers and the weekly review were retired (2026-11-10):
    one summary a day. Their switches are neither drawn nor written."""
    payload = client.get("/v1/prefs", params=WHO, headers=AUTH).json()
    assert "notify_digest" not in payload and "notify_weekly" not in payload
    assert set(payload["schedules"]) == {"briefing"}
    for key in ("notify_digest", "notify_weekly"):
        assert signed_in.patch("/v1/prefs", json={key: False}).status_code == 422, key


def test_the_friday_email_reads_on_until_switched_off(client, account, signed_in):
    """On by default for every account, like the cron (`weekly_email.PREF`)."""
    assert client.get("/v1/prefs", params=WHO, headers=AUTH).json()[
        "notify_weekly_email"
    ] is True
    signed_in.patch("/v1/prefs", json={"notify_weekly_email": False})
    assert json.loads(account.prefs.read_text())["notify_weekly_email"] is False


def test_answer_review_reads_on_until_switched_off(client, account, signed_in):
    """The Profile toggle the privacy policy names (`chat/review.py`)."""
    from stocks.chat import review

    assert client.get("/v1/prefs", params=WHO, headers=AUTH).json()[
        review.PREF
    ] is True
    signed_in.patch("/v1/prefs", json={review.PREF: False})
    stored = json.loads(account.prefs.read_text())
    assert review.wanted(stored) is False


def test_every_delivery_the_profile_page_writes_is_writable_here(
    client, account, signed_in
):
    """The sweep, pinned. The Profile page writes exactly these keys from its
    notification and email cards; one added there and not here would save on
    one surface and 422 on the other."""
    for key in ("notify_briefing", "notify_alerts", "notify_weekly_email"):
        response = signed_in.patch("/v1/prefs", json={key: False})
        assert response.status_code == 200, key
        assert response.json()[key] is False, key


# ---------------------------------------------------------------- Home layout


def test_an_untouched_home_reads_as_the_default_layout(client, account):
    """null, not an empty list: an empty list would be a Home with every card
    put away, which is a choice somebody could make."""
    assert client.get("/v1/prefs", params=WHO, headers=AUTH).json()[
        "home_layout"
    ] is None


def test_a_home_layout_round_trips_in_the_readers_order(client, account, signed_in):
    layout = [
        {"id": "watchlist", "hidden": False},
        {"id": "market", "hidden": False},
        {"id": "daily", "hidden": True},
    ]
    saved = signed_in.patch("/v1/prefs", json={"home_layout": layout}).json()
    assert saved["home_layout"] == layout
    assert json.loads(account.prefs.read_text())["home_layout"] == layout


def test_null_puts_the_default_layout_back(client, account, signed_in):
    signed_in.patch("/v1/prefs", json={"home_layout": [{"id": "daily"}]})
    assert signed_in.patch("/v1/prefs", json={"home_layout": None}).json()[
        "home_layout"
    ] is None


@pytest.mark.parametrize(
    "layout",
    [
        [{"id": "daily"}, {"id": "daily"}],  # one card twice
        [{"id": "Daily<script>"}],  # not a registry id
        [{"id": "daily", "pinned": True}],  # a field nothing reads
        [{"id": f"card_{chr(97 + i % 26)}{i}"} for i in range(40)],  # too many
        {"id": "daily"},  # not a list
    ],
)
def test_something_that_is_not_a_layout_is_refused(
    client, account, signed_in, layout
):
    response = signed_in.patch("/v1/prefs", json={"home_layout": layout})
    assert response.status_code == 422
    assert "home_layout" not in json.loads(account.prefs.read_text())


def test_a_corrupt_stored_layout_reads_as_the_default(client, account):
    """Hand-edited or half-written: a settings read must not 500 over it."""
    stored = json.loads(account.prefs.read_text())
    stored["home_layout"] = [{"id": 7}]
    account.prefs.write_text(json.dumps(stored))
    assert client.get("/v1/prefs", params=WHO, headers=AUTH).json()[
        "home_layout"
    ] is None


# ---------------------------------------------------------- the investor profile


def test_an_account_that_never_filled_the_form_gets_the_apps_own_defaults(
    client, account
):
    """Not an empty object and not a 404: the middle of the risk scale rather
    than one end, because this is a guess about somebody we know nothing about.
    `set` is how a client tells that guess from an answer."""
    payload = client.get("/v1/profile", params=WHO, headers=AUTH).json()
    assert payload["set"] is False
    assert payload["risk"] == "balanced"
    assert payload["horizon"] == "5y_plus"
    assert payload["focus"] == [] and payload["constraints"] == []


def test_a_token_cannot_change_who_the_assistant_thinks_it_is_advising(
    client, account
):
    """This is the text that goes into the model's system prompt. A token names
    nobody and any holder can name any account."""
    response = client.put(
        "/v1/profile",
        params=WHO,
        headers=AUTH,
        json={"risk": "aggressive", "horizon": "5y_plus"},
    )
    assert response.status_code == 403
    assert "investor_profile" not in json.loads(account.prefs.read_text())


def test_saving_it_marks_it_set_and_leaves_the_settings_alone(
    client, account, signed_in
):
    """`set` is the server's to stamp — a client asserting it would let an
    untouched form claim to be an answer. And the profile is one key in
    prefs.json: writing it must not drop what sits beside it."""
    response = signed_in.put(
        "/v1/profile",
        json={
            "risk": "very_aggressive",
            "horizon": "3_5y",
            "focus": ["crypto", "tech"],
            "constraints": ["eur"],
            "notes": "  no airlines  ",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["set"] is True
    assert body["risk"] == "very_aggressive"
    assert body["notes"] == "no airlines"  # stripped

    stored = json.loads(account.prefs.read_text())
    assert stored["investor_profile"]["set"] is True
    assert stored["language"] == "es"  # untouched
    assert stored["last_seen"] == "2026-10-01"  # untouched


def test_the_lists_come_back_in_the_order_the_form_offers_them(
    client, account, signed_in
):
    """Normalised to the order the form offers them, not the click order. The
    Profile page autosaves on a field-by-field difference against what is
    stored, so a list stored in click order would read as an edit on every
    load and toast "saved" at a reader who touched nothing."""
    from stocks.userprefs import PROFILE_CONSTRAINTS, PROFILE_FOCUS

    saved = signed_in.put(
        "/v1/profile",
        json={
            "risk": "balanced",
            "horizon": "5y_plus",
            # Clicked back to front, and one of them twice.
            "focus": ["dividends_value", "tech", "tech"],
            "constraints": ["esg", "spain_tax"],
        },
    ).json()
    assert saved["focus"] == [f for f in PROFILE_FOCUS if f in saved["focus"]]
    assert saved["focus"] == ["tech", "dividends_value"]
    assert saved["constraints"] == [
        c for c in PROFILE_CONSTRAINTS if c in saved["constraints"]
    ]


def test_a_skipped_scale_saves_and_reads_as_the_default(account, signed_in):
    """The wizard lets a reader skip risk and answer the next question; that
    save used to be refused, leaving them stuck on the last screen."""
    body = signed_in.put(
        "/v1/profile",
        json={"risk": "", "horizon": "", "focus": ["tech"], "knowledge": "beginner"},
    )
    assert body.status_code == 200, body.text
    saved = body.json()
    assert saved["set"] is True and saved["focus"] == ["tech"]
    assert saved["risk"] == "balanced" and saved["horizon"] == "5y_plus"
    stored = json.loads(account.prefs.read_text())["investor_profile"]
    assert "risk" not in stored and "horizon" not in stored


def test_the_knowledge_level_is_stored_and_shapes_the_persona(account, signed_in):
    body = signed_in.put(
        "/v1/profile",
        json={"risk": "balanced", "horizon": "5y_plus", "knowledge": "beginner"},
    ).json()
    assert body["knowledge"] == "beginner"
    assert "new to investing" in body["persona"]
    assert signed_in.get("/v1/profile").json()["knowledge"] == "beginner"


def test_a_client_that_does_not_know_the_level_does_not_wipe_it(account, signed_in):
    """A cached bundle from before the field replaces the profile with the five
    answers it knows; the level the reader gave must survive that."""
    signed_in.put(
        "/v1/profile",
        json={"risk": "balanced", "horizon": "5y_plus", "knowledge": "advanced"},
    )
    body = signed_in.put(
        "/v1/profile", json={"risk": "aggressive", "horizon": "3_5y"}
    ).json()
    assert body["risk"] == "aggressive"
    assert body["knowledge"] == "advanced"


def test_an_unanswered_level_is_unknown_not_a_guess(account, signed_in):
    assert signed_in.get("/v1/profile").json()["knowledge"] == ""
    body = signed_in.put(
        "/v1/profile", json={"risk": "balanced", "horizon": "5y_plus"}
    ).json()
    assert body["knowledge"] == ""
    assert "investing" not in body["persona"].split("time horizon")[1][:40]


@pytest.mark.parametrize(
    "body",
    [
        {"risk": "reckless", "horizon": "5y_plus"},
        {"risk": "balanced", "horizon": "40y"},
        {"risk": "balanced", "horizon": "5y_plus", "knowledge": "guru"},
        {"risk": "balanced", "horizon": "5y_plus", "focus": ["gold"]},
        {"risk": "balanced", "horizon": "5y_plus", "constraints": ["no_mondays"]},
        {"horizon": "5y_plus"},  # the scale is not optional
        {"risk": "balanced", "horizon": "5y_plus", "notes": "x" * 2001},
    ],
)
def test_a_profile_the_persona_could_not_describe_is_refused(
    client, account, signed_in, body
):
    """Every option is an enum key `chat.engine.persona` has English wording
    for. A value outside them stores fine and then describes nobody — the
    sentence simply loses a clause, silently."""
    assert signed_in.put("/v1/profile", json=body).status_code == 422


def test_the_profile_carries_the_sentence_it_produces(client, account, signed_in):
    """What the form says and what the model is told, side by side.

    The Profile page hides this behind a popover so a reader can check the
    second follows from the first. A client could not draw it at all until the
    API said it — the persona is built in Python from an enum table, and a
    front end reassembling it would be a second place for that wording to
    drift.
    """
    signed_in.put(
        "/v1/profile",
        json={
            "risk": "conservative",
            "horizon": "1_3y",
            "focus": ["dividends_value"],
            "constraints": ["esg"],
            "notes": "no airlines",
        },
    )
    profile = signed_in.get("/v1/profile").json()
    assert profile["risk"] == "conservative"
    assert "no airlines" in profile["persona"]
    assert "conservative" in profile["persona"]
    # And the write hands it straight back, so the popover updates with the form.
    saved = signed_in.put(
        "/v1/profile", json={"risk": "aggressive", "horizon": "5y_plus"}
    ).json()
    assert "aggressive" in saved["persona"]
    assert "no airlines" not in saved["persona"]


def test_a_profile_nobody_filled_still_describes_somebody(client, account, signed_in):
    """`set: false` is a profile of defaults, and the persona says the app's
    historical one rather than an empty string — the assistant is always told
    something, and this is what."""
    profile = signed_in.get("/v1/profile").json()
    assert profile["set"] is False
    assert profile["persona"]


def test_an_unknown_field_is_refused_by_name(client, account, signed_in):
    """Dropping it silently would let a client believe it saved something it
    did not."""
    response = signed_in.put(
        "/v1/profile",
        json={"risk": "balanced", "horizon": "5y_plus", "leverage": 3},
    )
    assert response.status_code == 422
    assert "leverage" in response.text


def test_what_is_saved_is_what_the_assistant_is_actually_told(
    client, account, signed_in
):
    """The round trip that matters: a profile saved here has to change the
    persona sentence the chat engine builds, not just a field in a JSON file.
    Which is also why the field names are the stored ones — a rename here is a
    persona that quietly loses a clause."""
    from stocks.chat.engine import persona
    from stocks.userprefs import load_profile

    signed_in.put(
        "/v1/profile",
        json={
            "risk": "very_aggressive",
            "horizon": "5y_plus",
            "focus": ["em"],
            "constraints": ["eur"],
            "notes": "no airlines",
        },
    )
    sentence = persona(load_profile(accounts.load_prefs(account.prefs)))
    assert "no airlines" in sentence
    assert "emerging" in sentence.lower()
    # And not the unfilled-form fallback, which is what a profile that never
    # reached prefs.json would still produce.
    assert "The signed-in user describes themselves as" in sentence


# ------------------------------------------------------------- the investor plan


@pytest.fixture
def no_book(monkeypatch):
    """The plan's `actual` reads positions; an empty book reads nothing."""
    import pandas as pd

    from stocks.views import home

    monkeypatch.setattr(home, "enriched", lambda db, mtime, base: pd.DataFrame())


def test_a_plan_nobody_saved_draws_no_line(client, account, no_book):
    body = client.get("/v1/plan", params=WHO, headers=AUTH).json()
    assert body["set"] is False
    assert body["mix"] is None and body["contribution"] is None
    assert body["reserve"] is None
    assert body["limits"] == {
        "max_position_pct": None, "max_sector_pct": None, "max_speculative_pct": None,
    }
    assert body["actual"] == {} and body["currency"] == "EUR"


def test_the_plan_is_saved_whole_and_read_back_as_applied(account, signed_in, no_book):
    plan = {
        "mix": {"targets": {"stocks": 70, "equity_funds": 20, "cash": 10}, "band_pp": 5},
        "limits": {"max_position_pct": 10, "max_sector_pct": 35},
        "contribution": {"amount": 500, "every": "monthly", "day": 5},
        "reserve": {"min_pct": 5, "max_pct": 15},
    }
    saved = signed_in.put("/v1/plan", json=plan)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["set"] is True
    assert body["mix"]["targets"] == {
        "stocks": 70, "equity_funds": 20, "bonds": 0, "cash": 10, "crypto": 0,
    }
    assert body["limits"]["max_position_pct"] == 10
    stored = json.loads(account.prefs.read_text())
    # A merge, not a rewrite: the settings next door are still there.
    assert stored["last_seen"] == "2026-10-01"
    assert stored["investor_plan"]["set"] is True
    assert signed_in.get("/v1/plan").json()["contribution"]["amount"] == 500


@pytest.mark.parametrize(
    "plan",
    [
        {"mix": {"targets": {"stocks": 70, "cash": 20}}},
        {"mix": {"targets": {"stocks": 100, "gold": 0}}},
        {"limits": {"max_position_pct": 0}},
        {"contribution": {"amount": 100, "every": "weekly"}},
        {"contribution": {"amount": 100, "day": 31}},
        {"reserve": {"min_pct": 20, "max_pct": 10}},
        {"cash": {"investable": -1}},
        {"cash": {"cushion": 1000, "rate_pct": 25}},
        {"notes": "anything"},
    ],
)
def test_a_plan_that_does_not_hold_together_is_refused(account, signed_in, plan):
    assert signed_in.put("/v1/plan", json=plan).status_code == 422


def test_stated_cash_is_dated_by_the_server_not_the_client(account, signed_in, no_book):
    import datetime as dt

    cash = {"investable": 4000, "cushion": 9000, "rate_pct": 2, "as_of": "1999-01-01"}
    body = signed_in.put("/v1/plan", json={"cash": cash}).json()
    today = dt.date.today().isoformat()
    assert body["cash"] == {**cash, "as_of": today}
    assert body["cash_stale_days"] is None
    # The stated money is the whole mix while no position is priced.
    assert body["actual"]["cash"] == 100

    stored = json.loads(account.prefs.read_text())
    stored["investor_plan"]["cash"]["as_of"] = "2020-01-02"
    account.prefs.write_text(json.dumps(stored))
    rate = signed_in.put("/v1/plan", json={"cash": {**cash, "rate_pct": 3}}).json()
    assert rate["cash"]["as_of"] == "2020-01-02"  # a rate is not a balance checked
    assert rate["cash_stale_days"] is not None
    moved = signed_in.put("/v1/plan", json={"cash": {**cash, "investable": 3500}})
    assert moved.json()["cash"]["as_of"] == today
    assert signed_in.put("/v1/plan", json={}).json()["cash"] is None


def test_the_contribution_alone_keeps_the_rest_of_the_plan(account, signed_in, no_book):
    """The projection's "use in my plan" writes the contribution and nothing
    else: the mix and the dated cash stay as they were."""
    plan = {
        "mix": {"targets": {"stocks": 90, "crypto": 10}},
        "cash": {"investable": 2000},
        "contribution": {"amount": 300, "every": "quarterly", "day": 10},
    }
    before = signed_in.put("/v1/plan", json=plan).json()
    after = signed_in.put(
        "/v1/plan/contribution", json={"amount": 450, "every": "quarterly", "day": 10}
    )
    assert after.status_code == 200, after.text
    body = after.json()
    assert body["contribution"] == {"amount": 450, "every": "quarterly", "day": 10}
    assert body["mix"] == before["mix"] and body["cash"] == before["cash"]
    assert signed_in.put("/v1/plan/contribution", json={"amount": 0}).status_code == 422


def test_a_contribution_on_no_plan_sets_one(account, signed_in, no_book):
    body = signed_in.put("/v1/plan/contribution", json={"amount": 200}).json()
    assert body["set"] is True and body["mix"] is None
    assert body["contribution"] == {"amount": 200, "every": "monthly", "day": 1}


def test_the_goal_is_kept_beside_the_plan(account, signed_in, no_book):
    """`PUT /plan/goal` sets, moves and clears the goal; a plan saved whole
    afterwards keeps it, and a year the projection would not draw to is
    dropped rather than refused."""
    from datetime import date

    year = date.today().year
    body = signed_in.put("/v1/plan/goal", json={"amount": 80000, "year": year + 10})
    assert body.status_code == 200, body.text
    assert body.json()["goal"] == {"amount": 80000, "year": year + 10}
    assert json.loads(account.prefs.read_text())["investor_goal"]["amount"] == 80000

    kept = signed_in.put("/v1/plan", json={"limits": {"max_position_pct": 10}}).json()
    assert kept["goal"] == {"amount": 80000, "year": year + 10}
    assert signed_in.get("/v1/plan").json()["goal"]["amount"] == 80000

    far = signed_in.put("/v1/plan/goal", json={"amount": 5000, "year": year + 99})
    assert far.json()["goal"] == {"amount": 5000, "year": None}
    past = signed_in.put("/v1/plan/goal", json={"amount": 5000, "year": year - 1})
    assert past.json()["goal"]["year"] is None
    assert signed_in.put("/v1/plan/goal", json={"amount": 0}).status_code == 422
    assert signed_in.put("/v1/plan/goal", json={"amount": -5}).status_code == 422

    cleared = signed_in.put("/v1/plan/goal", json={"amount": None}).json()
    assert cleared["goal"] is None
    assert signed_in.get("/v1/plan").json()["goal"] is None


def test_a_token_cannot_write_a_plan(client, account):
    response = client.put("/v1/plan", params=WHO, headers=AUTH, json={})
    assert response.status_code in (401, 403)


def test_the_rating_prompt_is_asked_once_per_account(client, account, signed_in):
    """Stamped on the account, not the browser: the phone must not ask what the
    laptop already asked (`shell/RatePrompt`)."""
    assert signed_in.get("/v1/prefs").json()["rate_prompt_done"] is False
    response = signed_in.patch("/v1/prefs", json={"rate_prompt_done": True})
    assert response.status_code == 200
    assert response.json()["rate_prompt_done"] is True
    assert json.loads(account.prefs.read_text())["rate_prompt_done"] is True


def test_the_theme_is_kept_per_account(client, account, signed_in):
    """Dark until chosen; light, dark or system once it is, and nothing else
    (`shell/themeMode`)."""
    assert signed_in.get("/v1/prefs").json()["theme"] is None
    response = signed_in.patch("/v1/prefs", json={"theme": "light"})
    assert response.status_code == 200
    assert response.json()["theme"] == "light"
    assert json.loads(account.prefs.read_text())["theme"] == "light"
    assert signed_in.patch("/v1/prefs", json={"theme": "sepia"}).status_code == 422
    assert signed_in.get("/v1/prefs").json()["theme"] == "light"
    assert signed_in.patch("/v1/prefs", json={"theme": None}).json()["theme"] is None


def test_entry_criteria_sit_beside_the_plan(account, signed_in, no_book):
    """Their own key: writing the plan whole keeps them, and writing them
    keeps the plan."""
    assert signed_in.get("/v1/plan/entry").json() == {
        "rules": [], "note": "", "set": False}
    signed_in.put("/v1/plan", json={"limits": {"max_position_pct": 10}})
    body = {"rules": [{"rule": "pe_fwd_max", "level": 30},
                      {"rule": "revenue_growth_min", "level": 15}],
            "note": "  no pre-revenue biotech "}
    saved = signed_in.put("/v1/plan/entry", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "rules": [{"rule": "revenue_growth_min", "level": 15.0},
                  {"rule": "pe_fwd_max", "level": 30.0}],
        "note": "no pre-revenue biotech",
        "set": True,
    }
    signed_in.put("/v1/plan", json={"limits": {"max_position_pct": 8}})
    assert signed_in.get("/v1/plan/entry").json()["set"] is True
    assert signed_in.get("/v1/plan").json()["limits"]["max_position_pct"] == 8
    persona = signed_in.get("/v1/profile").json()["persona"]
    assert "forward P/E at most 30x" in persona and "pre-revenue" in persona


def test_entry_criteria_refuse_what_they_cannot_read(account, signed_in, no_book):
    put = lambda rules: signed_in.put("/v1/plan/entry", json={"rules": rules})  # noqa: E731
    assert put([{"rule": "beta_max", "level": 1}]).status_code == 422
    assert put([{"rule": "pe_fwd_max", "level": -5}]).status_code == 422
    assert put([{"rule": "weight_max", "level": 150}]).status_code == 422
    assert signed_in.put("/v1/plan/entry", json={"note": "x" * 601}).status_code == 422


def test_an_empty_checklist_clears_it(account, signed_in, no_book):
    signed_in.put("/v1/plan/entry", json={"rules": [{"rule": "roic_min", "level": 12}]})
    cleared = signed_in.put("/v1/plan/entry", json={"rules": [], "note": " "}).json()
    assert cleared["set"] is False
    assert json.loads(account.prefs.read_text())["entry_criteria"] is None


def test_a_token_cannot_write_entry_criteria(client, account):
    response = client.put("/v1/plan/entry", params=WHO, headers=AUTH, json={})
    assert response.status_code in (401, 403)


# ------------------------------------------------------- If-Match (API-02)

PLAN = {
    "mix": {"targets": {"stocks": 70, "equity_funds": 20, "cash": 10}, "band_pp": 5},
    "contribution": {"amount": 500, "every": "monthly", "day": 5},
}


def test_a_plan_saved_elsewhere_since_the_read_is_not_overwritten(
    account, signed_in, no_book
):
    read = signed_in.get("/v1/plan").headers["ETag"]
    assert signed_in.put("/v1/plan", json=PLAN).status_code == 200  # another tab

    stale = signed_in.put(
        "/v1/plan", json={"limits": {"max_position_pct": 5}}, headers={"If-Match": read}
    )
    assert stale.status_code == 412, stale.text
    assert stale.json()["error"]["code"] == "precondition_failed"
    stored = json.loads(account.prefs.read_text())["investor_plan"]
    assert stored["contribution"]["amount"] == 500  # the other tab's save stands

    fresh = stale.headers["ETag"]
    assert fresh == signed_in.get("/v1/plan").headers["ETag"]
    again = signed_in.put(
        "/v1/plan", json={**PLAN, "limits": {"max_position_pct": 5}},
        headers={"If-Match": fresh},
    )
    assert again.status_code == 200, again.text
    assert again.headers["ETag"] == signed_in.get("/v1/plan").headers["ETag"]
    assert again.headers["ETag"] != fresh


def test_saving_only_the_contribution_moves_the_plan_s_tag(account, signed_in, no_book):
    form = signed_in.put("/v1/plan", json=PLAN).headers["ETag"]
    moved = signed_in.put("/v1/plan/contribution", json={"amount": 450})
    assert moved.headers["ETag"] != form
    assert signed_in.put(
        "/v1/plan", json=PLAN, headers={"If-Match": form}
    ).status_code == 412
    assert signed_in.put(
        "/v1/plan/contribution", json={"amount": 300}, headers={"If-Match": form}
    ).status_code == 412


def test_the_goal_saved_beside_it_does_not_refuse_a_plan_save(
    account, signed_in, no_book
):
    from datetime import date

    form = signed_in.put("/v1/plan", json=PLAN).headers["ETag"]
    year = date.today().year + 10
    goal = signed_in.put("/v1/plan/goal", json={"amount": 80000, "year": year})
    assert goal.headers["ETag"] == form
    saved = signed_in.put("/v1/plan", json=PLAN, headers={"If-Match": form})
    assert saved.status_code == 200


def test_the_tag_does_not_move_with_prices(account, signed_in, monkeypatch):
    """`actual` moves with every quote; a tag that moved with it would refuse
    a save nobody raced."""
    from stocks.api.routes import prefs

    ticks = iter(range(100))
    monkeypatch.setattr(
        prefs, "_actual", lambda paths, investable=0.0: {"stocks": float(next(ticks))}
    )
    first, second = signed_in.get("/v1/plan"), signed_in.get("/v1/plan")
    assert first.json()["actual"] != second.json()["actual"]
    assert first.headers["ETag"] == second.headers["ETag"]
    assert signed_in.put(
        "/v1/plan", json=PLAN, headers={"If-Match": first.headers["ETag"]}
    ).status_code == 200


@pytest.mark.parametrize("header", [None, "*"])
def test_a_save_that_names_no_tag_is_applied_as_before(
    account, signed_in, no_book, header
):
    signed_in.put("/v1/plan", json=PLAN)
    headers = {"If-Match": header} if header else {}
    limits = {"limits": {"max_position_pct": 5}}
    saved = signed_in.put("/v1/plan", json=limits, headers=headers)
    assert saved.status_code == 200, saved.text


def test_a_weak_tag_never_matches(account, signed_in, no_book):
    tag = signed_in.get("/v1/plan").headers["ETag"]
    assert signed_in.put(
        "/v1/plan", json=PLAN, headers={"If-Match": f"W/{tag}"}
    ).status_code == 412
    assert signed_in.put(
        "/v1/plan", json=PLAN, headers={"If-Match": f'"nope", {tag}'}
    ).status_code == 200


def test_the_name_is_trimmed_and_a_blank_one_clears_it(client, account, signed_in):
    def patch(body):
        return signed_in.patch("/v1/prefs", json=body).json()

    saved = patch({"display_name": "  Ana   Ruiz ", "birth_date": "1985-03-09"})
    assert (saved["display_name"], saved["birth_date"]) == ("Ana Ruiz", "1985-03-09")
    cleared = patch({"display_name": "  ", "birth_date": None})
    assert (cleared["display_name"], cleared["birth_date"]) == (None, None)


@pytest.mark.parametrize("born", ["1899-12-31", "2999-01-01", "09/03/1985", "ayer"])
def test_an_impossible_birth_date_is_refused(client, account, signed_in, born):
    response = signed_in.patch("/v1/prefs", json={"birth_date": born})

    assert response.status_code == 422
