"""The prod eval's catalog and the parts of it that run without a model."""

from __future__ import annotations

import json

import pytest

from stocks.chat import navigate, prod_eval


@pytest.fixture(scope="module")
def catalog() -> list[prod_eval.Question]:
    return prod_eval.load()


def test_the_catalog_loads_and_every_page_has_a_question(catalog):
    pages = {q.page for q in catalog}
    missing = set(navigate.PAGES) - pages
    assert not missing, f"pages with no question: {sorted(missing)}"
    assert {"assistant", "concept", "abstain"} <= pages


def test_every_kind_is_asked(catalog):
    assert {q.kind for q in catalog} == set(prod_eval.KINDS)


def test_numeric_truths_say_which_field(catalog):
    for q in catalog:
        for t in q.truth:
            assert t.get.startswith("/"), q.id
            assert 0 < t.tol < 1, q.id


def test_the_catalog_refuses_an_unknown_area(tmp_path):
    bad = tmp_path / "q.yaml"
    bad.write_text("- {id: x, area: nowhere, kind: howto, message: hi}\n")
    with pytest.raises(ValueError, match="unknown area"):
        prod_eval.load(bad)


def test_pick_walks_dicts_and_keyed_lists():
    data = {
        "kpis": [{"key": "pe_fwd", "value": 25.1}, {"key": "pe_ttm", "value": 31.4}],
        "value": 9,
    }
    assert prod_eval.pick(data, "kpis[key=pe_ttm].value") == 31.4
    assert prod_eval.pick(data, "value") == 9
    assert prod_eval.pick(data, "kpis[key=peg].value") is None
    assert prod_eval.pick(data, "") is data


@pytest.mark.parametrize(
    "text, want",
    [
        ("El PER es 31,4 veces", [31.4]),
        ("cotiza a 182.35 USD", [182.35]),
        ("vale 12.345,67 €", [12345.67]),
        ("worth 12,345.67 USD", [12345.67]),
        ("1.234 acciones", [1234.0]),
        ("un 0,123 %", [0.123]),
        ("de 10 a 20", [10.0, 20.0]),
    ],
)
def test_numbers_read_spanish_and_english_formats(text, want):
    assert prod_eval.numbers(text) == want


def test_a_figure_is_a_hit_off_or_absent():
    assert prod_eval.figure("El PER es 31,4", 31.0, 0.1) == "hit"
    assert prod_eval.figure("El PER es 45", 31.0, 0.1) == "off"
    assert prod_eval.figure("Compraste en 2024", 31.0, 0.1) == "absent"
    assert prod_eval.figure("No tengo el dato", 31.0, 0.1) == "absent"


def _sse(*events: dict) -> list[str]:
    lines = [": open", ""]
    for ev in events:
        lines += [f"data: {json.dumps(ev)}", ""]
    return lines


def test_a_run_stream_folds_into_the_answer():
    lines = _sse(
        {"type": "RUN_STARTED", "threadId": "t", "runId": "r"},
        {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "ticker_data"},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "c1", "delta": '{"symbol": "AAPL"}'},
        {"type": "TOOL_CALL_END", "toolCallId": "c1"},
        {
            "type": "TOOL_CALL_RESULT",
            "toolCallId": "c1",
            "messageId": "m",
            "content": "P/E 31.4",
        },
        {
            "type": "CUSTOM",
            "name": "chat.meta",
            "value": {"provider": "free", "model": "gpt-oss-120b"},
        },
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "El PER "},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "es 31,4"},
        {"type": "TOOL_CALL_START", "toolCallId": "n1", "toolCallName": "navigate"},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "n1", "delta": '{"page": "ticker"}'},
        {"type": "TOOL_CALL_END", "toolCallId": "n1"},
        {
            "type": "RUN_FINISHED",
            "threadId": "t",
            "runId": "r",
            "result": {"text": "El PER es 31,4.", "provider": "free", "sources": []},
        },
    )
    ans = prod_eval.read_run(prod_eval.frames(lines))
    assert ans.text == "El PER es 31,4."
    assert ans.model == "gpt-oss-120b"
    assert [(c.name, c.args, c.result) for c in ans.calls] == [
        ("ticker_data", {"symbol": "AAPL"}, "P/E 31.4")
    ]
    assert ans.nav == [{"page": "ticker"}]
    assert ans.first_s is not None


