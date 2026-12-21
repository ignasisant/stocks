"""Thumbs on chat answers, and the search fixes that came with them.

A rating names the answer by the id `_record` gave it, lands on the stored
turn (so a reload draws the thumb), and a vote — not a clear — copies the
question, the answer and what it was built from into the operator's feedback
store. The rest is what made the answer that prompted all this bad: a refused
key that kept leading the research, and a follow-up ("¿por qué ha subido
hoy?") that searched for its own words with no ticker in them.
"""

# The API fixtures are borrowed from test_api_chat, and a test naming one as
# a parameter reads to ruff as redefining the import.
# ruff: noqa: F811

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stocks import llm
from stocks.chat import conversations, engine
from stocks.chat import websearch as chat_web
from stocks.web import feedback
from tests.patching import patch_engine

from .test_api_chat import (  # noqa: F401 — fixtures
    AUTH,
    EMAIL,
    FakeProvider,
    account,
    client,
    events,
    finished,
    proposes,
    run,
    served,
    signed_in,
    token,
)

# Recent, so the thread is not an idle one (`conversations.KEEP_DAYS`); fixed, so a
# rating that touched `updated` would show.
STAMP = (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="seconds")


@pytest.fixture
def sink(monkeypatch, tmp_path):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", tmp_path / "feedback")
    monkeypatch.setattr(feedback.storage, "persist", lambda path: None)
    return tmp_path / "feedback"


@pytest.fixture(autouse=True)
def fresh_memo():
    llm._rejected.clear()
    yield
    llm._rejected.clear()


def _answered(signed_in) -> tuple[str, str]:
    """(thread id, answer id) of the one turn `served` answers."""
    stream = events(signed_in.post("/v1/chat/runs", json=run("hola")).text)
    tid = finished(stream)["result"]["id"]
    thread = signed_in.get("/v1/chat/conversations").json()["conversations"][0]
    return thread["id"], tid


# ------------------------------------------------------------------- storage


def test_rate_turn_sets_and_clears_without_touching_updated(tmp_path):
    path = tmp_path / "chat.json"
    book = {"conversations": [{
        "id": "c1", "title": "t", "updated": STAMP,
        "messages": [{"role": "user", "content": "why up?"},
                     {"role": "assistant", "content": "because", "id": "a1"}],
    }], "active": "c1"}
    conversations.save_book(book, path)

    found = conversations.rate_turn("a1", "down", path)
    assert found["question"] == "why up?"
    assert found["answer"]["rating"] == "down"
    conv = conversations.load_book(path)["conversations"][0]
    assert conv["messages"][1]["rating"] == "down"
    assert conv["updated"] == STAMP

    conversations.rate_turn("a1", None, path)
    book = conversations.load_book(path)
    assert "rating" not in book["conversations"][0]["messages"][1]
    assert conversations.rate_turn("nope", "up", path) is None
    assert conversations.rate_turn("", "up", path) is None


def test_every_answer_keeps_its_own_rating(tmp_path):
    # A follow-up is an answer too: the report that prompted this rated the
    # first answer and found no thumbs on the two after it.
    path = tmp_path / "chat.json"
    book = {"conversations": [
        {"id": "c1", "title": "t", "updated": STAMP, "messages": [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "one", "id": "a1"},
            {"role": "user", "content": "second"},
            {"role": "assistant", "content": "two", "id": "a2"},
        ]},
        {"id": "c2", "title": "u", "updated": STAMP, "messages": [
            {"role": "user", "content": "other"},
            {"role": "assistant", "content": "three", "id": "b1", "rating": "up"},
        ]},
    ], "active": "c1"}
    conversations.save_book(book, path)

    conversations.rate_turn("a1", "up", path)
    found = conversations.rate_turn("a2", "down", path)
    c1, c2 = conversations.load_book(path)["conversations"]
    assert c1["messages"][1]["rating"] == "up"
    assert c1["messages"][3]["rating"] == "down"
    # Another conversation's rating is its own.
    assert c2["messages"][1]["rating"] == "up"
    # What led up to the rated answer, without the question itself.
    assert found["thread"] == "c1" and found["question"] == "second"
    assert found["history"] == [{"role": "user", "content": "first"},
                                {"role": "assistant", "content": "one"}]


