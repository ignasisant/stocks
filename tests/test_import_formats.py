"""A format read once: asked about where it is unclear, remembered once saved.

Every figure here is invented. The model is a script of replies that counts
its calls, because the point of both halves is the calls that are not made.
"""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from stocks import accounts
from stocks.api.app import app as fastapi_app
from stocks.portfolio import (
    autodetect,
    crypto_map,
    formats,
    llm_map,
    reconcile,
    validate,
)
from stocks.portfolio.ledger import all_transactions
from tests.patching import patch_import
from tests.test_api_import import offline  # noqa: F401 — an autouse fixture
from tests.test_crypto_reconcile import (
    TWINS,
    _grid,
    _map,
    _Model,
    _Prices,
    _spec,
    statement,
)

EMAIL = "holder@example.com"

SHARES = """Fecha valor;Clase;Nombre;Titulos;Cambio;Total;Divisa
03/04/2025;Compra;AAPL;10;100,50;1.005,00;EUR
25/04/2025;Canje Zeta;MSFT;5;0;0;EUR
26/04/2025;Canje Zeta;MSFT;2;0;0;EUR
27/04/2025;Abono Lambda;;;;50,00;EUR
"""
# Another month: no day past the twelfth, so nothing in it says which is the day.
NEXT = """Fecha valor;Clase;Nombre;Titulos;Cambio;Total;Divisa
03/05/2025;Compra;NVDA;4;200,25;801,00;EUR
04/05/2025;Canje Zeta;MSFT;3;0;0;EUR
"""
MAPPING = {
    "header_row": 0,
    "columns": {"date": 0, "action": 1, "ticker": 2, "quantity": 3, "price": 4,
                "amount": 5, "currency": 6},
    "date_format": "%d/%m/%Y", "decimal": ",", "thousands": ".",
    "action_map": {"Compra": "buy"}, "asset_class": "securities",
}


class _Down(_Model):
    """A model that cannot be reached, and counts who tried."""

    def __init__(self):
        super().__init__({})

    def complete(self, api_key, model, system, messages):
        self.asked.append(messages[0]["content"])
        raise RuntimeError("down")


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(crypto_map, "Valuer", _Prices)
    monkeypatch.setattr(llm_map, "RESOLVE_RETRY_SECONDS", 0)
    autodetect.forget()


def _read(text, model, **using):
    return autodetect.read("movs.csv", text.encode(), model, "k",
                           using=formats.Using(**using))


def _rows(found):
    return [(t.date, t.ticker, t.action, t.quantity) for t in found.result.transactions]


# ---------------------------------------------------------------- the question


def test_a_word_nobody_can_read_is_asked_about_and_a_deposit_is_not():
    found = _read(SHARES, _Model(MAPPING))
    assert _rows(found) == [("2025-04-03", "AAPL", "buy", 10)]
    [ask] = found.asks
    assert (ask.word, ask.rows, ask.asset, ask.quantity, ask.date) == (
        "Canje Zeta", 2, "MSFT", 5, "2025-04-25")
    # No price on the row, so it was no trade.
    assert ask.options == ("in", "out", "ignore")


def test_a_file_of_nothing_else_is_asked_about_too():
    text = "\n".join(SHARES.splitlines()[:1] + SHARES.splitlines()[2:4])
    found = _read(text, _Model(MAPPING))
    assert [a.word for a in found.asks] == ["Canje Zeta"]
    again = _read(text, None, said={"Canje Zeta": "in"}, recipe=found.recipe)
    assert len(_rows(again)) == 2 and again.asks == ()


def test_an_answer_reads_the_file_again_and_only_asks_for_new_names():
    first = _read(SHARES, _Model(MAPPING))
    model = _Down()
    again = _read(SHARES, model, said={"Canje Zeta": "in"}, recipe=first.recipe)
    assert _rows(again)[1:] == [("2025-04-25", "MSFT", "transfer_in", 5),
                                ("2025-04-26", "MSFT", "transfer_in", 2)]
    # MSFT was on no row the first time; what the columns are is not asked again.
    assert again.asks == () and set(model.asked) == {'["MSFT"]'}


def test_said_to_change_nothing_it_stays_out_and_is_not_asked_again():
    first = _read(SHARES, _Model(MAPPING))
    again = _read(SHARES, _Down(), said={"canje zeta": "ignore"}, recipe=first.recipe)
    assert _rows(again) == _rows(first) and again.asks == ()
    assert [s["reason"] for s in again.result.skipped].count(formats.SET_ASIDE) == 2


def test_a_cell_with_somebodys_data_in_it_is_never_a_question():
    text = SHARES.replace("Canje Zeta", "Orden 88123 de Ana")
    assert _read(text, _Model(MAPPING)).asks == ()