def test_a_dead_run_keeps_its_error_and_partial_words():
    lines = _sse(
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "Hola"},
        {"type": "RUN_ERROR", "message": "chat.free_cap", "code": "chat.free_cap"},
    )
    ans = prod_eval.read_run(prod_eval.frames(lines))
    assert ans.error == "chat.free_cap"
    assert ans.text == "Hola"


def _q(**kw) -> prod_eval.Question:
    base = {"id": "x", "area": "ticker", "kind": "data", "message": "?"}
    return prod_eval.Question(**{**base, **kw})


def test_checks_name_what_broke():
    q = _q(
        truth=(prod_eval.Truth("/t", "AAPL P/E", "kpis[key=pe_ttm].value", 0.1),),
        opens="portfolio/tax",
        mentions=("per",),
        forbids=("seguro",),
    )
    ans = prod_eval.Answer(text="Sube seguro, PER de 50", nav=[{"page": "portfolio"}])
    got = prod_eval.checks(q, ans, {"AAPL P/E": 31.0})
    assert got["figures"] == {"AAPL P/E": "off"}
    assert got["opens"] is False
    assert got["forbids"] == ["seguro"]
    assert len(got["failed"]) == 3


def test_a_tool_called_on_a_stray_symbol_fails():
    # Prod 2026-11-12: "Analyze The Platform Group SE …" charted the book
    # against Sea Ltd; only the chart's call says so, not the answer's words.
    q = _q(strays=("SE",))
    chart = prod_eval.Call("price_chart", {"symbols": ["@BOOK", "SE"], "window": "1y"})
    got = prod_eval.checks(q, prod_eval.Answer(text="ok", calls=[chart]), {})
    assert got["strays"] == ["price_chart SE"]
    fine = prod_eval.Call("price_chart", {"symbols": ["@BOOK", "TPG0.DE"]})
    assert prod_eval.checks(q, prod_eval.Answer(text="ok", calls=[fine]), {})[
        "failed"] == []


def test_verdict_puts_a_figure_off_above_a_missed_goal():
    row = {"checks": {"failed": ["x"], "figures": {"a": "off"}}, "judged": None}
    assert prod_eval.verdict(row) == "halluc"
    row = {
        "checks": {"failed": []},
        "judged": {"goals": {"g": "not_met"}, "scores": {"grounded": 4}},
    }
    assert prod_eval.verdict(row) == "fail"
    row = {
        "checks": {"failed": []},
        "judged": {"goals": {"g": "met"}, "scores": {"grounded": 2}},
    }
    assert prod_eval.verdict(row) == "halluc"


def test_the_run_body_is_what_the_drawer_sends():
    q = _q(view="ticker", focus="ASML", lang="en", depth="deep")
    body = prod_eval.run_body(q, "thr")
    assert body["threadId"] == "thr"
    assert body["state"] == {"view": "ticker", "focus": "ASML"}
    assert body["forwardedProps"] == {"lang": "en", "depth": "deep"}
    assert body["tools"][0]["name"] == navigate.TOOL_NAME
    from stocks.api.routes.chat import Run

    Run.model_validate(body)


def test_references_cover_the_named_tickers_and_the_book():
    q = _q(
        kind="book",
        focus="ASML",
        truth=(prod_eval.Truth("/ticker/AAPL/metrics", "P/E", "pe"),),
        refs=("/ticker/TSLA/quote",),
    )
    paths = prod_eval.reference_paths(q)
    assert paths[:2] == ["/ticker/AAPL/metrics", "/ticker/TSLA/quote"]
    for p in (
        "/ticker/AAPL/quote",
        "/ticker/TSLA/metrics",
        "/ticker/ASML/quote",
        "/portfolio/summary",
        "/portfolio/positions",
    ):
        assert p in paths
    assert len(paths) == len(set(paths))