# ----------------------------------------------------------------------- API


def test_a_finished_turn_names_its_answer(client, account, signed_in, served):
    served()
    thread, tid = _answered(signed_in)
    assert tid
    turns = signed_in.get(f"/v1/chat/conversations/{thread}").json()["messages"]
    assert turns[1]["id"] == tid
    assert turns[1].get("rating") is None


def test_a_thumb_lands_on_the_turn_and_a_reload_draws_it(
    client, account, signed_in, served, sink
):
    served()
    thread, tid = _answered(signed_in)
    response = signed_in.put(f"/v1/chat/turns/{tid}/rating", json={"vote": "up"})
    assert response.status_code == 200 and response.json() == {"vote": "up"}
    turns = signed_in.get(f"/v1/chat/conversations/{thread}").json()["messages"]
    assert turns[1]["rating"] == "up"

    cleared = signed_in.put(f"/v1/chat/turns/{tid}/rating", json={"vote": None})
    assert cleared.json() == {"vote": None}
    turns = signed_in.get(f"/v1/chat/conversations/{thread}").json()["messages"]
    assert turns[1].get("rating") is None
    # One copy for the vote, none for the clear.
    assert len(list(sink.glob("*.json"))) == 1


def test_a_thumbs_down_tells_the_operator_what_missed(
    client, account, signed_in, served, sink
):
    served()
    _thread, tid = _answered(signed_in)
    signed_in.put(f"/v1/chat/turns/{tid}/rating",
                  json={"vote": "down", "reason": "made_up", "note": "search it"})
    (copy,) = sink.glob("*.json")
    data = json.loads(copy.read_text())
    assert data["kind"] == "rating" and data["vote"] == "down"
    assert data["reason"] == "made_up" and data["text"] == "search it"
    assert data["question"] == "hola" and data["answer"] == "Hola mundo"
    assert data["provider"] == "fake" and data["turn"] == tid
    assert data["thread"] and data["history"] == []


def test_an_app_action_is_rated_like_an_answer(
    client, account, signed_in, served, sink, proposes
):
    """The classifier read the message, and a misread ("añádelas" adding one
    of six) is what the thumbs catch — so the action's line carries them too,
    and the operator's copy says which action it was."""
    from stocks.chat.tools import Action

    served()
    proposes(Action("add_ticker", "AAOI", {"more": ["NBIS"]}))
    stream = events(signed_in.post("/v1/chat/runs", json=run("añade AAOI NBIS")).text)
    tid = finished(stream)["result"]["id"]
    assert tid
    signed_in.put(f"/v1/chat/turns/{tid}/rating", json={"vote": "down"})
    (copy,) = sink.glob("*.json")
    data = json.loads(copy.read_text())
    assert data["action"] == "add_ticker" and data["question"] == "añade AAOI NBIS"


def test_a_thumbs_up_keeps_what_the_reader_wrote(
    client, account, signed_in, served, sink
):
    served()
    _thread, tid = _answered(signed_in)
    signed_in.put(f"/v1/chat/turns/{tid}/rating",
                  json={"vote": "up", "reason": "wrong", "note": "  clear table "})
    (copy,) = sink.glob("*.json")
    data = json.loads(copy.read_text())
    assert data["vote"] == "up" and data["text"] == "clear table"
    # What went wrong is a thumbs-down's question only.
    assert data["reason"] == ""


def test_rating_an_unknown_answer_is_a_404(client, account, signed_in, sink):
    response = signed_in.put("/v1/chat/turns/abc123/rating", json={"vote": "up"})
    assert response.status_code == 404


