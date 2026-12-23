"""Does every figure of an answer come from somewhere (chat/figure_check.py)."""

from __future__ import annotations

import pytest

from stocks.chat import figure_check, review


def loose(answer: str, *shown: str) -> list[str]:
    return [f.raw for f in figure_check.check(answer, shown).loose]


def test_a_figure_nobody_showed_the_model_is_loose():
    assert loose("RSI 71,2, MA50 en 168,90 y soporte en 155.",
                 "NVDA 182.40") == ["71,2", "168,90", "155"]


def test_a_small_ratio_is_checked_and_a_count_is_not():
    # The exam's checker skips everything under ten: an invented EPS passed.
    assert loose("BPA de 2,68 en 3 trimestres.", "eps 2.48") == ["2,68"]
    assert loose("BPA de 2,48 en 3 trimestres.", "eps 2.48") == []


@pytest.mark.parametrize("written", ["19 %", "20 %", "19,5 %", "19,48 %"])
def test_a_rounded_or_shortened_figure_is_the_same_one(written):
    assert loose(f"NVDA pesa un {written}.", "NVDA weight 19.48") == []


def test_one_digit_off_is_another_figure():
    assert loose("Cotiza a 187,40 €.", "NVDA 182.40") == ["187,40"]
    assert loose("Pesa un 28 %.", "weight 29%") == ["28"]


@pytest.mark.parametrize(("said", "shown"), [
    # The biggest position of a real exam: 30 + 19 + 16.
    ("AAPL 30 %, NVDA 19 % y MSFT 16 %: un 65 % en tres.", "29.6 19.5 15.9"),
    # The tax on a gain, written with plain spaces for the thousands.
    ("Plusvalía de 1 447,56 € al 19 %: 275,04 €.", "gain 1447.56 rate 19"),
    ("Tus 10 acciones a 182,40 € valen 1.824 €.", "182.40, 10 shares"),
    ("Vale 33.266 €, con 8.682 € de ganancia (+35,3 %).", "33,266 and 8,682"),
    ("Pasó de 120,00 € a 150,00 €, un 25 % más.", "120 then 150"),
])
def test_arithmetic_on_the_answers_own_figures_is_not_made_up(said, shown):
    got = figure_check.check(said, [shown])
    assert (got.derived, got.loose) == (1, [])


def test_arithmetic_on_an_invented_figure_is_still_made_up():
    assert loose("Pasó de 121,00 € a 150,00 €, un 24 % más.", "150") == [
        "121,00", "24"]


def test_a_pair_of_shown_numbers_the_answer_never_states_explains_nothing():
    assert loose("Un 25 % más.", "120 then 150") == ["25"]


@pytest.mark.parametrize(("said", "shown"), [
    ("Ingresos de 115,84 B$, +103,2 %.", "revenue 115840000000 yoy 1.032"),
    ("Ingresos de 115.840 millones.", "revenue 115.84B"),
    ("EPS: $0.62.", "or 62 cents per share, quarter ended October 31. Net"),
    ("Capitaliza 4,42 billones.", "cap 4420000000000"),
])
def test_scales_and_ratios_read_as_what_they_mean(said, shown):
    assert loose(said, shown) == []


def test_a_number_vouches_only_for_its_own_unit():
    assert loose("Pesa un 28 %.", "AAPL P/L €28, weight 12%") == ["28"]
    assert loose("Vale 12 €.", "AAPL P/L €28, weight 12%") == ["12"]
    assert loose("Pesa un 28 %.", '{"weight": 28}') == []


def test_an_analysis_written_from_memory_is_seen():
    # Prod 2026-12-22, shortened: three companies nobody had looked up. The
    # book's own small numbers and chance sums used to account for all of it.
    said = ("**Sea Ltd (SE)**\n- EV/EBITDA ~14× vs 18× histórico; P/FCF ~22×.\n\n"
            "**BYD**\n- margen bruto ~22 %, ROE ~25 %.\n- P/E ~18×, P/FCF ~14×.")
    book = ("AAPL: 30 sh | weight 29%, NVDA: 50 sh | weight 19%, MSFT: 12 sh | "
            "weight 15%, 14 sh, 18 sh, P/L €22 | tax 19% up to 6,000; 21%; 23%")
    assert len(loose(said, book)) == 7


