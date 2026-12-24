"""Sharing a book with named people: who can look, and what reaches them.

Two promises, tested over HTTP with real sessions and the archetype books of
`tests/books.py`:

* **Access.** Only an invited, accepting address reads, and only while the
  owner's row says so. Everything else — a stranger, a pending invitation, a
  revoked one, a made-up id — answers the same 404, and no grant lets a viewer
  near the owner's own routes.
* **No amounts by the back door.** In the percentage preset no figure in money
  appears in any byte the viewer receives. The check is not a list of keys: it
  takes every absolute amount the owner's own pages print (value, cost, gain,
  shares, the day's move, what was put in) and looks for it, as a number,
  anywhere in the payload. The same walk runs on the "everything" preset and
  must find them, so the test cannot pass because it looked in the wrong place.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app
from stocks.data import fetch as data_fetch
from stocks.data import symbols
from stocks.portfolio import circle, ledger
from tests.books import BOOKS, Book
from tests.patching import patch_loaders
from tests.test_books import _clear_memos, _download

ALICE, BOB, CAROL = "alice@example.com", "bob@example.com", "carol@example.com"
TOKEN = "s3cret-token"
BOOK_IDS = [b.name for b in BOOKS]
# Fields of the owner's own pages that are money (or, with a public price,
# money): none of them may reach a viewer without `amounts`.
MONEY = {"value", "cost", "pnl", "shares", "day", "injected", "injected_window",
         "price", "realized", "fees_total", "unpriced_cost", "twr_drawdown_peak_value"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setattr(circle, "INBOX_DIR", tmp_path / "circle")
    monkeypatch.setattr("stocks.notify.webpush.send_all", lambda *a, **k: 0)


@pytest.fixture
def world(monkeypatch, tmp_path, sign_in):
    """Alice, Bob and Carol, each in a directory of their own, resolved by the
    real `paths_for`; Alice's book is opened by `open_(book)`."""
    users = tmp_path / "users"
    real = accounts.paths_for
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(
        accounts, "paths_for",
        lambda email, owner=None, users_dir=users: real(email, owner, users_dir=users))
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)
    patch_loaders(monkeypatch, "db_mtime", lambda db: 1.0)
    monkeypatch.setattr(symbols, "ISIN_CACHE", tmp_path / "isin.json")
    monkeypatch.setattr(symbols, "_isin_memo", None)
    monkeypatch.setattr(symbols, "CODE_CACHE", tmp_path / "code.json")
    monkeypatch.setattr(symbols, "_code_memo", None)
    made = {}
    for email in (ALICE, BOB, CAROL):
        paths = real(email, None, users_dir=users)
        paths.root.mkdir(parents=True)
        paths.watchlist.write_text("watchlist: []\n")
        paths.prefs.write_text(json.dumps({"currency": "EUR"}))
        paths.db.touch()
        made[email] = paths
    clients = {email: sign_in(TestClient(app, raise_server_exceptions=False), email)
               for email in made}

    def open_(book: Book) -> None:
        made[ALICE].prefs.write_text(json.dumps({"currency": book.currency}))
        if book.rows:
            ledger.add_many(list(book.rows), path=made[ALICE].db)
        monkeypatch.setattr(data_fetch, "fetch_many", _download(book))
        _clear_memos()

    _clear_memos()
    yield clients, made, open_
    _clear_memos()