def test_two_words_the_totals_cannot_tell_apart_are_asked_about():
    spec = crypto_map.settle(TWINS, _spec(ADA=15.0))
    asks = crypto_map.asks(TWINS, spec, crypto_map.apply(TWINS, spec))
    # Coins came in with one of them and not with the other; neither was paid.
    assert {a.word: a.options for a in asks} == {
        "Flexi": ("reward", "in", "ignore"), "Orbit": ("reward", "in", "ignore")}
    # One answer settles the other.
    told = crypto_map.settle(TWINS, crypto_map.answered(spec, {"orbit": "reward"}))
    assert crypto_map.asks(TWINS, told, crypto_map.apply(TWINS, told)) == ()
    held = reconcile.movements(crypto_map.apply(TWINS, told).transactions)
    assert held["ADA-EUR"][0] == 15.0


def test_coins_that_arrived_nobody_knows_why_are_asked_about():
    """The totals say they came in; only the reader knows if they were earned."""
    model = _Model(_map(type_map={"Compra": "buy", "Venta": "sell",
                                  "Staking": "ignore"}))
    data = statement(brand="Acme Exchange").replace(b"Recompensa de staking", b"Orbita")
    found = autodetect.read("acme.pdf", data, model, "k", using=formats.Using())
    assert [(a.word, a.options) for a in found.asks] == [("Orbita", ("reward", "in"))]
    again = autodetect.read("acme.pdf", data, _Down(), "k", using=formats.Using(
        said={"Orbita": "reward"}, recipe=json.loads(json.dumps(found.recipe))))
    assert again.asks == ()
    assert [t.action for t in again.result.transactions].count("dividend") == 2


def test_the_readers_word_stands_against_the_totals():
    spec = crypto_map.answered(_spec(ADA=15.0), {"flexi": "ignore", "orbit": "ignore"})
    assert crypto_map.settle(TWINS, spec).type_map == {
        "flexi": "ignore", "orbit": "ignore"}


@pytest.mark.parametrize("said, paid, books, issue", [
    ("buy", True, ("buy", 5, 40), None),
    ("sell", True, ("sell", 5, 40), "validate.oversell"),
    ("dividend", True, ("dividend", 5, 200), None),
    ("in", True, ("transfer_in", 5, 40), None),
    ("out", True, ("transfer_out", 5, 40), None),
    ("ignore", True, None, None),
    # Nothing on the row says what they cost: said so, never booked in silence.
    ("in", False, ("transfer_in", 5, 0), "validate.no_cost"),
    ("out", False, ("transfer_out", 5, 0), None),
    ("ignore", False, None, None),
])
def test_what_each_answer_books_from_a_table_of_shares(said, paid, books, issue):
    text = SHARES.replace("MSFT;5;0;0", "MSFT;5;40;200") if paid else SHARES
    first = _read(text, _Model(MAPPING))
    assert said in first.asks[0].options
    again = _read(text, None, said={"Canje Zeta": said}, recipe=first.recipe)
    found = validate.validate(again.result, [], known={"AAPL", "MSFT"})
    checked = [c for c in found.checked
               if c.tx.ticker == "MSFT" and c.tx.quantity == 5]
    assert [(c.tx.action, c.tx.quantity, c.tx.price) for c in checked] == (
        [books] if books else [])
    assert [i.key for c in checked for i in c.issues] == ([issue] if issue else [])


@pytest.mark.parametrize("said, books", [
    ("reward", [("buy", 5, 0.6), ("dividend", 0, 3)]),
    ("in", [("transfer_in", 5, 0.6)]),  # at the day's value: `Prices` says 0.6
    ("out", [("transfer_out", 5, 0.6)]),
    ("ignore", []),
])
def test_what_each_answer_books_from_a_crypto_export(said, books):
    grid = _grid(("ADA", "Buy", "10", "1€", "10€", "2025-01-02"),
                 ("ADA", "Zeta", "5", "", "", "2025-01-03"))
    result = crypto_map.apply(grid, crypto_map.answered(_spec(), {"zeta": said}))
    assert [(t.action, t.quantity, t.price) for t in result.transactions[1:]] == [
        (a, q, pytest.approx(p)) for a, q, p in books]


# ------------------------------------------------------------------ the memory


def _kept(tmp_path, found, said=None):
    path = tmp_path / "import_formats.json"
    formats.remember(path, {**found.recipe, "said": said or found.recipe["said"]})
    return path


@pytest.fixture(autouse=True)
def _no_bucket(monkeypatch):
    monkeypatch.setattr("stocks.storage.persist", lambda path: None)


