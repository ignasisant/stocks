"""Customer support in the chat (`chat/support.py`): recognising a problem with
the app, answering it from the guide and the account's own state, and getting a
report to the team only once the reader has approved it."""

import json
import re
from datetime import date

import pytest

from stocks import ratelimit
from stocks.chat import (
    conversations,
    engine,
    hybrid,
    knowledge,
    support,
    toolbox,
    tools,
)
from stocks.i18n import translate
from stocks.portfolio.ledger import Transaction, add
from stocks.web import feedback
from tests.patching import patch_engine

GUIDE = knowledge.DOCS_DIR / "support.md"

# Told as readers tell it, and the section of the guide that answers it.
QUESTIONS = [
    ("No me llegan las notificaciones al móvil", "Notifications do not arrive"),
    ("llevo dos días sin recibir alertas", "Notifications do not arrive"),
    ("why am I not getting alerts on my phone", "Notifications do not arrive"),
    ("quiero borrar mi cuenta y todos mis datos", "Delete my account"),
    ("how do I delete my account", "Delete my account"),
    ("¿cómo descargo mis datos?", "Delete my account"),
    ("el precio de una acción está mal", "A price is wrong"),
    ("la cotización de Iberdrola lleva horas parada", "A price is wrong"),
    ("mi cartera no cuadra con la de mi bróker", "My portfolio does not match"),
    ("la rentabilidad no me coincide con Revolut", "My portfolio does not match"),
    ("falta un dividendo que cobré", "A transaction is wrong"),
    ("me sale una posición que ya vendí", "A transaction is wrong"),
    ("a stock I sold still shows up", "A transaction is wrong"),
    ("la app no carga, se queda en blanco", "The app is slow"),
    ("the app keeps loading forever", "The app is slow"),
    ("no me lee el fichero del bróker", "A file will not import"),
    ("¿mi bróker es compatible? uso MyInvestor", "A file will not import"),
    ("my import failed", "A file will not import"),
    ("¿por qué mi cartera está vacía?", "My portfolio is empty"),
    ("my portfolio disappeared", "My portfolio is empty"),
    ("no consigo entrar en mi cuenta", "Signing in"),
    ("tengo dos cuentas, ¿puedo unirlas?", "Signing in"),
    ("no recibo el email de los viernes", "Emails"),
    ("¿cómo dejo de recibir correos?", "Emails"),
    ("¿cuánto cuesta la app?", "What it costs"),
    ("he llegado al límite de mensajes del asistente", "What it costs"),
    ("¿es seguro? ¿quién ve mis datos?", "Is it safe"),
    ("¿cómo instalo la app en el iPhone?", "Use it on a phone"),
    ("¿puedo tener dos carteras separadas?", "Several portfolios"),
    ("quiero hablar con una persona", "Talk to a person"),
]

NOT_SUPPORT = [
    "¿Qué opinas de Nvidia?",
    "¿Cuál es el PER de Apple?",
    "¿A cuánto está Iberdrola?",
    "¿Cuántos dividendos he cobrado?",
    "¿Está muy concentrada mi cartera?",
    "why did the market drop today",
    "NVDA has strong support near 150, is it a buy?",
    "compara Apple y Microsoft",
    "no, eso está mal",
    "that's wrong",
    "¿Cuánto tengo que pagar a Hacienda por mis ventas de este año?",
]