def test_a_rating_refuses_what_it_does_not_know(client, account, signed_in, sink):
    for body in ({"vote": "meh"}, {"vote": "down", "reason": "boring"},
                 {"vote": "up", "extra": 1}):
        assert signed_in.put("/v1/chat/turns/x/rating", json=body).status_code == 422


def test_a_token_cannot_rate(client, account, sink):
    response = client.put("/v1/chat/turns/x/rating", json={"vote": "up"},
                          headers=AUTH, params={"account": EMAIL})
    assert response.status_code == 403
    assert not sink.exists()


# ------------------------------------------------------- a whole thread


def test_rate_thread_keeps_the_verdict_without_touching_updated(tmp_path):
    path = tmp_path / "chat.json"
    conversations.save_book({"conversations": [{
        "id": "c1", "title": "t", "updated": STAMP,
        "messages": [{"role": "user", "content": "a"},
                     {"role": "assistant", "content": "b", "id": "a1"},
                     {"role": "user", "content": "c"}],
    }], "active": "c1"}, path)
    found = conversations.rate_thread("c1", "fine", path)
    assert found["turns"] == 2 and [h["content"] for h in found["history"]] == [
        "a", "b", "c"]
    (meta,) = conversations.list_conversations(path)
    assert meta["rated"] == "fine" and meta["updated"] == STAMP
    assert conversations.rate_thread("nope", "good", path) is None
    with pytest.raises(ValueError):
        conversations.rate_thread("c1", "meh", path)


def test_a_thread_verdict_is_listed_and_copied_for_the_operator(
    client, account, signed_in, served, sink
):
    served()
    thread, _tid = _answered(signed_in)
    listed = signed_in.get("/v1/chat/conversations").json()["conversations"]
    assert listed[0]["rated"] == ""
    response = signed_in.put(f"/v1/chat/conversations/{thread}/rating",
                             json={"score": "bad"})
    assert response.status_code == 200 and response.json() == {"score": "bad"}
    listed = signed_in.get("/v1/chat/conversations").json()["conversations"]
    assert listed[0]["rated"] == "bad"
    (copy,) = sink.glob("*.json")
    data = json.loads(copy.read_text())
    assert data["kind"] == feedback.THREAD_RATING and data["score"] == "bad"
    assert data["thread"] == thread and data["turns"] == 1
    assert [h["content"] for h in data["history"]] == ["hola", "Hola mundo"]


def test_closing_the_ask_is_kept_but_files_nothing(
    client, account, signed_in, served, sink
):
    served()
    thread, _tid = _answered(signed_in)
    response = signed_in.put(f"/v1/chat/conversations/{thread}/rating",
                             json={"score": "dismissed"})
    assert response.status_code == 200
    listed = signed_in.get("/v1/chat/conversations").json()["conversations"]
    assert listed[0]["rated"] == "dismissed"
    assert not sink.exists() or not list(sink.glob("*.json"))


def test_a_thread_rating_refuses_what_it_does_not_know(
    client, account, signed_in, sink
):
    assert signed_in.put("/v1/chat/conversations/c_nope/rating",
                         json={"score": "good"}).status_code == 404
    for body in ({"score": "meh"}, {"score": "good", "extra": 1}, {}):
        assert signed_in.put("/v1/chat/conversations/x/rating",
                             json=body).status_code == 422


def test_a_token_cannot_rate_a_thread(client, account, sink):
    response = client.put("/v1/chat/conversations/x/rating", json={"score": "good"},
                          headers=AUTH, params={"account": EMAIL})
    assert response.status_code == 403
    assert not sink.exists()


# ------------------------------------------------------- refused-key memo


class Keyed:
    needs_key = True

    def __init__(self, pid):
        self.id = pid

    def error_key(self, exc):
        return "chat.invalid_key" if "401" in str(exc) else None