def test_the_days_of_a_date_vouch_for_nothing_but_a_run_of_ratios_does():
    assert loose("Pesa un 22 %.", "session 2026-12-22, 22/12/2026") == ["22"]
    assert loose("La mediana es 22,6x.", "peers 16.6/22.6/26.6") == []


def test_a_word_that_starts_like_a_month_is_no_date():
    read = figure_check.read("Margen 22,5 % y PER 25 mayor que el sector")
    assert [f.raw for f in read] == ["22,5", "25"]
    assert loose("Margen del 15 %.", "margin 15, up from 12") == []


@pytest.mark.parametrize("date", [
    "14 de mayo", "3 ene", "30 sept", "31 de diciembre", "18 settembre",
    "May 14, 2026", "Oct. 31.", "19 November 2026"])
def test_a_date_in_any_of_the_three_languages_is_no_figure(date):
    assert [f.raw for f in figure_check.read(f"Presentó el {date}")
            if f.bare < 32] == []


def test_names_dates_and_links_are_no_figures():
    assert figure_check.check(
        "El 14 de mayo de 2026 (2026-05-14) el S&P 500 y el 1810.HK; ISIN "
        "IE00B42W4L06, media de 200 días, https://x.com/12345", []).stated == 0


def test_an_assumption_said_as_one_is_told_apart():
    got = figure_check.check("Por ejemplo, con 5.000 € ganarías 350 €.", [""])
    assert (got.supposed, got.loose) == (2, [])


# ------------------------------------------------------------------- shadow


@pytest.fixture
def lines(monkeypatch):
    out: list[tuple[str, dict]] = []
    monkeypatch.setattr(review.obs, "event", lambda name, **f: out.append((name, f)))
    monkeypatch.setattr(review.obs, "warn", lambda name, **f: out.append((name, f)))
    return out


def shadow(answer: str) -> None:
    review.shadow_check(answer, system="NVDA 182.40", messages=[], provider="free",
                        model="m", skills=["ticker"], answer_id="a1")


def test_the_shadow_logs_counts_and_never_a_figure(lines):
    shadow("NVDA a 182,40, RSI 71,2.")
    [(name, said)] = lines
    assert name == review.FIGURES_EVENT
    assert (said["answer"], said["figures"], said["loose"]) == ("a1", 2, 1)
    assert not any(isinstance(v, float) for v in said.values())


def test_the_shadow_can_be_switched_off(lines, monkeypatch):
    monkeypatch.setenv("CHAT_REVIEW_FIGURES", "off")
    shadow("RSI 71,2.")
    assert lines == []


def test_a_failing_shadow_costs_a_count_never_the_answer(lines, monkeypatch):
    monkeypatch.setattr(figure_check, "check", lambda *a: 1 / 0)
    shadow("RSI 71,2.")
    assert lines == [("chat.review_failed",
                      {"step": "shadow", "error_type": "ZeroDivisionError"})]


@pytest.mark.parametrize(("prefs", "logged"), [({}, 1), ({review.PREF: False}, 0)])
def test_the_engine_counts_the_answer_it_stores_and_changes_nothing(
        lines, monkeypatch, tmp_path, prefs, logged):
    from stocks import llm
    from stocks.chat import conversations, engine, guard

    said = "RSI 71,2 y soporte en 155,30."

    class Writes:
        id, default_model, classifier_model = "free", "m", "cheap"

        def available(self) -> bool:
            return True

        def complete(self, *a, **k):
            return said

    monkeypatch.setattr(guard, "mode", lambda: "off")
    monkeypatch.setattr(llm, "PROVIDERS", {"free": Writes()})
    monkeypatch.setattr(engine.market, "lookup_for", lambda *a, **k: [])
    (tmp_path / "watchlist.yaml").write_text("watchlist: []\n")
    reply = engine.answer(prefs={"chat_skills_mode": "off", **prefs},
                          message="¿Cómo ves el gráfico de Tesla?", lang="es",
                          prefs_path=tmp_path / "prefs.json",
                          chat_path=tmp_path / "chat.json",
                          watchlist=tmp_path / "watchlist.yaml",
                          db=tmp_path / "portfolio.db")
    counted = [f for name, f in lines if name == review.FIGURES_EVENT]
    assert [f["loose"] for f in counted] == [2] * logged
    assert reply.text == said
    stored = conversations.load_chat(tmp_path / "chat.json")[-1]
    assert stored["content"] == said
    if counted:
        assert counted[0]["answer"] == stored["id"]