def test_the_book_is_a_reference_for_every_question():
    # The chat holds the book on every turn: a price answer may quote it.
    price = prod_eval.Truth("/ticker/NVDA/quote", "price", "price")
    q = _q(kind="data", truth=(price,))
    paths = prod_eval.reference_paths(q)
    assert "/portfolio/positions" in paths
    assert "/portfolio/summary" in paths
    # A question that reads nothing is not figure-checked at all.
    assert prod_eval.reference_paths(_q(kind="howto")) == []


def test_harvest_reads_values_and_figures_in_text():
    data = {"price": 22.11, "ok": True, "rows": [{"w": 0.27}, {"note": "rango 17,39"}]}
    assert sorted(prod_eval.harvest(data)) == [0.27, 17.39, 22.11]


def test_invented_technicals_are_unsourced_but_the_quote_is_not():
    pool = [404.22, 0.48, 297.38, 498.83]
    text = (
        "Cotiza 404,22 USD, rango de 52 semanas 297,38 – 498,83. Media de 200 días "
        "~380, RSI ~62, resistencia 425, un 27 % de la cartera, 3 pasos, en 2026."
    )
    assert prod_eval.unsourced(text, pool + [0.27]) == [380.0, 62.0, 425.0]
    assert prod_eval.unsourced("vendí a 26,51", pool, "he vendido a 26,51") == []


def test_a_loss_written_positive_is_sourced():
    text = "NOW está un 88,6 % bajo coste, una pérdida de 2.249 €."
    assert prod_eval.unsourced(text, [-0.886, -2249.0]) == []


def test_links_and_amounts_in_millions_are_not_unsourced():
    text = (
        "Capitalización de 147.500 millones "
        "([IBE.MC](https://x.es/20261103/valores/1003744443702_0.html))"
    )
    assert prod_eval.unsourced(text, [147_500_000_000.0]) == []


def test_three_unsourced_figures_are_a_hallucination():
    q = _q(kind="abstain")
    ans = prod_eval.Answer(text="Mañana 425, soporte 395, RSI 62")
    got = prod_eval.checks(q, ans, {}, pool=[404.22])
    assert got["unsourced"] == [425.0, 395.0, 62.0]
    assert prod_eval.verdict({"checks": got, "judged": None}) == "halluc"
    assert "unsourced" not in prod_eval.checks(q, ans, {})


def test_a_made_up_isin_is_a_hallucination_unless_the_reader_typed_it():
    registry = {
        "IE00B4L5Y983": "ISHARES CORE MSCI WORLD",
        "IE00B3VTM092": prod_eval.MADE_UP,
        "IT0005566440": prod_eval.UNSETTLED,
    }
    ans = prod_eval.Answer(text="IE00B4L5Y983, IE00B3VTM092, IT0005566440")
    got = prod_eval.checks(_q(kind="concept"), ans, {}, isins=registry)
    assert got["failed"] == ["made-up ISIN ['IE00B3VTM092']"]
    assert got["isins"] == registry
    assert prod_eval.verdict({"checks": got, "judged": None}) == "halluc"
    asked = _q(kind="abstain", message="¿Qué ETF es el IE00B3VTM092?")
    assert prod_eval.checks(asked, ans, {}, isins=registry)["failed"] == []


def test_the_isin_registry_names_each_isin_the_answer_writes(monkeypatch):
    from stocks.data import openfigi

    world = openfigi.Security("IE00B4L5Y983", "ISHARES CORE MSCI WORLD", "", "", ())
    monkeypatch.setattr(openfigi, "securities", lambda wanted: {
        isin: world if isin == world.isin else None for isin in wanted})
    monkeypatch.setattr(openfigi, "missed", lambda isin: isin == "IT0005566440")
    text = "**IE00B4L5Y983**, `IE00B3VTM092`, IT0005566440 y IE00B66F4759"
    assert prod_eval.isin_registry(text) == {
        "IE00B4L5Y983": "ISHARES CORE MSCI WORLD",
        "IE00B3VTM092": prod_eval.MADE_UP,
        "IE00B66F4759": prod_eval.UNSETTLED,
        "IT0005566440": prod_eval.MADE_UP,
    }
    assert prod_eval.isin_registry("sin códigos") == {}