def test_a_refused_key_goes_to_the_back_of_the_research_order():
    byok, free = Keyed("openai"), Keyed("groq")
    atts = [(byok, "sk-bad", "m"), (free, "gk", "m")]
    llm.note_failure(byok, "sk-bad", RuntimeError("Error code: 401"))
    assert llm.rejected(byok, "sk-bad")
    assert not llm.rejected(byok, "sk-other")
    assert [p.id for p, _k, _m in engine.answerable({}, atts)] == ["groq", "openai"]


def test_a_failure_that_is_not_a_refusal_keeps_the_key_in_front():
    byok = Keyed("openai")
    llm.note_failure(byok, "sk-ok", RuntimeError("timeout"))
    assert not llm.rejected(byok, "sk-ok")


def test_a_refusal_is_forgotten_after_its_ttl(monkeypatch):
    byok = Keyed("openai")
    llm.note_failure(byok, "sk-bad", RuntimeError("401"))
    real = llm.time.monotonic
    monkeypatch.setattr(llm.time, "monotonic", lambda: real() + llm.REJECTED_TTL_S + 1)
    assert not llm.rejected(byok, "sk-bad")


# ------------------------------------------------------------- follow-ups


def test_topic_ticker_reads_the_last_answer_s_page_link():
    history = [
        {"role": "user", "content": "¿por qué ha subido Shopify hoy?"},
        {"role": "assistant", "content": "...", "nav": {"ticker": "shop"}},
        {"role": "user", "content": "¿venderías?"},
        {"role": "assistant", "content": "..."},
    ]
    assert engine.topic_ticker(history) == "SHOP"
    assert engine.topic_ticker(history[2:]) == ""


def test_a_newer_subject_ends_the_older_topic():
    """"Mira premarket" after "Resultados ServiceNow de hoy." searched for
    CHILLGUY: the only page link in the thread was older than the question
    that changed the subject, and the topic was read off links alone."""
    history = [
        {"role": "user", "content": "¿Cómo borro chillguy?"},
        {"role": "assistant", "content": "...",
         "nav": {"page": "ticker", "ticker": "CHILLGUY-EUR"}},
        {"role": "user", "content": "Resultados ServiceNow de hoy."},
        {"role": "assistant", "content": "**ServiceNow (NOW)** ..."},
    ]
    assert engine.topic_ticker(history) == ""
    # Named by its symbol, the newer subject is the topic.
    history[2] = {"role": "user", "content": "Resultados de NOW hoy"}
    assert engine.topic_ticker(history) == "NOW"
    ctx = engine.web_context([*history, {"role": "user", "content": "Mira premarket"}])
    assert "about NOW" in ctx and "CHILLGUY" not in ctx


def test_a_follow_up_searches_for_the_conversation_s_ticker():
    queries = chat_web.heuristic_queries(
        "porque ha subido hoy",
        "Today is 2026-10-05.\nThe conversation is about SHOP.",
    )
    assert queries and queries[0].startswith("SHOP")


def test_a_price_follow_up_searches_the_answer_s_tickers_not_the_page():
    """Prod 2026-11-02: "No me has dicho el precio exacto" after an answer on
    TSM, NOW and ASML searched "Alphabet GOOG stock price" from the GOOG page."""
    history = [
        {"role": "user", "content": "Analiza las noticias de los candidatos"},
        {"role": "assistant", "content": "**TSM**, **NOW** y **ASML**: ..."},
        {"role": "user", "content": "No me has dicho el precio exacto"},
    ]
    known = {t: t for t in ("TSM", "NOW", "ASML", "GOOG")}
    view = "Current view: The ticker in focus is GOOG."
    ctx = engine.web_context(history, view, known)
    assert "conversation is about TSM, NOW, ASML" in ctx
    queries = chat_web.heuristic_queries(history[-1]["content"], ctx)
    assert queries and queries[0].startswith("TSM NOW ASML")
    assert "GOOG" not in queries[0]
    # A message about the page itself still searches it.
    history[-1] = {"role": "user", "content": "¿Por qué ha subido hoy?"}
    ctx = engine.web_context(history, view, known)
    assert chat_web.heuristic_queries(history[-1]["content"], ctx)[0].startswith(
        "GOOG")