@pytest.fixture(autouse=True)
def _apart(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", tmp_path / "feedback")
    monkeypatch.setattr(ratelimit, "_events", {})


@pytest.fixture
def account(tmp_path):
    root = tmp_path / "ana_1234"
    root.mkdir()
    (root / "watchlist.yaml").write_text("tickers: {}\n")
    return root


def _ask(account, message, **more):
    return engine.prepare(
        prefs={}, prefs_path=account / "prefs.json", chat_path=account / "chat.json",
        watchlist=account / "watchlist.yaml", db=account / "portfolio.db",
        message=message, lang="es", confirm_actions=True, **more)


def _settle(account, offer, approve=True, **more):
    return engine.settle_proposal(
        chat_path=account / "chat.json", watchlist=account / "watchlist.yaml",
        proposal_id=offer["id"], approve=approve, lang="es", **more)


def _filed():
    return [json.loads(p.read_text()) for p in feedback.FEEDBACK_DIR.glob("*.json")]


TO_THE_TEAM = [
    "quiero hablar con una persona",
    "quiero hablar con una persona real, no con un bot",
    "necesito hablar con alguien del equipo",
    "¿cómo contacto con soporte?",
    "quiero poner una queja",
    "he encontrado un bug, ¿a quién se lo digo?",
    "I want to talk to a human",
    "how do I contact customer support",
    "vorrei parlare con una persona",
]

NOT_TO_THE_TEAM = [
    "háblame del equipo directivo de Inditex",
    "habla de la persona que dirige Tesla",
    "¿puedes hablar con alguien de Apple?",
    "avísame si alguien compra Tesla",
    "tell me about their support for the stock",
    "NVDA has strong support near 150, tell me more",
    "report on Tesla earnings",
    "dimmi del team di gestione",
]


# ------------------------------------------------------------------ the guide


@pytest.mark.skipif(not hybrid.available(), reason="measures the full ranking")
@pytest.mark.parametrize(("question", "section"), QUESTIONS)
def test_a_problem_finds_its_section(question, section):
    assert support.wants(question)
    got = [p.section for p in support.docs(question) if p.doc == support.GUIDE]
    assert any(s.startswith(section) for s in got), got


@pytest.mark.parametrize("question", NOT_SUPPORT)
def test_an_investing_question_is_not_support(question):
    assert not support.wants(question)
    assert not support.wants_team(question)


def test_every_button_the_guide_names_is_in_the_app():
    named = {n for bold in re.findall(r"\*\*(.+?)\*\*", GUIDE.read_text())
             for n in bold.split(" → ")}
    assert named <= support.LABELS.keys(), named - support.LABELS.keys()
    for name in support.LABELS:
        assert support.label(name, "en") == name


def test_search_words_never_reach_the_reader():
    for p in knowledge.passages():
        assert "<!--" not in p.text and "find:" not in p.text


# --------------------------------------------------------------- the diagnosis


def _buy(day, note="revolut"):
    return Transaction(date=day, ticker="NVDA", action="buy", quantity=3,
                       price=1234.5, currency="USD", note=note)


def test_the_answer_gets_the_accounts_own_state(account):
    add(_buy("2026-03-02"), account / "portfolio.db")
    case = support.build("mi cartera no cuadra con mi bróker",
                         db=account / "portfolio.db", prefs={})
    assert any("newest on 2026-03-02" in f for f in case.facts)
    # Counts and dates, never what it cost.
    assert "1234" not in case.line("es")


def test_an_empty_account_is_said_to_be_one(account):
    got = support.facts("¿por qué está vacía?", db=account / "portfolio.db", prefs={},
                        today=date(2026, 12, 24))
    assert "nothing has been imported" in got[0]


def test_no_device_explains_notifications_that_never_come(account):
    got = "\n".join(support.facts("no me llegan las notificaciones",
                                  db=account / "portfolio.db", prefs={}))
    assert "switched on: 0" in got


def test_buttons_are_named_as_the_reader_sees_them(account):
    line = support.build("no me llegan las notificaciones",
                         db=account / "portfolio.db", prefs={}).line("es")
    assert translate("profile.push_test", "es") in line


def test_the_router_can_call_it_support_and_a_short_follow_up_keeps_its_topic(account):
    earlier = [{"role": "user", "content": "no me llegan las notificaciones"},
               {"role": "assistant", "content": "Activa este dispositivo."}]
    case = support.build("ya está hecho", db=account / "portfolio.db", prefs={},
                         earlier=earlier, routed=True)
    assert case.docs[0].section == "Notifications do not arrive"
    assert support.build("¿Qué opinas de Nvidia?", db=account / "portfolio.db",
                         prefs={}) is None


def test_a_failed_import_is_not_told_to_attach_the_file():
    assert not tools.wants_import("no puedo importar mi extracto, me da error")
    assert not tools.wants_import("my CSV import failed")
    assert tools.wants_import("importa las compras de este pdf")


# -------------------------------------------------------------------- the team


def test_a_report_is_shown_before_it_is_sent(account):
    # No provider is set up: the way to the team cannot depend on one.
    turn, reply = _ask(account, "avisa al equipo de que la pestaña de impuestos no carga")
    assert turn is None and not reply.error
    assert reply.proposal["kind"] == support.KIND
    assert "> La pestaña de impuestos no carga" in reply.text
    assert _filed() == []

    done = _settle(account, reply.proposal)
    [sent] = _filed()
    assert sent["text"] == "La pestaña de impuestos no carga"
    assert (sent["kind"], sent["user"], sent["page"]) == ("bug", "ana_1234", "chat")
    assert done.proposal["state"] == "done"
    with pytest.raises(engine.ProposalError):
        _settle(account, reply.proposal)
    assert len(_filed()) == 1


def test_cancel_sends_nothing(account):
    _, reply = _ask(account, "avisa al equipo de que la web no carga")
    _settle(account, reply.proposal, approve=False)
    assert _filed() == []


def test_the_edited_words_are_the_ones_sent(account):
    _, reply = _ask(account, "avisa al equipo de que la web no carga")
    _settle(account, reply.proposal, form={"report": "No carga Hoy en Safari"})
    assert _filed()[0]["text"] == "No carga Hoy en Safari"


def test_an_emptied_report_is_refused_and_stays_open(account):
    _, reply = _ask(account, "avisa al equipo de que la web no carga")
    with pytest.raises(engine.ProposalError) as refused:
        _settle(account, reply.proposal, form={"report": "  "})
    assert refused.value.code == "feedback.empty"
    assert _settle(account, reply.proposal).proposal["state"] == "done"


def test_a_typed_yes_sends_it(account):
    _ask(account, "avisa al equipo de que la web no carga")
    _, reply = _ask(account, "sí")
    assert reply.proposal["state"] == "done" and len(_filed()) == 1


def test_asked_for_a_person_with_nothing_said_it_asks_what_happened(account):
    _, reply = _ask(account, "quiero hablar con una persona")
    assert reply.proposal is None and support.EMAIL in reply.text
    _, reply = _ask(account, "el gráfico de la cartera se corta en el móvil")
    assert "> el gráfico de la cartera se corta" in reply.text


def test_a_question_after_that_is_a_question():
    before = [{"role": "assistant", "content": "…", "action": support.ASKED}]
    assert support.asked("¿cuánto vale mi cartera ahora?", before) == (False, "")


def test_the_problem_already_told_is_the_report():
    before = [{"role": "user", "content": "no me llegan las notificaciones"},
              {"role": "assistant", "content": "Prueba esto."}]
    assert support.asked("quiero hablar con una persona", before) == (
        True, "no me llegan las notificaciones")


def test_reports_are_rate_limited(account):
    args = support.draft("la web no carga")
    for _ in range(support.REPORT_MAX):
        support.send(args, account=account, lang="es")
    with pytest.raises(support.Unsent) as refused:
        support.send(args, account=account, lang="es")
    assert refused.value.code == "feedback.rate_limited"
    assert len(_filed()) == support.REPORT_MAX


def test_the_card_carries_a_form_with_the_words(account):
    from stocks.api.routes.chat import messages

    _ask(account, "avisa al equipo de que la web no carga")
    turn = conversations.load_chat(account / "chat.json")[-1]
    [activity] = messages._activities(turn, "es")
    assert "La web no carga" in json.dumps(activity, ensure_ascii=False)
    assert messages._calls(turn)[0].args["kind"] == support.KIND


@pytest.mark.parametrize("message", TO_THE_TEAM)
def test_asking_for_a_person_is_read(message):
    assert support.asked(message, [])[0]


@pytest.mark.parametrize("message", NOT_TO_THE_TEAM)
def test_talk_of_a_companys_people_or_a_price_level_is_not(message):
    assert support.asked(message, []) == (False, "")


@pytest.mark.parametrize("lang", ["en", "es", "it"])
def test_the_words_the_answer_offers_are_words_the_chat_reads(lang):
    said = support._ASK_FOR[lang] + " the tax tab does not load"
    assert support.asked(said, []) == (True, "The tax tab does not load")


# ------------------------------------------------------------- both chat paths


class _Provider:
    """Answers nothing by itself: what is read is the prompt it is given."""

    id, classifier_model, default_model = "openai", "cheap", "m"

    def available(self):
        return True

    def complete(self, *_a, **_k):
        return "ok"


@pytest.fixture
def asked_model(account, monkeypatch):
    """The turn a message prepares, with the router and the tools stubbed."""
    def ask(message, *, tools_ran, skills=()):
        patch_engine(monkeypatch, "chain", lambda *a, **k: [(_Provider(), "k", "m")])
        patch_engine(monkeypatch, "resolve_skills", lambda *a, **k: list(skills))
        patch_engine(monkeypatch, "gather_evidence",
                     lambda *a, **k: engine.agent.Evidence(ok=tools_ran))
        turn, reply = _ask(account, message)
        assert reply is None, reply
        return turn
    return ask


@pytest.mark.parametrize("tools_ran", [True, False])
def test_the_diagnosis_reaches_the_model_with_and_without_tools(asked_model, tools_ran):
    turn = asked_model("no me llegan las notificaciones", tools_ran=tools_ran)
    prompt = turn.messages[-1]["content"]
    assert "Devices with notifications switched on: 0" in prompt
    assert "Send test notification" in prompt  # the guide's section
    assert translate("profile.push_test", "es") in prompt


@pytest.mark.parametrize("tools_ran", [True, False])
def test_the_router_alone_brings_the_same(asked_model, tools_ran):
    turn = asked_model("la cruz de arriba no responde al dedo", tools_ran=tools_ran,
                       skills=["support"])
    assert "The account, read just now" in turn.messages[-1]["content"]


@pytest.mark.parametrize("question", [
    "¿Cómo importo mis acciones de Revolut?",
    "tengo las acciones en DEGIRO, ¿qué fichero subo?",
    "¿Qué puedes hacer?",
])
def test_a_how_to_the_router_calls_support_keeps_its_own_answer(account, question):
    # The guide has two lines on each; their own document has the steps.
    assert support.build(question, db=account / "portfolio.db", prefs={},
                         routed=True) is None


def test_a_plain_search_names_buttons_as_the_reader_sees_them_too(account):
    # Prod eval 2026-12-28: the router calls this support, the importing
    # document answers it, so there is no Case to carry the names — and the
    # Spanish answer told the reader to press "Clear last import".
    message = "me he equivocado de fichero al importar, ¿cómo lo deshago?"
    assert support.build(message, db=account / "portfolio.db", prefs={},
                         routed=True) is None
    guide = knowledge.section(support.GUIDE, "My portfolio is empty")
    assert "**Clear last import**" in guide.text
    result = knowledge.block([guide])
    for lang in ("es", "it"):
        assert support.label("Clear last import", lang) in result
    assert support.label("Send test notification", "es") not in result
    # Ahead of the passages: the cap cuts a long result from its end.
    assert result.index(support.label("Clear last import", "es")) < result.index(
        guide.text)
    long = toolbox._cap(knowledge.block([guide] * 12))
    assert len(long) <= toolbox.MAX_RESULT_CHARS
    assert support.label("Clear last import", "es") in long


def test_a_search_that_names_no_button_carries_no_names():
    quiet = next(p for p in knowledge.passages() if not support.named([p]))
    assert knowledge.block([quiet]) == knowledge.HEADER + quiet.line()