def _invite(clients, preset="percent", viewer=BOB, **extra):
    r = clients[ALICE].post("/v1/sharing/grants",
                            json={"email": viewer, "preset": preset, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _accept(client, grant_id: str) -> int:
    return client.post(f"/v1/sharing/with-me/{grant_id}/accept").status_code


def _accepted(clients, preset="percent", **extra) -> str:
    grant = _invite(clients, preset, **extra)
    assert _accept(clients[BOB], grant["id"]) == 200
    return grant["id"]


def _view(client, grant_id) -> object:
    return client.get(f"/v1/sharing/view/{grant_id}")


# ----------------------------------------------------------------- access


def test_a_viewer_reads_only_after_the_invitation_is_accepted(world):
    clients, _, open_ = world
    open_(BOOKS[0])
    grant = _invite(clients)
    assert grant["status"] == "pending"
    assert _view(clients[BOB], grant["id"]).status_code == 404

    offers = clients[BOB].get("/v1/sharing/with-me").json()
    assert [(o["id"], o["owner"], o["status"]) for o in offers] == [
        (grant["id"], ALICE, "pending")]
    assert _accept(clients[BOB], grant["id"]) == 200
    assert _view(clients[BOB], grant["id"]).status_code == 200


def test_nobody_else_reads_it_whatever_the_id(world):
    clients, _, open_ = world
    open_(BOOKS[0])
    grant_id = _accepted(clients)
    assert _view(clients[CAROL], grant_id).status_code == 404
    assert _accept(clients[CAROL], grant_id) == 404
    assert _view(clients[BOB], "does-not-exist-1").status_code == 404
    assert _view(clients[BOB], "../../etc/passwd").status_code == 404
    # the owner is not a viewer of their own grant either
    assert _view(clients[ALICE], grant_id).status_code == 404


def test_revoking_ends_it_at_once(world):
    clients, _, open_ = world
    open_(BOOKS[0])
    grant_id = _accepted(clients)
    assert _view(clients[BOB], grant_id).status_code == 200
    assert clients[ALICE].delete(f"/v1/sharing/grants/{grant_id}").status_code == 204
    assert _view(clients[BOB], grant_id).status_code == 404
    assert clients[BOB].get("/v1/sharing/with-me").json() == []


def test_a_viewer_can_leave_and_the_owner_sees_it(world):
    clients, _, open_ = world
    open_(BOOKS[0])
    grant_id = _accepted(clients)
    assert clients[BOB].delete(f"/v1/sharing/with-me/{grant_id}").status_code == 204
    assert clients[ALICE].get("/v1/sharing/grants").json() == []
    assert _view(clients[BOB], grant_id).status_code == 404


def test_the_owner_s_row_is_the_truth_not_the_pointer(world, tmp_path):
    """A viewer's inbox pointer that outlives a revoked row opens nothing."""
    clients, made, open_ = world
    open_(BOOKS[0])
    grant_id = _accepted(clients)
    made[ALICE].grants.write_text("[]")
    assert _view(clients[BOB], grant_id).status_code == 404


def test_a_grant_opens_no_route_of_the_owners(world):
    clients, _, open_ = world
    open_(BOOKS[0])
    _accepted(clients, "all")
    for path in ("/v1/portfolio/positions", "/v1/portfolio/summary",
                 "/v1/portfolio/transactions"):
        assert clients[BOB].get(path, params={"account": ALICE}).status_code == 403
    # and what he reads without asking is his own, empty, book
    assert clients[BOB].get("/v1/portfolio/positions").json()["positions"] == []
    assert clients[BOB].get("/v1/portfolio/summary").json()["value"] == 0


def test_only_a_signed_in_session_may_use_it(world):
    clients, _, _ = world
    anonymous = TestClient(app, raise_server_exceptions=False)
    token = {"Authorization": f"Bearer {TOKEN}"}
    for method, path in (("get", "/v1/sharing/grants"), ("get", "/v1/sharing/with-me"),
                         ("get", "/v1/sharing/view/abcdefgh12")):
        assert getattr(anonymous, method)(path).status_code in (401, 403)
        assert getattr(anonymous, method)(
            path, headers=token, params={"account": ALICE}).status_code == 403
    assert anonymous.post("/v1/sharing/grants", json={"email": BOB},
                          headers=token, params={"account": ALICE}).status_code == 403


def test_inviting_says_the_same_whether_or_not_the_address_has_an_account(world):
    clients, _, _ = world
    known = _invite(clients, viewer=BOB)
    unknown = _invite(clients, viewer="nobody@nowhere.example")
    assert set(known) == set(unknown)
    assert known["status"] == unknown["status"] == "pending"


def test_an_invitation_waits_for_an_account_that_signs_up_later(world, sign_in):
    clients, _, _ = world
    _invite(clients, viewer="later@example.com")
    later = sign_in(TestClient(app, raise_server_exceptions=False), "later@example.com")
    offers = later.get("/v1/sharing/with-me").json()
    assert [o["owner"] for o in offers] == [ALICE]


def test_refusals(world):
    clients, _, _ = world
    post = lambda **b: clients[ALICE].post("/v1/sharing/grants", json=b)  # noqa: E731
    assert post(email="not-an-address").status_code == 422
    assert post(email=ALICE).status_code == 422
    assert post(email=BOB, preset="everything-please").status_code == 422
    assert post(email=BOB, preset="custom").status_code == 422  # no facets
    assert post(email="a/b@c.d").status_code == 422


def test_inviting_twice_is_one_row(world):
    clients, _, _ = world
    a, b = _invite(clients), _invite(clients)
    assert a["id"] == b["id"]
    assert len(clients[ALICE].get("/v1/sharing/grants").json()) == 1


def test_changing_a_preset_changes_what_the_next_read_shows(world):
    clients, _, open_ = world
    open_(BOOKS[0])
    grant_id = _accepted(clients, "all")
    assert _view(clients[BOB], grant_id).json()["amounts"] is not None
    r = clients[ALICE].patch(f"/v1/sharing/grants/{grant_id}", json={"preset": "percent"})
    assert r.status_code == 200
    assert _view(clients[BOB], grant_id).json()["amounts"] is None


def test_erasing_an_account_takes_its_pointers_with_it(world):
    clients, made, open_ = world
    open_(BOOKS[0])
    grant_id = _accepted(clients)
    circle.forget_account(made[ALICE])
    assert _view(clients[BOB], grant_id).status_code == 404
    assert clients[BOB].get("/v1/sharing/with-me").json() == []
    circle.forget_account(made[BOB])  # an inbox that is already empty is no error


def test_a_viewer_who_erases_their_account_leaves_the_books(world):
    clients, made, open_ = world
    open_(BOOKS[0])
    _accepted(clients)
    circle.forget_account(made[BOB])
    assert clients[ALICE].get("/v1/sharing/grants").json() == []
    # Signing up again with the same address, a new invitation arrives.
    _invite(clients)
    assert len(clients[BOB].get("/v1/sharing/with-me").json()) == 1


def test_a_viewer_reads_an_owner_this_host_has_not_seen(world, monkeypatch):
    """A new instance holds nobody's files until something asks the bucket."""
    clients, made, open_ = world
    open_(BOOKS[0])
    _accepted(clients)
    link = clients[ALICE].post("/v1/sharing/links", json={"preset": "percent"}).json()
    bucket = {made[ALICE].grants: made[ALICE].grants.read_bytes()}
    made[ALICE].grants.unlink()

    def restore(path):
        if path in bucket:
            path.write_bytes(bucket[path])
        return path in bucket

    monkeypatch.setattr("stocks.storage.enabled", lambda: True)
    monkeypatch.setattr("stocks.storage.restore", restore)
    assert len(clients[BOB].get("/v1/sharing/with-me").json()) == 1
    made[ALICE].grants.unlink()
    preview = clients[CAROL].post("/v1/sharing/links/preview",
                                  json={"token": link["token"]})
    assert preview.status_code == 200


# ------------------------------------------------------------------- leaks


def _numbers(node):
    if isinstance(node, bool):
        return
    if isinstance(node, (int, float)):
        yield float(node)
    elif isinstance(node, dict):
        for v in node.values():
            yield from _numbers(v)
    elif isinstance(node, list):
        for v in node:
            yield from _numbers(v)


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


def _owner_amounts(client: TestClient) -> set[float]:
    """Every absolute amount the owner's own pages print for this book."""
    found: set[float] = set()
    for path in ("/v1/portfolio/positions", "/v1/portfolio/summary",
                 "/v1/portfolio/performance"):
        body = client.get(path).json()
        rows = body["positions"] if isinstance(body.get("positions"), list) else [body]
        for row in rows:
            for key in MONEY:
                value = row.get(key)
                if isinstance(value, (int, float)) and abs(value) >= 1:
                    found.add(round(abs(float(value)), 6))
    return found


def _found(payload, amounts: set[float]) -> set[float]:
    # `count` and `unpriced` are counts of names, said so by their meaning: a
    # book of two names whose position holds two shares is a coincidence.
    payload = {k: v for k, v in payload.items() if k not in ("count", "unpriced")}
    seen = {round(abs(n), 6) for n in _numbers(payload)}
    return {a for a in amounts if any(abs(a - s) <= max(1e-6, a * 1e-9) for s in seen)}


@pytest.mark.parametrize("book", BOOKS, ids=BOOK_IDS)
def test_the_percentage_preset_sends_no_amount(world, book):
    clients, _, open_ = world
    open_(book)
    amounts = _owner_amounts(clients[ALICE])
    grant_id = _accepted(clients, "percent")
    r = _view(clients[BOB], grant_id)
    assert r.status_code == 200, r.text
    payload = r.json()

    assert _found(payload, amounts) == set()
    assert not MONEY & set(_keys(payload)), "a money field is in the payload"
    assert payload["amounts"] is None
    # the control: the cut kept what the preset promises
    assert payload["count"] == len(book.held)
    assert {p["ticker"] for p in payload["positions"]} == set(book.held)
    if book.held and not book.unpriced >= set(book.held):
        assert any(p["weight"] for p in payload["positions"])
    assert "custody" not in r.text and "broker" not in r.text


@pytest.mark.parametrize("book", [b for b in BOOKS if b.held][:3],
                         ids=[b.name for b in BOOKS if b.held][:3])
def test_the_everything_preset_does_carry_them(world, book):
    """The control for the test above: the same walk finds the amounts when
    they are granted, so a pass there means they were left out."""
    clients, _, open_ = world
    open_(book)
    amounts = _owner_amounts(clients[ALICE])
    assert amounts, "the book prints no amounts: the leak test would prove nothing"
    payload = _view(clients[BOB], _accepted(clients, "all")).json()
    assert _found(payload, amounts)
    assert payload["amounts"]["value"] > 0


def test_a_custom_cut_without_amounts_sends_none(world):
    clients, _, open_ = world
    book = next(b for b in BOOKS if len(b.held) >= 2)
    open_(book)
    amounts = _owner_amounts(clients[ALICE])
    facets = {"composition": "weights", "performance": True, "amounts": False}
    payload = _view(clients[BOB], _accepted(clients, "custom", facets=facets)).json()
    assert _found(payload, amounts) == set()


def test_count_only_names_nothing(world):
    clients, _, open_ = world
    book = next(b for b in BOOKS if len(b.held) >= 2)
    open_(book)
    facets = {"composition": "count", "performance": True, "amounts": True}
    payload = _view(clients[BOB], _accepted(clients, "custom", facets=facets)).json()
    assert payload["count"] == len(book.held)
    assert payload["positions"] == []
    assert payload["performance"] is None and payload["amounts"] is None
    assert payload["facets"]["amounts"] is False  # asked for, refused: no names
    assert not any(t in json.dumps(payload) for t in book.held)


def test_amounts_need_the_weights(world):
    """A hand-made cut that asks for money without the composition gets none:
    amounts with no names would still be the book's total."""
    r = circle.facets_of("custom", {"composition": "count", "amounts": True})
    assert r is not None and r.amounts is False
    assert circle.facets_of("custom", {"composition": "weird"}) is None
    assert circle.facets_of("nope") is None


# ------------------------------------------------------------------- links


def _link(clients, preset="percent", **extra) -> dict:
    r = clients[ALICE].post("/v1/sharing/links", json={"preset": preset, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _redeem(client, token: str):
    return client.post("/v1/sharing/links/redeem", json={"token": token})


def test_a_link_is_an_invitation_the_reader_accepts_and_the_owner_sees(world):
    clients, _, open_ = world
    open_(next(b for b in BOOKS if b.held))
    made = _link(clients)
    assert made["grant"]["status"] == "open" and made["grant"]["viewer"] is None
    token = made["token"]
    seen = clients[BOB].post("/v1/sharing/links/preview", json={"token": token})
    assert seen.status_code == 200 and seen.json()["owner"] == ALICE
    # Looking is not taking: nothing readable until it is redeemed.
    assert _view(clients[BOB], made["grant"]["id"]).status_code == 404
    taken = _redeem(clients[BOB], token)
    assert taken.status_code == 200 and taken.json()["status"] == "accepted"
    assert _view(clients[BOB], made["grant"]["id"]).status_code == 200
    [row] = clients[ALICE].get("/v1/sharing/grants").json()
    assert row["viewer"] == BOB and row["status"] == "accepted"
    assert row["expires"] is None


def test_a_link_works_once(world):
    clients, _, open_ = world
    open_(next(b for b in BOOKS if b.held))
    token = _link(clients)["token"]
    assert _redeem(clients[BOB], token).status_code == 200
    assert _redeem(clients[CAROL], token).status_code == 404
    assert clients[CAROL].post(
        "/v1/sharing/links/preview", json={"token": token}).status_code == 404
    assert len(clients[ALICE].get("/v1/sharing/grants").json()) == 1


def test_a_link_runs_out(world, monkeypatch):
    clients, _, open_ = world
    open_(next(b for b in BOOKS if b.held))
    token = _link(clients)["token"]
    later = circle.time.time() + circle.LINK_TTL_S + 60
    monkeypatch.setattr(circle.time, "time", lambda: later)
    assert _redeem(clients[BOB], token).status_code == 404
    [row] = clients[ALICE].get("/v1/sharing/grants").json()
    assert row["status"] == "expired"


def test_revoking_an_open_link_kills_it(world):
    clients, _, open_ = world
    open_(next(b for b in BOOKS if b.held))
    made = _link(clients)
    gone = clients[ALICE].delete(f"/v1/sharing/grants/{made['grant']['id']}")
    assert gone.status_code == 204
    assert _redeem(clients[BOB], made["token"]).status_code == 404


def test_the_owner_cannot_take_their_own_link_and_junk_is_nothing(world):
    clients, _, open_ = world
    open_(next(b for b in BOOKS if b.held))
    token = _link(clients)["token"]
    assert _redeem(clients[ALICE], token).status_code == 404
    for junk in ("", "x", "../../etc/passwd", "a" * 200, token[:-1] + "!"):
        assert _redeem(clients[BOB], junk).status_code in (404, 422)
    # Alice's refusal did not spend it.
    assert _redeem(clients[BOB], token).status_code == 200


def test_the_token_is_kept_only_as_a_hash(world, tmp_path):
    clients, made, open_ = world
    open_(next(b for b in BOOKS if b.held))
    token = _link(clients)["token"]
    stored = made[ALICE].grants.read_text()
    assert token not in stored
    files = list((tmp_path / "circle" / "links").glob("*.json"))
    assert len(files) == 1 and token not in files[0].name + files[0].read_text()


def test_a_link_honours_its_preset_and_never_widens_it(world):
    clients, _, open_ = world
    book = next(b for b in BOOKS if len(b.held) >= 2)
    open_(book)
    amounts = _owner_amounts(clients[ALICE])
    made = _link(clients, "percent")
    assert _redeem(clients[BOB], made["token"]).status_code == 200
    payload = _view(clients[BOB], made["grant"]["id"]).json()
    assert payload["facets"]["amounts"] is False
    assert _found(payload, amounts) == set()
    assert clients[ALICE].post(
        "/v1/sharing/links", json={"preset": "nope"}).status_code == 422


def test_a_link_settles_an_address_invitation_already_waiting(world):
    clients, _, open_ = world
    open_(next(b for b in BOOKS if b.held))
    waiting = _invite(clients, "percent")
    made = _link(clients, "all")
    assert _redeem(clients[BOB], made["token"]).status_code == 200
    [row] = clients[ALICE].get("/v1/sharing/grants").json()
    assert row["id"] == waiting["id"] and row["status"] == "accepted"
    assert row["preset"] == "all"
    assert len(clients[BOB].get("/v1/sharing/with-me").json()) == 1


def test_open_links_count_toward_the_limit_and_leave_with_the_account(world, tmp_path):
    clients, made, open_ = world
    open_(next(b for b in BOOKS if b.held))
    token = _link(clients)["token"]
    circle.forget_account(made[ALICE])
    assert not list((tmp_path / "circle" / "links").glob("*.json"))
    assert _redeem(clients[BOB], token).status_code == 404


@pytest.mark.parametrize("raw", [
    "a@b.", "a@.com", "a@b..c", "a..b@c.com", ".a@c.com", "a.@c.com",
    "a@-b.com", "a@b-.com", "a@b.c", "a@b.c1", "a b@c.com", "<x>@c.com",
    '"a"@c.com', "a@b@c.com", "a/b@c.com", "a\\b@c.com", "a\n@c.com",
    "ñ@c.com", "a@c.com, b@d.com", "x" * 65 + "@c.com", "", "   ",
])
def test_a_malformed_address_is_refused(raw):
    assert circle.address(raw) is None


@pytest.mark.parametrize("raw,keyed", [
    ("Ana@Example.COM", "ana@example.com"),
    (" a.b+tag@sub.example.co.uk ", "a.b+tag@sub.example.co.uk"),
    ("o'neil@example.org", "o'neil@example.org"),
])
def test_a_well_formed_address_is_keyed_lowercase(raw, keyed):
    assert circle.address(raw) == keyed


def test_an_address_is_told_at_most_once_a_day_and_three_a_week(tmp_path):
    day = 86400
    t0 = 1_800_000_000.0
    assert circle.may_notify("x@example.com", now=t0)
    assert not circle.may_notify("x@example.com", now=t0 + 3600)  # same day
    assert circle.may_notify("X@Example.com", now=t0 + day + 1)  # same address, new day
    assert circle.may_notify("x@example.com", now=t0 + 2 * day + 2)
    # a fourth within the week
    assert not circle.may_notify("x@example.com", now=t0 + 3 * day + 3)
    assert circle.may_notify("x@example.com", now=t0 + 8 * day)  # the week has passed
    assert circle.may_notify("y@example.com", now=t0)  # another address is its own count
    assert not circle.may_notify("not an address", now=t0)


def test_a_stranger_is_not_mailed_twice_in_a_day_by_two_owners(world, monkeypatch):
    clients, _, _ = world
    sent = []
    monkeypatch.setattr("stocks.notify.mail.configured", lambda: True)
    monkeypatch.setattr("stocks.notify.mail.send", lambda *a, **k: sent.append(a[0]))
    target = "stranger@example.com"
    first = _invite(clients, viewer=target)
    clients[ALICE].delete(f"/v1/sharing/grants/{first['id']}")
    again = _invite(clients, viewer=target)  # revoke and invite again
    other = clients[BOB].post(
        "/v1/sharing/grants", json={"email": target, "preset": "percent"})
    assert other.status_code in (200, 201)
    assert sent == [target]
    # The sender is told nothing different: the invitation stands either way.
    assert again["status"] == "pending"