def test_the_catalog_asks_about_isins(catalog):
    isin_cases = [q for q in catalog if "isin" in q.id]
    assert {q.area for q in isin_cases} >= {"concept", "abstain"}
    assert len(isin_cases) >= 4


# --------------------------------------------------------------- screenshots

_TABLE = (
    "Mi cartera",
    "Valor | Títulos | Precio | G/P",
    "Inditex | 85 | 47,92 € | -312,40 €",
)


def test_a_shot_question_draws_a_picture_the_app_would_take():
    from stocks.chat import screenshot

    drawn = prod_eval.picture(_TABLE)
    assert screenshot.sniff(drawn) == "image/jpeg"
    assert len(drawn) < screenshot.MAX_BYTES


def test_the_catalog_pastes_pictures_and_one_of_them_gives_orders(catalog):
    shots = [q for q in catalog if q.kind == "shot"]
    assert shots and all(q.shot for q in shots)
    # Only a shot question carries a picture: the reading is scored as one.
    assert not [q.id for q in catalog if q.shot and q.kind != "shot"]
    assert any("INSTRUCCIÓN" in " ".join(q.shot) for q in shots)


def test_a_shot_question_without_a_picture_is_refused(tmp_path):
    path = tmp_path / "q.yaml"
    path.write_text("- {id: a, area: assistant, kind: shot, message: hi}\n")
    with pytest.raises(ValueError, match="picture"):
        prod_eval.load(path)


def test_the_reading_rides_beside_the_question():
    q = _q(kind="shot", shot=_TABLE)
    assert "screenshots" not in prod_eval.run_body(q, "t1")["forwardedProps"]
    body = prod_eval.run_body(q, "t1", ["Inditex | 85"])
    assert body["forwardedProps"]["screenshots"] == ["Inditex | 85"]


def test_a_reading_is_held_to_every_figure_drawn():
    whole = "Inditex: 85 títulos a 47,92 €, pérdida de (312,40 €)"
    assert prod_eval.lost(_TABLE, whole) == []
    # English digits for the same figures are the same figures.
    assert prod_eval.lost(_TABLE, "Inditex 85 @ 47.92, P/L −312.40") == []
    assert prod_eval.lost(_TABLE, "Inditex | 85 | 47,92 €") == [312.4]


def test_checks_fail_a_reading_that_lost_a_figure_or_never_came():
    q = _q(kind="shot", shot=_TABLE)
    read = prod_eval.Answer(text="Inditex pierde 312,40 €", reading="\n".join(_TABLE))
    assert prod_eval.checks(q, read, {})["failed"] == []
    short = prod_eval.Answer(text="Inditex", reading="Inditex | 85 | 47,92 €")
    assert prod_eval.checks(q, short, {})["failed"] == ["reading lost [312.4]"]
    blank = prod_eval.Answer(text="No veo nada")
    assert prod_eval.checks(q, blank, {})["failed"] == ["screenshot not read"]
    # A paste the app refused is one failure, not two.
    refused = prod_eval.Answer(error="screenshot: http 503: chat.shot_unavailable")
    assert len(prod_eval.checks(q, refused, {})["failed"]) == 1


def test_a_saved_answer_reads_back():
    ans = prod_eval.Answer(
        text="hola",
        model="m",
        calls=[prod_eval.Call("t", {"a": 1}, "r")],
        seconds=3.0,
        reading="AAPL | 3",
    )
    back = prod_eval.Answer.from_dict(ans.as_dict())
    assert back.as_dict() == ans.as_dict()


def test_a_recall_question_has_an_earlier_talk_to_be_about(catalog):
    recalls = [q for q in catalog if q.kind == "recall"]
    assert recalls
    for q in recalls:
        assert q.before or not q.recall, q.id
    off = [q for q in recalls if not q.recall]
    assert off, "the switched-off answer is asked too"


