"""What the chat could not answer because the app lacks it (chat/gaps.py)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from stocks.chat import conversations, engine, gaps, guard, review, toolbox
from stocks.chat.engine.instructions import RULES


@pytest.fixture
def seen(monkeypatch):
    out: list[tuple[str, dict]] = []
    monkeypatch.setattr(gaps.obs, "event", lambda name, **f: out.append((name, f)))
    monkeypatch.setattr(gaps.obs, "warn", lambda name, **f: out.append((name, f)))
    return out


def _gaps(seen):
    return [f for name, f in seen if name == "chat.gap"]


@pytest.mark.parametrize(("raw", "parsed"), [
    ("capability:custody fees per broker", ("capability", "custody fees per broker")),
    (" Knowledge : how dividends are taxed in Italy. ",
     ("knowledge", "how dividends are taxed in Italy")),
    ("capability:" + "x" * 200, ("capability", "x" * gaps.NEED_CHARS)),
    ("capability:read <b>pages</b>", ("capability", "read pages")),
    ("capability:Form 720 for 2025", ("capability", "Form for")),
    ("capability:An options chain.", None),  # the prompt's example, copied
    ("tool:custody fees", None),
    ("capability:", None),
    ("custody fees", None),
])
def test_only_a_known_reason_with_a_need_is_a_gap(raw, parsed):
    assert gaps.parse(raw) == parsed


def test_the_marker_leaves_the_answer_and_the_first_is_kept():
    text = ("I can't read custody fees.\n\n[[gap:capability:custody fees per broker]]"
            "[[gap:knowledge:fees help]]")
    assert gaps.take(text) == ("I can't read custody fees.",
                               ("capability", "custody fees per broker"))


def test_a_marker_the_model_got_wrong_is_hidden_and_not_reported():
    assert gaps.take("Done. [[gap:missing thing]]") == ("Done.", None)


def test_a_marker_the_answer_was_cut_in_is_hidden():
    assert gaps.take("Done.\n[[gap:capabil") == ("Done.", None)
    assert gaps.take("Done. [[gap:capability:x] trailing") == ("Done.", None)


def test_a_long_or_wrapped_need_is_still_hidden_and_cut_to_size():
    need = "read " * 40  # 200 characters
    text, gap = gaps.take(f"Done.\n[[gap:capability:{need}]]")
    assert text == "Done." and gap is not None and len(gap[1]) <= gaps.NEED_CHARS
    assert gaps.take("Done.\n[[gap:knowledge:how the\napp books fees]]") == (
        "Done.", ("knowledge", "how the app books fees"))
    gate = gaps.gate()
    painted = "".join(gate.feed(c) for c in f"Done. [[gap:capability:{need}]]")
    assert painted + gate.close() == "Done. "


def test_a_stream_cut_inside_the_marker_paints_none_of_it():
    gate = gaps.gate()
    assert gate.feed("Done. [[gap:capability:half a ne") == "Done. "
    assert gate.close() == ""


def test_an_answer_without_one_is_left_alone():
    text = "See [1] and [[open:portfolio]].\n"
    assert gaps.take(text) == (text, None)


def test_the_stream_never_paints_the_marker_even_one_letter_at_a_time():
    marker = "[[gap:capability:" + "a" * gaps.NEED_CHARS + "]]"
    gate = gaps.gate()
    painted = "".join(gate.feed(c) for c in "Answer. " + marker) + gate.close()
    assert painted == "Answer. "


def test_prose_with_brackets_is_not_held_back():
    gate = gaps.gate()
    assert gate.feed("See [1] and [the filing") == "See [1] and [the filing"
    assert gate.feed(" here. [[g") == " here. "
    assert gate.feed("ap:knowledge:x]] done") == " done"


def test_the_rule_is_in_the_prompt_every_answer_gets():
    assert "[[gap:capability:<need>]]" in RULES
    assert "not proof it does not exist" in RULES


@dataclass
class _Writes:
    reply: str
    id: str = "free"
    classifier_model: str = "cheap"
    default_model: str = "default-model"

    def available(self) -> bool:
        return True

    def complete(self, api_key, model, system, messages) -> str:
        return self.reply


def _ask(monkeypatch, tmp_path, prefs):
    from stocks import llm

    monkeypatch.setattr(guard, "mode", lambda: "off")
    monkeypatch.setattr(llm, "PROVIDERS", {"free": _Writes(
        "No veo las comisiones de custodia de tu bróker en la app.\n"
        "[[gap:capability:custody fees per broker]]")})
    monkeypatch.setattr(engine.market, "lookup_for", lambda *a, **k: [])
    (tmp_path / "watchlist.yaml").write_text("watchlist: []\n")
    chat = tmp_path / "chat.json"
    engine.answer(prefs=prefs, message="¿Cuánto me cobra DEGIRO de custodia?",
                  lang="es", prefs_path=tmp_path / "prefs.json", chat_path=chat,
                  watchlist=tmp_path / "watchlist.yaml", db=tmp_path / "portfolio.db")
    return conversations.load_chat(chat)[-1]


def test_the_engine_stores_the_answer_clean_and_logs_the_gap(
        seen, monkeypatch, tmp_path):
    stored = _ask(monkeypatch, tmp_path, {"chat_skills_mode": "off"})
    assert "[[" not in stored["content"]
    assert stored["content"].endswith("en la app.")
    [gap] = _gaps(seen)
    assert gap["reason"] == "capability" and gap["need"] == "custody fees per broker"
    assert gap["answer"] == stored["id"]
    assert isinstance(gap["tools"], list)
    # Never the reader's words, never the answer's.
    assert not any("DEGIRO" in str(v) or "custodia" in str(v) for v in gap.values())


def test_an_account_that_said_no_logs_no_gap(seen, monkeypatch, tmp_path):
    stored = _ask(monkeypatch, tmp_path, {"chat_skills_mode": "off", review.PREF: False})
    assert "[[" not in stored["content"]
    assert _gaps(seen) == []


# ------------------------------------------------------------- tool result cap


def test_a_short_result_is_untouched():
    assert toolbox._cap("  - AAPL: 3 sh  ") == "- AAPL: 3 sh"


def test_a_listing_loses_whole_lines_and_names_the_rows_it_left():
    rows = [f"- T{n:03d}: {n} sh | value 1,000.00 EUR | weight 1%" for n in range(150)]
    text = ("Holdings (live market data, EUR):\n" + "\n".join(rows)
            + "\n\nAlso on the watchlist: X")
    out = toolbox._cap(text)
    assert len(out) <= toolbox.MAX_RESULT_CHARS
    body, note = out.rsplit("\n", 1)
    assert body.splitlines()[-1] in rows  # the last row shown is whole
    shown = sum(1 for line in body.splitlines() if line.startswith("- T"))
    left = text.count("\n") + 1 - len(body.splitlines())
    assert note.startswith(f"[{left} more lines not shown, among them the rows for "
                           f"T{shown:03d}, T{shown + 1:03d}")
    assert note.endswith(" more]")


def test_prose_with_no_line_to_cut_at_ends_at_a_word():
    out = toolbox._cap("word " * 2000)
    assert out.endswith("word […]") and len(out) <= toolbox.MAX_RESULT_CHARS + 4