def test_the_open_page_is_not_the_subject_of_a_question_about_the_book():
    """Local review 2026-10-30: the search read "BKNG ¿Qué empresas de mi
    cartera presentan resultados…" with Booking's page open."""
    queries = chat_web.heuristic_queries(
        "¿Qué empresas de mi cartera presentan resultados en 7 días?",
        "Today is 2026-10-30.\nThe ticker in focus is BKNG.",
    )
    assert queries and not queries[0].startswith("BKNG")


def test_asking_for_the_internet_is_a_reason_to_search():
    ctx = "Today is 2026-10-05.\nThe conversation is about SHOP."
    for ask in ("busca en internet el motivo real",
                "can you look it up",
                "dime la razón"):
        assert chat_web.heuristic_queries(ask, ctx), ask


# ------------------------------------------------------ searching by default


def test_the_heuristic_searches_unless_the_message_needs_nothing_outside():
    ctx = "Today is 2026-10-05.\nThe conversation is about SHOP."
    for ask in ("¿venderías?", "qué opinas de Shopify", "is it a buy?"):
        assert chat_web.heuristic_queries(ask, ctx), ask
    for quiet in ("gracias", "hola!", "¿qué es un PER?", "what is an ETF?",
                  "cuánto llevo ganado en mi cartera", "how do I import my trades"):
        assert chat_web.heuristic_queries(quiet) == [], quiet


class _Researcher(FakeProvider):
    """A provider whose own lookup ran and fetched a quote, but no page."""

    classifier_model = "fake-1"

    def supports_tools(self):
        return True

    def run_tools(self, api_key, model, system, messages, tools, execute,
                  max_rounds=3, stop=None):
        from stocks.llm import ToolCall, ToolRun

        out = execute("get_quotes", {"tickers": "SHOP"})
        return ToolRun("DONE", [ToolCall("get_quotes", {"tickers": "SHOP"}, out)])