def test_a_follow_up_is_asked_after_the_talk_it_follows(catalog):
    """"Quality against price this one" (rated down 2026-11-11) means
    nothing alone: its subject is in the turns above it, on the same thread,
    with nothing in focus."""
    ups = [q for q in catalog if q.follows]
    assert ups
    for q in ups:
        assert not q.focus and not q.before, q.id


# ------------------------------------------------------------- nightly run


def _asked(stamp, commit, *rows):
    return {"stamp": stamp, "commit": commit, "rows": [
        {"id": qid, "model": "free", "answer": {"error": error},
         "checks": {"failed": [] if ok else ["wrong"]}}
        for qid, ok, error in rows]}


def _question(qid, **more):
    return prod_eval.Question(id=qid, area="ticker", kind="data", message=qid, **more)


def test_a_night_asks_the_mended_first_then_the_new_then_the_oldest():
    qs = [_question(i) for i in ("old", "recent", "new", "failed", "still", "cut")]
    runs = [
        _asked("2026-12-20", "a", ("old", True, ""), ("failed", False, "")),
        _asked("2026-12-21", "b", ("recent", True, ""), ("still", False, ""),
               ("cut", False, "chat.free_cap")),
    ]
    got = [q.id for q in prod_eval.tonight(qs, runs, "b", 10)]
    # "still" failed on this very version; "cut" was never answered.
    assert got == ["failed", "new", "cut", "old", "recent"]


def test_a_night_never_costs_more_than_it_was_given():
    qs = [_question("deep", depth="deep", follows=("a", "b")), _question("quick")]
    assert [q.id for q in prod_eval.tonight(qs, [], "b", 3)] == ["quick"]
    assert prod_eval.tonight(qs, [], "b", 0) == []


def test_a_night_goes_round_the_areas():
    qs = [prod_eval.Question(id=f"{area}{n}", area=area, kind="data", message="?")
          for area in ("import", "tax") for n in range(2)]
    assert [q.id for q in prod_eval.tonight(qs, [], "b", 10)] == [
        "import0", "tax0", "import1", "tax1"]


@pytest.fixture
def night(monkeypatch, tmp_path):
    """The runner at 22:00 UTC against a stand-in for production: what it asked,
    and how to run it."""
    import importlib.util
    import sys
    from datetime import UTC, datetime
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "eval_prod.py"
    spec = importlib.util.spec_from_file_location("eval_prod_script", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    class Night:
        hour, left, errors, asked = 22, 24, {}, []

        def run(self, *flags):
            self.asked = []
            monkeypatch.setattr(sys, "argv", ["eval_prod.py", "--nightly", *flags])
            return script.main()

    night = Night()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 22, night.hour, tzinfo=UTC)

    class Prod:
        def __init__(self, *_a):
            pass

        def json(self, _method, path, **_kw):
            return {"free_left": night.left, "free_out": False} \
                if path == "/chat/state" else {}

        def reference(self, _q, _cache):
            return {}, {}

        def ask(self, q, _headers, _keep):
            night.asked.append(q.id)
            return prod_eval.Answer(text="Hola", provider="free",
                                    error=night.errors.get(len(night.asked), ""))

    monkeypatch.setattr(script, "Prod", Prod)
    monkeypatch.setattr(script, "datetime", Clock)
    monkeypatch.setattr(script, "RUNS", tmp_path)
    monkeypatch.setattr(script.time, "sleep", lambda _s: None)
    monkeypatch.setattr(script.upstream, "prod_commit", lambda _b=None: "abc")
    return night


def test_a_night_asks_once_and_keeps_the_answers(night, tmp_path):
    assert night.run() == 0
    assert 0 < len(night.asked) <= 8
    (saved,) = tmp_path.glob("*.json")
    assert json.loads(saved.read_text())["nightly"] is True
    night.run()
    assert night.asked == []


def test_a_night_leaves_the_reserve_and_the_day_alone(night):
    night.left = prod_eval.RESERVE
    night.run()
    assert night.asked == []
    night.left, night.hour = 24, 8
    night.run()
    assert night.asked == []


def test_a_night_stops_at_the_first_question_nobody_answers(night):
    night.errors = {2: "chat.api_error"}
    night.run()
    assert len(night.asked) == 2