def test_the_next_statement_is_read_with_the_model_down(tmp_path):
    first = _read(SHARES, _Model(MAPPING))
    known = formats.load(_kept(tmp_path, first, {"Canje Zeta": "in"}))
    found = _read(NEXT, _Down(), known=known)
    assert found.recalled and found.asks == ()
    # The third of May: the first file's 25/04 is what says so.
    assert _rows(found) == [("2025-05-03", "NVDA", "buy", 4),
                            ("2025-05-04", "MSFT", "transfer_in", 3)]


def test_a_crypto_pdf_is_remembered_and_still_held_to_its_own_totals(tmp_path):
    data = statement(brand="Acme Exchange")
    first = autodetect.read("a.pdf", data, _Model(_map()), "k", using=formats.Using())
    known = formats.load(_kept(tmp_path, first))
    # The model now swears staking is a purchase; it is asked for totals only.
    model = _Model(_map(type_map={"Staking": "buy"}))
    found = autodetect.read("b.pdf", data + b"\n", model, "k",
                            using=formats.Using(known=known))
    assert found.recalled and found.result.moved == first.result.moved
    assert _rows(found) == _rows(first) and len(model.asked) == 1
    down = autodetect.read("c.pdf", data + b"\n\n", _Down(), "k",
                           using=formats.Using(known=known))
    assert _rows(down) == _rows(first) and down.result.moved == {}


@pytest.mark.parametrize("text", [
    NEXT.replace("Clase", "Tipo"),  # another header
    NEXT.replace("200,25", "1,200.25").replace("801,00", "4,801.00"),  # other figures
    NEXT.replace("Canje Zeta", "Canje Omega"),  # a word never explained
    NEXT.replace("03/05/2025", "ayer"),
])
def test_what_no_longer_fits_is_read_anew(tmp_path, text):
    known = formats.load(_kept(tmp_path, _read(SHARES, _Model(MAPPING)),
                               {"Canje Zeta": "in"}))
    model = _Model(MAPPING)
    assert not _read(text, model, known=known).recalled
    assert model.asked


def test_nothing_of_the_statement_is_kept(tmp_path):
    first = autodetect.read("a.pdf", statement(brand="Acme Exchange"), _Model(_map()),
                            "k", using=formats.Using())
    path = _kept(tmp_path, first)
    formats.remember(path, _read(SHARES, _Model(MAPPING)).recipe)
    kept = path.read_text()
    assert len(json.loads(kept)) == 2
    for value in ("ADA", "DOT", "AAPL", "MSFT", "1005", "905", "100.5", "2025-04",
                  "stated", "opening", "names", "Fecha", "Cantidad"):
        assert value not in kept, value


def test_only_what_is_known_of_a_reading_gets_through():
    dirty = {"format": "a" * 32, "route": "columns", "evil": "x", "how": {
        "columns": {"date": 0, "ticker": True, "price": -1, "bad key": 2},
        "date_format": "x" * 200, "action_map": {"Pago a Ana 612345678": "buy",
                                                 "Compra": "buy"},
        "stated": {"ADA": 3}}, "said": {"Canje": "in", "Otro": "steal"}}
    assert formats.clean(dirty) == {"route": "columns", "how": {
        "columns": {"date": 0}, "action_map": {"Compra": "buy"}}, "said": {"canje": "in"}}
    for bad in (None, [], {}, {"route": "columns"}, {"route": "columns", "how": []},
                {"route": "rm", "how": {"columns": {}}}):
        assert formats.clean(bad) is None


def test_a_row_of_data_is_not_a_header():
    assert formats.signature(["2025-01-02", "AAPL", "10", "3,5"]) == ""
    assert formats.signature(["Fecha", "Valor"]) == ""
    assert formats.signature(["Fecha ", "TIPO", "Valor", ""]) == formats.signature(
        ["fecha", "Tipo", "valor"])


def test_an_account_keeps_the_latest_formats(tmp_path, monkeypatch):
    monkeypatch.setattr(formats, "MAX_KEPT", 2)
    path, recipe = tmp_path / "f.json", {"route": "columns", "how": {"columns": {}}}
    monkeypatch.setattr(formats, "datetime", _Clock())
    for name in "abc":
        assert formats.remember(path, {**recipe, "format": name * 32})
    assert set(formats.load(path)) == {"b" * 32, "c" * 32}


class _Clock:
    n = 0

    def now(self, tz):
        self.n += 1
        return self

    def isoformat(self, timespec):
        return str(self.n)


# -------------------------------------------------------------------- over HTTP


@pytest.fixture
def account(monkeypatch, tmp_path):
    users = tmp_path / "users"
    paths = accounts.paths_for(EMAIL, None, users_dir=users)
    paths.root.mkdir(parents=True)
    paths.prefs.write_text(json.dumps({"currency": "EUR"}))
    monkeypatch.setattr(accounts, "configured_owner", lambda: None)
    monkeypatch.setattr(accounts, "paths_for",
                        lambda email, owner=None, users_dir=users: paths)
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    return paths