def _searched(monkeypatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def collect(queries, message="", day=True):
        seen.append(list(queries))
        # Out just now: a "why did it rise today?" keeps only a page from
        # since the move began (`for_the_day`).
        now = datetime.now(UTC)
        return [chat_web.Result("Why SHOP rose", "https://news.example/shop", "beat",
                                published=now.date().isoformat(),
                                at=now.isoformat())]

    from stocks.chat import toolbox

    spec = toolbox.TOOLS["get_quotes"][0]
    monkeypatch.setitem(toolbox.TOOLS, "get_quotes",
                        (spec, lambda args, ctx: "SHOP 120.5 USD +4.1%"))
    monkeypatch.setattr(chat_web, "available", lambda: True)
    monkeypatch.setattr(chat_web, "collect", collect)
    monkeypatch.setattr(chat_web, "plan", lambda *a, **k: pytest.fail("planner ran"))
    return seen


def test_a_lookup_that_skipped_the_web_still_searches(
    client, account, signed_in, served, monkeypatch
):
    seen = _searched(monkeypatch)
    served(_Researcher())
    stream = events(signed_in.post(
        "/v1/chat/runs", json=run("¿por qué ha subido Shopify hoy?")).text)
    assert seen and "Shopify" in seen[0][0]
    steps = [e["stepName"] for e in stream if e["type"] == "STEP_STARTED"]
    assert "searching" in steps
    assert finished(stream)["result"]["sources"][0]["url"] == "https://news.example/shop"


def test_small_talk_is_still_not_searched(
    client, account, signed_in, served, monkeypatch
):
    seen = _searched(monkeypatch)
    served(_Researcher())
    signed_in.post("/v1/chat/runs", json=run("gracias"))
    assert seen == []


def test_the_search_plan_skips_a_key_refused_minutes_ago(
    client, account, signed_in, monkeypatch
):
    bad, good = FakeProvider(pid="bad"), FakeProvider(pid="good")
    patch_engine(monkeypatch, "attempts",
                        lambda prefs: [(bad, "k-bad", "fake-1"), (good, "k", "fake-1")])
    monkeypatch.setattr(engine.market, "lookup_for", lambda *a, **k: [])
    monkeypatch.setattr(chat_web, "available", lambda: True)
    llm._rejected[llm._fingerprint("bad", "k-bad")] = llm.time.monotonic()
    planned: list[str] = []
    monkeypatch.setattr(chat_web, "plan",
                        lambda provider, *a, **k: planned.append(provider.id) or [])
    signed_in.post("/v1/chat/runs", json=run("¿qué tal SHOP?"))
    assert planned == ["good"]


# ------------------------------------------------------------ report offer


def _confused(signed_in, said: str = "no entiendo") -> tuple[str, str, dict]:
    """(thread, id of the answer meant, the result of the answer after `said`)."""
    thread, first = _answered(signed_in)
    stream = events(signed_in.post("/v1/chat/runs",
                                   json=run(said, thread=thread)).text)
    return thread, first, finished(stream)["result"]


def test_saying_it_was_not_understood_offers_to_report_the_answer(
    client, account, signed_in, served, sink
):
    served()
    thread, first, result = _confused(signed_in)
    assert result["report"] == {"kind": "confusion", "answer": first}
    turns = signed_in.get(f"/v1/chat/conversations/{thread}").json()["messages"]
    assert turns[3]["report"] == {"kind": "confusion", "answer": first, "done": False}
    # An ordinary follow-up carries no offer.
    other = events(signed_in.post("/v1/chat/runs",
                                  json=run("¿y AMD?", thread=thread)).text)
    assert "report" not in finished(other)["result"]
    # Nothing is filed until the reader says yes.
    assert list(sink.glob("*.json")) == []


def test_taking_the_offer_files_the_answer_with_the_readers_words(
    client, account, signed_in, served, sink
):
    served()
    thread, first, _result = _confused(signed_in, "Eso está mal")
    response = signed_in.post(f"/v1/chat/turns/{first}/report",
                              json={"send": True, "signal": "complaint"})
    assert response.status_code == 200 and response.json() == {"sent": True}
    (copy,) = sink.glob("*.json")
    data = json.loads(copy.read_text())
    assert data["kind"] == feedback.CHAT_REPORT and data["signal"] == "complaint"
    assert data["text"] == "Eso está mal" and data["question"] == "hola"
    assert data["answer"] == "Hola mundo" and data["turn"] == first
    assert data["thread"] == thread
    turns = signed_in.get(f"/v1/chat/conversations/{thread}").json()["messages"]
    assert turns[3]["report"]["done"] is True


def test_declining_the_offer_closes_it_and_files_nothing(
    client, account, signed_in, served, sink
):
    served()
    thread, first, _result = _confused(signed_in)
    response = signed_in.post(f"/v1/chat/turns/{first}/report",
                              json={"send": False, "signal": "confusion"})
    assert response.json() == {"sent": False}
    assert list(sink.glob("*.json")) == []
    turns = signed_in.get(f"/v1/chat/conversations/{thread}").json()["messages"]
    assert turns[3]["report"]["done"] is True


def test_reporting_an_unknown_answer_is_a_404(client, account, signed_in, sink):
    response = signed_in.post("/v1/chat/turns/abc123/report",
                              json={"send": True, "signal": "complaint"})
    assert response.status_code == 404


def test_a_report_expires_with_the_ratings():
    assert feedback.CHAT_REPORT in feedback._CONVERSATION_KINDS
