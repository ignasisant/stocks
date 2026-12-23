"""Home's daily card, filed in the chat as a conversation of its own.

It is one assistant: what the card told the reader on Home is something it
said, so the chat has to know it. What is tested here:

* each card day is one thread, titled with the day, that never becomes the
  active one by itself — the card is written in the background, and a reader
  mid-conversation must not find the next answer landing in it;
* the same card filed twice changes nothing; a card rewritten the same day
  replaces its turn until the reader answers it, and lands after their turns
  once they have;
* the cards nobody answered are capped apart, so a month of them cannot push
  the reader's conversations out of the book;
* the model gets the card in a card thread even though the thread opens with
  it (`engine.recent`), and the chat's prompt quotes the latest card wherever
  the question is asked (`engine.card_block`);
* the other surfaces do not read old card lines back as the user talking.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from stocks import accounts
from stocks.chat import conversations, daily, engine, memory

DAY = "2026-10-03"


@pytest.fixture
def chat(tmp_path) -> Path:
    return tmp_path / "chat.json"


def card(day: str = DAY, headline: str = "NVDA crossed your alert",
         lines=("NVDA closed above your 180 alert.", "Earnings for ASML in 2 days."),
         lang: str = "en") -> daily.DailyAction:
    return daily.DailyAction(
        day=day, headline=headline, bullets=list(lines), lang=lang,
        as_of="2026-10-02",
        items=[{"key": f"k{n}", "kind": "", "line": line, "tickers": []}
               for n, line in enumerate(lines)],
    )


def thread_of(chat: Path, cid: str) -> dict:
    book = conversations.load_book(chat)
    return next(c for c in book["conversations"] if c["id"] == cid)


# ------------------------------------------------------------------ filing


def test_a_card_is_filed_as_its_own_thread_titled_with_its_day(chat):
    conversations.save_chat([{"role": "user", "content": "hola"}], chat)
    active = conversations.active_conversation(chat)["id"]

    cid = daily.record(chat, card())

    assert cid and cid != active
    assert conversations.active_conversation(chat)["id"] == active, (
        "never takes the active slot"
    )
    meta = next(c for c in conversations.list_conversations(chat) if c["id"] == cid)
    assert meta["title"] == "Daily summary · Oct 3"
    assert meta["daily"] == DAY and not meta["title_auto"]
    (turn,) = thread_of(chat, cid)["messages"]
    assert turn["role"] == "assistant" and turn["daily"] == DAY
    assert turn["content"] == (
        "**NVDA crossed your alert**\n\n"
        "- NVDA closed above your 180 alert.\n- Earnings for ASML in 2 days."
    )


def test_the_title_is_in_the_cards_language(chat):
    assert daily.thread_title(DAY, "es") == "Resumen diario · 3 oct"
    assert daily.thread_title(DAY, "en") == "Daily summary · Oct 3"


def test_a_card_on_an_account_that_never_chatted_starts_the_book(chat):
    cid = daily.record(chat, card())
    convs = conversations.list_conversations(chat)
    assert any(c["id"] == cid for c in convs)
    assert conversations.active_conversation(chat)["id"] != cid
    assert conversations.load_chat(chat) == [], "the reader's next message goes elsewhere"


def test_the_same_card_twice_changes_nothing(chat):
    cid = daily.record(chat, card())
    before = chat.read_text()
    assert daily.record(chat, card()) == cid
    assert chat.read_text() == before


def test_a_rewritten_card_replaces_its_turn_until_somebody_answers(chat):
    cid = daily.record(chat, card(headline="Stand-in"))
    assert daily.record(chat, card(headline="Written")) == cid
    (turn,) = thread_of(chat, cid)["messages"]
    assert turn["content"].startswith("**Written**")


def test_a_card_rewritten_after_the_reader_answered_lands_after_their_turns(chat):
    cid = daily.record(chat, card(headline="Stand-in"))
    conversations.set_active_conversation(cid, chat)
    asked = [*conversations.load_chat(chat),
             {"role": "user", "content": "¿por qué NVDA?"},
             {"role": "assistant", "content": "Porque cruzó tu alerta."}]
    conversations.save_chat(asked, chat)

    daily.record(chat, card(headline="Written"))

    turns = thread_of(chat, cid)["messages"]
    assert [t["role"] for t in turns] == ["assistant", "user", "assistant", "assistant"]
    assert turns[0]["content"].startswith("**Stand-in**"), "what they asked about stays"
    assert turns[-1]["content"].startswith("**Written**")


# ----------------------------------------------------------------- listing
#
# The panel's list (`list_conversations(cards=False)`) is the reader's own
# conversations. A card nobody wrote in is not one yet: it is there to be
# opened from Home, and listed once that happens.


def test_a_card_nobody_wrote_in_is_not_in_the_panels_list(chat):
    conversations.save_chat([{"role": "user", "content": "hola"}], chat)
    cid = daily.record(chat, card())

    listed = {c["id"] for c in conversations.list_conversations(chat, cards=False)}
    assert cid not in listed
    every = {c["id"] for c in conversations.list_conversations(chat)}
    assert cid in every, "by id it exists"


def test_the_card_thread_is_listed_while_it_is_the_open_one(chat):
    conversations.save_chat([{"role": "user", "content": "hola"}], chat)
    cid = daily.record(chat, card())
    conversations.set_active_conversation(cid, chat)

    listed = conversations.list_conversations(chat, cards=False)
    assert [c["id"] for c in listed if c["active"]] == [cid]


def test_a_card_thread_the_reader_wrote_in_stays_listed(chat):
    cid = daily.record(chat, card())
    conversations.set_active_conversation(cid, chat)
    conversations.save_chat([*conversations.load_chat(chat),
                    {"role": "user", "content": "¿por qué NVDA?"}], chat)
    conversations.new_conversation(chat, "")  # the reader moves on

    assert cid in {c["id"] for c in conversations.list_conversations(chat, cards=False)}


def test_each_day_is_its_own_thread(chat):
    first = daily.record(chat, card(day="2026-10-02"))
    second = daily.record(chat, card(day="2026-10-03"))
    assert first != second


def test_a_card_that_cannot_be_filed_keeps_the_days_thread(chat, monkeypatch):
    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(conversations, "save_card_thread", broken)
    assert daily.record(chat, card()) == ""
    earlier = daily.DailyAction.from_dict({**card().to_dict(), "thread": "c_keep"})
    assert daily.filed(earlier, card(), chat) == "c_keep"
    yesterday = daily.DailyAction.from_dict(
        {**card(day="2026-10-02").to_dict(), "thread": "c_old"})
    assert daily.filed(yesterday, card(), chat) == ""


def test_the_thread_survives_the_card_file(chat):
    stored = daily.DailyAction.from_dict({**card().to_dict(), "thread": "c_1"})
    assert stored.thread == "c_1"
    assert daily.DailyAction.from_dict(card().to_dict()).thread == ""


def test_the_card_file_sits_beside_the_chat_in_every_account(tmp_path):
    paths = accounts.paths_for("someone@example.com", None, users_dir=tmp_path)
    assert daily.card_path(paths.chat) == paths.action
    owner = accounts.paths_for("o@example.com", "o@example.com", users_dir=tmp_path)
    assert daily.card_path(owner.chat) == owner.action
    assert daily.card_path(accounts.guest_paths().chat) == accounts.guest_paths().action


# --------------------------------------------------------------------- cap


def _thread(i: int, *, daily_day: str = "", user: bool = True) -> dict:
    turns = []
    if daily_day:
        turns.append({"role": "assistant", "content": "card", "daily": daily_day})
    if user:
        turns.append({"role": "user", "content": str(i)})
    # Recent stamps: an idle thread is dropped on its own (`conversations.KEEP_DAYS`),
    # and this is the count cap under test.
    when = datetime.now(UTC) - timedelta(hours=1, seconds=-i)
    return {"id": f"c_{i:04d}", "title": str(i), "title_auto": True,
            "created": when.isoformat(timespec="seconds"),
            "updated": when.isoformat(timespec="seconds"),
            "messages": turns, **({"daily": daily_day} if daily_day else {})}


def test_unanswered_cards_are_capped_apart_from_conversations(chat):
    talk = [_thread(i) for i in range(conversations.MAX_CONVERSATIONS)]
    cards = [_thread(1000 + i, daily_day=f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}",
                     user=False)
             for i in range(conversations.MAX_CARD_THREADS + 10)]
    book = conversations.load_book(chat)
    book["conversations"] = talk + cards
    book["active"] = talk[0]["id"]
    conversations.save_book(book, chat)

    kept = {c["id"] for c in conversations.list_conversations(chat)}
    assert {c["id"] for c in talk} <= kept, "no conversation made room for a card"
    kept_cards = [c for c in cards if c["id"] in kept]
    assert len(kept_cards) == conversations.MAX_CARD_THREADS
    assert cards[-1]["id"] in kept and cards[0]["id"] not in kept  # newest kept


def test_a_card_the_reader_answered_is_kept_like_a_conversation(chat):
    answered = _thread(1, daily_day="2026-01-01", user=True)
    cards = [_thread(100 + i, daily_day=f"2026-02-{1 + i:02d}", user=False)
             for i in range(conversations.MAX_CARD_THREADS)]
    book = conversations.load_book(chat)
    book["conversations"] = [answered, *cards]
    book["active"] = cards[0]["id"]
    conversations.save_book(book, chat)
    assert answered["id"] in {c["id"] for c in conversations.list_conversations(chat)}


# ------------------------------------------------------------- the chat


def test_a_card_thread_reaches_the_model_with_the_card_in_it():
    history = [{"role": "assistant", "content": "**Card**\n\n- line", "daily": DAY},
               {"role": "user", "content": "¿por qué?"}]
    msgs = engine.recent(history)
    assert msgs[0] == {"role": "user",
                       "content": engine.CARD_OPENER.format(day=DAY)}
    assert msgs[1] == {"role": "assistant", "content": "**Card**\n\n- line"}
    assert msgs[-1]["content"] == "¿por qué?"


def test_any_other_leading_answer_is_still_trimmed():
    history = [{"role": "assistant", "content": "hello"},
               {"role": "user", "content": "hi"}]
    assert engine.recent(history) == [{"role": "user", "content": "hi"}]


def test_the_chat_prompt_quotes_the_latest_card(chat):
    daily.card_path(chat).write_text(json.dumps(card().to_dict()))
    block = engine.card_block(chat, today=date(2026, 10, 3))
    assert "**NVDA crossed your alert**" in block
    assert "- Earnings for ASML in 2 days." in block
    assert "2026-10-02" in block, "says which session its figures are from"


def test_an_old_or_missing_card_is_not_quoted(chat):
    assert engine.card_block(chat, today=date(2026, 10, 3)) == ""
    daily.card_path(chat).write_text(json.dumps(card(day="2026-09-20").to_dict()))
    assert engine.card_block(chat, today=date(2026, 10, 3)) == ""
    daily.card_path(chat).write_text("{broken")
    assert engine.card_block(chat, today=date(2026, 10, 3)) == ""


def test_the_other_surfaces_do_not_read_old_cards_back_as_the_user(chat, monkeypatch):
    cid = daily.record(chat, card())
    other = conversations.active_conversation(chat)["id"]
    conversations.save_chat([{"role": "user", "content": "x"}], chat)
    hits = [
        memory.Memory(thread=cid, role="assistant", when=DAY, text="NVDA card", rank=1),
        memory.Memory(thread=cid, role="user", when=DAY, text="NVDA me", rank=2),
        memory.Memory(thread=other, role="assistant", when=DAY, text="NVDA chat", rank=3),
    ]
    monkeypatch.setattr(memory, "about", lambda *a, **k: list(hits))

    assert [h.text for h in engine.talk_about({}, chat, ["NVDA"])] == [
        "NVDA card", "NVDA me", "NVDA chat"]
    assert [h.text for h in engine.talk_about({}, chat, ["NVDA"], cards=False)] == [
        "NVDA me", "NVDA chat"]
    assert [h.text for h in engine.user_memory({}, chat, ["NVDA"])[1]] == [
        "NVDA me", "NVDA chat"]


def test_a_pushed_summary_is_unread_until_opened_and_the_only_one(chat):
    first = daily.record(chat, card())
    conversations.mark_scheduled(first, "briefing", DAY, chat, "Daily summary · Oct 3")
    assert conversations.latest_unread(chat)["id"] == first
    second = conversations.save_card_thread(
        "2026-10-04", "Daily summary · Oct 4", "x", chat)
    conversations.mark_scheduled(second, "briefing", "2026-10-04", chat)
    unread = [c["id"] for c in conversations.list_conversations(chat) if c["unread"]]
    assert unread == [second]
    found = conversations.latest_unread(chat)
    assert found["summary"] and found["title"] == "Daily summary · Oct 4"

    conversations.set_active_conversation(second, chat)
    assert conversations.latest_unread(chat) is None


def test_an_answer_the_reader_was_told_about_waits_a_day(chat):
    from datetime import UTC, datetime, timedelta

    conversations.save_chat([{"role": "user", "content": "hola"}], chat)
    cid = conversations.active_conversation(chat)["id"]
    conversations.mark_unread(cid, chat)
    found = conversations.latest_unread(chat)
    assert found["id"] == cid and not found["summary"]
    later = datetime.now(UTC) + timedelta(hours=25)
    assert conversations.latest_unread(chat, later) is None
    conversations.mark_read(cid, chat)
    assert conversations.latest_unread(chat) is None


def test_a_thread_filed_under_the_old_name_reads_with_the_new_one(chat):
    cid = conversations.save_card_thread(DAY, "Acción diaria · 3 oct", "x", chat)
    meta = next(c for c in conversations.list_conversations(chat) if c["id"] == cid)
    assert meta["title"] == "Resumen diario · 3 oct"


def test_a_renamed_card_keeps_the_readers_name(chat):
    cid = daily.record(chat, card())
    conversations.rename_conversation(cid, "My Friday", chat)
    conversations.mark_scheduled(cid, "briefing", DAY, chat, "Daily summary · Oct 2")
    conversations.save_card_thread(DAY, "Resumen diario · 3 oct", "y", chat)
    meta = next(c for c in conversations.list_conversations(chat) if c["id"] == cid)
    assert meta["title"] == "My Friday"


def test_a_name_from_before_is_the_apps_only_if_it_reads_like_one(chat):
    """Threads filed before `named` was kept: ours follows, the reader's stays."""
    import json

    for title, after in (("Daily action · Oct 3", "Daily summary · Oct 2"),
                         ("My Friday", "My Friday")):
        chat.write_text(json.dumps({"version": 2, "active": None, "conversations": [
            {"id": "c_old", "title": title, "title_auto": False, "daily": DAY,
             "messages": [{"role": "assistant", "content": "x", "daily": DAY}]}]}))
        conversations.save_card_thread(DAY, "Daily summary · Oct 3", "y", chat)
        conversations.mark_scheduled("c_old", "briefing", DAY, chat,
                                     "Daily summary · Oct 2")
        (meta,) = conversations.list_conversations(chat)
        assert meta["title"] == after