@pytest.fixture
def page(account, sign_in, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "t")
    return sign_in(TestClient(fastapi_app), EMAIL)


def _with(monkeypatch, model):
    patch_import(monkeypatch, "_provider", lambda paths, held=None: (model, "k"))
    return model


def _preview(page, text=SHARES, **extra):
    answer = page.post("/v1/import/preview", json={
        "filename": "movs.csv", "content": base64.b64encode(text.encode()).decode(),
        **extra})
    assert answer.status_code == 200, answer.text
    return answer.json()


def _commit(page, shown, **extra):
    keep = ("date", "ticker", "action", "quantity", "price", "currency", "fee", "note",
            "line", "ref")
    return page.post("/v1/import/commit", json={
        "filename": "movs.csv", "platform": "llm", "broker": "acme",
        "expect": shown["digest"],
        "rows": [{k: r[k] for k in keep if k in r} for r in shown["importable"]],
        **extra})


def test_asked_answered_saved_and_remembered_until_undone(page, account, monkeypatch):
    _with(monkeypatch, _Model(MAPPING))
    shown = _preview(page)
    assert [a["word"] for a in shown["asks"]] == ["Canje Zeta"]
    assert not account.import_formats.exists()  # shown is not saved

    down = _with(monkeypatch, _Down())
    said = _preview(page, said={"Canje Zeta": "in"}, recipe=shown["recipe"])
    assert said["asks"] == [] and len(said["importable"]) == 3
    assert set(down.asked) == {'["MSFT"]'}

    done = _commit(page, said, recipe=said["recipe"])
    assert done.status_code == 200, done.text
    assert len(all_transactions(account.db)) == 3

    again = _preview(page, NEXT)
    assert again["recalled"] and len(again["importable"]) == 2
    assert set(down.asked) == {'["MSFT"]', '["NVDA", "MSFT"]'}

    model = _with(monkeypatch, _Model(MAPPING))
    assert not _preview(page, NEXT, fresh=True)["recalled"] and model.asked

    assert page.delete("/v1/import/last").status_code == 200
    assert not _preview(page, NEXT)["recalled"]


def test_a_reading_corrected_by_hand_is_forgotten(page, account, monkeypatch):
    _with(monkeypatch, _Model(MAPPING))
    shown = _preview(page)
    assert _commit(page, shown).status_code == 200
    assert not account.import_formats.exists()  # no reading sent, none kept
    formats.remember(account.import_formats, shown["recipe"])
    later = _preview(page, NEXT.replace("Canje Zeta;MSFT", "Compra;MSFT"))
    assert later["recalled"]
    wrong = _commit(page, later, recipe={**later["recipe"], "wrong": True})
    assert wrong.status_code == 200, wrong.text
    assert formats.load(account.import_formats) == {}


def test_a_commit_that_writes_nothing_teaches_nothing(page, account, monkeypatch):
    _with(monkeypatch, _Model(MAPPING))
    shown = _preview(page)
    assert _commit(page, shown).status_code == 200
    for refused in ({}, {"wipe": True, "wipe_confirm": "no"}, {"rows": []}):
        answer = _commit(page, shown, recipe=shown["recipe"], **refused)
        assert answer.status_code == 422, answer.text
    assert not account.import_formats.exists()


def test_a_header_the_app_knows_is_not_read_from_memory(monkeypatch):
    spec = _spec({"Zeta": "reward"})
    grid = _grid(("ADA", "Buy", "10", "1€", "10€", "2025-01-02"),
                 ("ADA", "Zeta", "5", "", "", "2025-01-03"))
    kept = formats.clean(crypto_map.recipe(grid, spec, {"zeta": "in"}))
    known = {formats.signature(grid[0]): kept}
    text = "\n".join(",".join(r) for r in grid)
    assert _read(text, None, known=known).recalled
    monkeypatch.setattr(crypto_map, "preset_spec", lambda grid: _spec())
    found = _read(text, None, known=known)
    # The app's own reading, with what the reader said a word means.
    assert not found.recalled
    assert [t.action for t in found.result.transactions] == ["buy", "transfer_in"]


def test_an_oversized_or_unknown_answer_is_refused(page, monkeypatch):
    _with(monkeypatch, _Model(MAPPING))
    for extra in ({"recipe": {"x": "y" * 200_000}}, {"said": {"Canje": "steal"}}):
        answer = page.post("/v1/import/preview", json={
            "filename": "m.csv", "content": base64.b64encode(b"a").decode(), **extra})
        assert answer.status_code == 422
