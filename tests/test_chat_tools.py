"""chat tools: gate, defensive parsing, detection plumbing, execution."""

import json
from pathlib import Path

import pytest
import yaml

from stocks.chat import tools
from stocks.chat.tools import Action, detect, execute, maybe_action, parse_action

# ------------------------------------------------------------------ gate


def test_gate_hits_action_vocabulary_en_and_es():
    assert maybe_action("put this in favourites")
    assert maybe_action("add NVDA to favorites")
    assert maybe_action("set alert price for this at 120 at 140")
    assert maybe_action("avísame si baja de 100")
    assert maybe_action("ponlo en el grupo tech")
    assert maybe_action("etiqueta AAPL como dividendos")
    assert maybe_action("tag it as tech")


def test_gate_hits_the_watchlist_and_position_vocabulary():
    assert maybe_action("add NVDA to my watchlist")
    assert maybe_action("añade Telefónica a la lista")
    assert maybe_action("quita AAPL del seguimiento")
    assert maybe_action("stop tracking MSFT, remove it")
    assert maybe_action("I hold 12 shares of NVDA")
    assert maybe_action("tengo 30 acciones de SAN a precio medio 4,10")


def test_gate_hits_a_bought_position():
    assert maybe_action("bought 5 ASML at 640 last March")
    assert maybe_action("compré 20 SAN a 4,10")
    assert maybe_action("10 ITX compradas el 2024-03-01 a 38")


def test_gate_hits_the_type_your_positions_prompt():
    """The line the import page puts in the composer must reach the
    classifier, or the first trade it invites is never proposed."""
    locales = Path(__file__).parents[1] / "src/stocks/web/locales"
    for lang in ("en", "es"):
        strings = json.loads((locales / lang / "import.json").read_text())
        assert maybe_action(strings["import.type_prompt"]), lang


def test_gate_skips_plain_questions():
    assert not maybe_action("what do you think of NVDA earnings?")
    assert not maybe_action("¿cómo va mi cartera hoy?")
    assert not maybe_action("is the market overvalued right now?")
    assert not maybe_action("¿qué tal el último informe de resultados?")


# ------------------------------------------------------------- import gate


def test_import_gate_hits_the_ask_en_and_es():
    assert tools.wants_import("importa transacciones")
    assert tools.wants_import("quiero que importes mis compras del pdf")
    assert tools.wants_import("lista las transacciones para importar")
    assert tools.wants_import("import my trades from this csv")
    assert tools.wants_import("sube el extracto de Revolut")
    assert tools.wants_import("carga mis movimientos del excel")


def test_import_gate_skips_the_spanish_homographs():
    """"me importa" is "I care" and "el importe" is "the amount" — a book full
    of trades says both, and neither is a request to import anything."""
    assert not tools.wants_import("no me importa la cartera ahora mismo")
    assert not tools.wants_import("es importante para mi cartera")
    assert not tools.wants_import("¿cuál es el importe total de mis compras?")
    assert not tools.wants_import("los importes de las ventas no cuadran")


def test_import_gate_skips_questions_and_other_actions():
    assert not tools.wants_import("¿qué opinas de mis compras de NVDA?")
    assert not tools.wants_import("add NVDA to favorites")
    assert not tools.wants_import("tengo 112 acciones de InMode a 18,16")


def test_import_gate_leaves_how_to_and_undo_to_the_model():
    """Prod eval 2026-10-29: an undo question got "attach the statement"."""
    assert not tools.wants_import(
        "me he equivocado de fichero al importar, ¿cómo lo deshago?")
    assert not tools.wants_import("¿cómo importo el csv de Revolut?")
    assert not tools.wants_import("how do I import my trades file?")
    assert not tools.wants_import("¿qué fichero subo para importar de DEGIRO?")
    assert not tools.wants_import("undo the last import of that csv")


# ------------------------------------------------------------------ parse


def test_parse_favorite():
    act = parse_action('{"action": "favorite", "ticker": "nvda"}')
    assert act == Action("favorite", "NVDA")


def test_parse_several_symbols_in_one_action():
    """"añade AAOI NBIS": one action on both, not AAOI alone."""
    act = parse_action('{"action": "add_ticker", "ticker": "aaoi", '
                       '"tickers": ["AAOI", "nbis", "bad symbol"]}')
    assert act == Action("add_ticker", "AAOI", {"more": ["NBIS"]})
    assert act.tickers == ["AAOI", "NBIS"]


def test_parse_several_symbols_only_for_tools_that_take_them():
    """Alerts carry prices that belong to one symbol: the rest are dropped."""
    act = parse_action('{"action": "set_alerts", "ticker": "NVDA", '
                       '"tickers": ["NVDA", "AMD"], '
                       '"alerts": [{"type": "above", "price": 150}]}')
    assert act.tickers == ["NVDA"]


def test_parse_several_symbols_capped():
    many = [f"T{i}" for i in range(60)]
    act = parse_action(json.dumps({"action": "favorite", "tickers": many}))
    assert act.ticker == "T0" and len(act.tickers) == tools.MAX_SYMBOLS


def test_revise_reads_the_edited_symbol_list():
    """The card's symbol field holds them all; one deleted there is gone."""
    act = Action("add_ticker", "NVDA", {"more": ["AMD", "PLTR"]})
    assert tools.form_of(act)["ticker"] == "NVDA, AMD, PLTR"
    assert tools.revise(act, "NVDA, PLTR", None).tickers == ["NVDA", "PLTR"]
    assert tools.revise(act, None, None) == act


def test_earlier_turns_name_the_symbols_past_the_cut():
    """"añádelas" after a long table means every row, not those before 300 chars."""
    answer = "Estas son las empresas con más potencial en IA. " * 8 + (
        "| **AMD** | chips | **PLTR** | software | IRPF 19 % | **UPST** |")
    out = tools.earlier_turns([{"role": "assistant", "content": answer}])
    assert "also names: AMD, PLTR, UPST" in out
    assert "IRPF" not in out


def test_parse_alerts_dedupes_and_validates():
    raw = json.dumps({
        "action": "set_alerts",
        "ticker": "NVDA",
        "alerts": [
            {"type": "below", "price": 120},
            {"type": "above", "price": "140"},
            {"type": "above", "price": 140},  # dup
            {"type": "sideways", "price": 1},  # unknown type
            {"type": "above", "price": -5},  # non-positive
            {"type": "above"},  # no price
        ],
    })
    act = parse_action(raw)
    assert act.alerts == [
        {"type": "below", "price": 120.0},
        {"type": "above", "price": 140.0},
    ]


def test_parse_tags_cleaned():
    raw = '{"action": "tag", "ticker": "AAPL", "tags": [" tech ", "Tech", ""]}'
    act = parse_action(raw)
    assert act.tags == ["tech"]


def test_parse_position_accepts_either_field():
    act = parse_action('{"action": "set_position", "ticker": "NVDA", "shares": "12.5"}')
    assert act.args == {"shares": 12.5}
    act = parse_action('{"action": "set_position", "ticker": "NVDA", "cost": 100}')
    assert act.args == {"cost": 100.0}


def test_parse_position_rejects_when_no_number_survives():
    assert parse_action('{"action": "set_position", "ticker": "NVDA"}') is None
    raw = '{"action": "set_position", "ticker": "NVDA", "shares": "lots"}'
    assert parse_action(raw) is None
    raw = '{"action": "set_position", "ticker": "NVDA", "shares": -3}'
    assert parse_action(raw) is None


def test_parse_add_ticker_name_is_optional():
    assert parse_action('{"action": "add_ticker", "ticker": "NVDA"}') == Action(
        "add_ticker", "NVDA", {})
    act = parse_action('{"action": "add_ticker", "ticker": "NVDA", "name": " NVIDIA "}')
    assert act.args == {"name": "NVIDIA"}


def test_parse_untag_needs_groups():
    assert parse_action('{"action": "untag", "ticker": "NVDA"}') is None
    act = parse_action('{"action": "untag", "ticker": "NVDA", "tags": ["ai"]}')
    assert act.tags == ["ai"]


def test_parse_ignores_surrounding_prose_and_fences():
    raw = 'Sure! ```json\n{"action": "favorite", "ticker": "BTC-EUR"}\n```'
    assert parse_action(raw) == Action("favorite", "BTC-EUR")


def test_parse_rejects_garbage():
    assert parse_action("no json here") is None
    assert parse_action('{"action": null}') is None
    assert parse_action('{"action": "favorite"}') is None  # no ticker
    assert parse_action('{"action": "favorite", "ticker": "not a ticker!"}') is None
    assert parse_action('{"action": "set_alerts", "ticker": "NVDA"}') is None
    assert parse_action('{"action": "tag", "ticker": "NVDA", "tags": []}') is None
    assert parse_action('{"action": "delete_account", "ticker": "NVDA"}') is None


def test_parse_drops_cross_kind_fields():
    raw = ('{"action": "favorite", "ticker": "NVDA", '
           '"alerts": [{"type": "above", "price": 1}], "tags": ["x"]}')
    act = parse_action(raw)
    assert act.args == {} and act.alerts == [] and act.tags == []


# ------------------------------------------------------------------ detect


class _StubProvider:
    classifier_model = "stub-mini"

    def __init__(self, reply=None, boom=False, replies=None):
        self.reply, self.boom = reply, boom
        self.replies = list(replies) if replies else None
        self.calls = []

    def complete(self, api_key, model, system, messages):
        self.calls.append((api_key, model, system, messages))
        if self.boom:
            raise RuntimeError("network down")
        return self.replies.pop(0) if self.replies else self.reply


def test_detect_repairs_an_off_contract_reply():
    p = _StubProvider(replies=["I'll favorite NVDA for you",
                               '{"action": "favorite", "ticker": "NVDA"}'])
    assert detect(p, "key", "fav this") == Action("favorite", "NVDA")
    assert len(p.calls) == 2


def test_detect_does_not_spend_a_repair_call_on_a_declined_action():
    # "no action" is the common case (a question, not a command) and it is a
    # valid answer to the contract — repairing it would double every turn.
    p = _StubProvider('{"action": null, "ticker": ""}')
    assert detect(p, "key", "is NVDA expensive?") is None
    assert len(p.calls) == 1


def test_detect_gives_up_after_two_unreadable_replies():
    p = _StubProvider("I cannot help with that")
    assert detect(p, "key", "fav this") is None
    assert len(p.calls) == 2


def test_detect_passes_context_and_parses():
    p = _StubProvider('{"action": "favorite", "ticker": "NVDA"}')
    act = detect(p, "key", "fav this", "The ticker in focus is NVDA.")
    assert act == Action("favorite", "NVDA")
    (_, model, system, messages), = p.calls
    assert model == "stub-mini"
    assert "ONE app action" in system
    assert "ticker in focus is NVDA" in messages[0]["content"]
    assert "User message: fav this" in messages[0]["content"]


def test_detect_swallows_provider_errors():
    assert detect(_StubProvider(boom=True), "key", "fav this") is None


def test_detect_falls_down_the_chain_when_a_provider_does_not_answer():
    # A dead BYOK key must not turn a ledger request into a plain answer.
    dead = _StubProvider(boom=True)
    alive = _StubProvider('{"action": "favorite", "ticker": "NVDA"}')
    act = detect(dead, "k1", "fav this", fallbacks=[(alive, "k2")])
    assert act == Action("favorite", "NVDA")
    assert alive.calls[0][0] == "k2"


def test_detect_does_not_ask_again_after_an_off_contract_reply():
    garbled = _StubProvider("I cannot help with that")
    alive = _StubProvider('{"action": "favorite", "ticker": "NVDA"}')
    assert detect(garbled, "k1", "fav this", fallbacks=[(alive, "k2")]) is None
    assert alive.calls == []


# ------------------------------------------------------------------ execute


def _watchlist(tmp_path, items):
    p = tmp_path / "watchlist.yaml"
    p.write_text(yaml.safe_dump({"watchlist": items}))
    return p


def _read(p):
    return {i["ticker"]: i for i in yaml.safe_load(p.read_text())["watchlist"]}


def test_execute_favorite_idempotent_and_creates_entry(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "AAPL", "favorite": True}])
    execute(Action("favorite", "AAPL"), p)  # already set — no flip
    execute(Action("favorite", "NVDA"), p)  # not listed — entry created
    items = _read(p)
    assert items["AAPL"].get("favorite") is True
    assert items["NVDA"].get("favorite") is True
    execute(Action("unfavorite", "AAPL"), p)
    assert "favorite" not in _read(p)["AAPL"]


def test_execute_alerts_merge_with_existing(tmp_path):
    p = _watchlist(tmp_path, [
        {"ticker": "NVDA", "alerts": [{"type": "rsi_below", "level": 30},
                                      {"type": "below", "price": 120}]},
    ])
    execute(Action("set_alerts", "NVDA", {"alerts": [
        {"type": "below", "price": 120.0},  # already there (int/float equal)
        {"type": "above", "price": 140.0},
    ]}), p)
    alerts = _read(p)["NVDA"]["alerts"]
    assert {"type": "rsi_below", "level": 30} in alerts  # history rule kept
    assert {"type": "above", "price": 140.0} in alerts
    assert sum(a["type"] == "below" for a in alerts) == 1  # not duplicated


def test_execute_tags_append(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "NVDA", "tags": ["ai"]}])
    execute(Action("tag", "NVDA", {"tags": ["tech", "AI"]}), p)
    assert _read(p)["NVDA"]["tags"] == ["ai", "tech"]  # dedup case-insensitive


def test_execute_untag_keeps_the_others(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "NVDA", "tags": ["ai", "tech"]}])
    execute(Action("untag", "NVDA", {"tags": ["TECH"]}), p)  # case-insensitive
    assert _read(p)["NVDA"]["tags"] == ["ai"]


def test_execute_untag_last_group_drops_the_key(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "NVDA", "tags": ["ai"]}])
    execute(Action("untag", "NVDA", {"tags": ["ai"]}), p)
    assert "tags" not in _read(p)["NVDA"]


def test_execute_add_ticker_creates_the_entry_with_a_name(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "AAPL"}])
    execute(Action("add_ticker", "NVDA", {"name": "NVIDIA"}), p)
    assert _read(p)["NVDA"]["name"] == "NVIDIA"


def test_execute_add_ticker_never_overwrites_an_existing_name(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "NVDA", "name": "My NVDA"}])
    execute(Action("add_ticker", "NVDA", {"name": "NVIDIA"}), p)
    assert _read(p)["NVDA"]["name"] == "My NVDA"


def test_execute_several_symbols(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "AAPL"}])
    execute(Action("add_ticker", "AAOI", {"name": "Applied", "more": ["NBIS"]}), p)
    items = _read(p)
    assert {"AAOI", "NBIS"} <= set(items)
    assert "name" not in items["NBIS"] and "name" not in items["AAOI"]
    execute(Action("tag", "AAOI", {"tags": ["ai"], "more": ["NBIS"]}), p)
    assert _read(p)["NBIS"]["tags"] == ["ai"]


def test_execute_remove_ticker(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "AAPL"}, {"ticker": "NVDA"}])
    execute(Action("remove_ticker", "NVDA"), p)
    assert set(_read(p)) == {"AAPL"}


def test_execute_remove_ticker_never_creates_one(tmp_path):
    """The other mutators create the entry they touch; removal must not."""
    p = _watchlist(tmp_path, [{"ticker": "AAPL"}])
    execute(Action("remove_ticker", "MSFT"), p)
    assert set(_read(p)) == {"AAPL"}


def test_execute_set_position_leaves_the_field_it_was_not_given(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "NVDA", "shares": 5, "cost": 100}])
    execute(Action("set_position", "NVDA", {"shares": 12.5}), p)
    entry = _read(p)["NVDA"]
    assert entry["shares"] == 12.5 and entry["cost"] == 100


def test_execute_set_position_zero_clears(tmp_path):
    p = _watchlist(tmp_path, [{"ticker": "NVDA", "shares": 5, "cost": 100}])
    execute(Action("set_position", "NVDA", {"shares": 0.0}), p)
    entry = _read(p)["NVDA"]
    assert "shares" not in entry and entry["cost"] == 100


# ------------------------------------------------------------------ replies


def _translate(key, **kwargs):
    """Stand-in translator: shows the key and its filled slots."""
    return f"{key}({', '.join(f'{k}={v}' for k, v in sorted(kwargs.items()))})"


def test_reply_alerts_renders_every_rule():
    act = Action("set_alerts", "NVDA", {"alerts": [
        {"type": "below", "price": 120.0}, {"type": "above", "price": 140.0}]})
    out = tools.reply(act, _translate)
    assert "chat.action_alert_below(price=120)" in out
    assert "chat.action_alert_above(price=140)" in out
    assert out.startswith("chat.action_alerts_set(")


def test_reply_groups_join():
    act = Action("untag", "NVDA", {"tags": ["ai", "tech"]})
    assert tools.reply(act, _translate) == (
        "chat.action_untagged(groups=ai, tech, ticker=NVDA)")


def test_reply_position_lists_only_what_was_set():
    act = Action("set_position", "NVDA", {"shares": 12.0})
    out = tools.reply(act, _translate)
    assert "chat.action_position_shares(value=12)" in out
    assert "position_cost" not in out


def test_reply_several_symbols_reads_the_plural():
    act = Action("add_ticker", "AAOI", {"more": ["NBIS"]})
    assert tools.reply(act, _translate) == "chat.action_added_many(ticker=AAOI, NBIS)"
    assert tools.proposal(act, _translate).startswith("chat.propose_added_many(")


def test_every_tool_has_a_locale_key():
    """A tool whose confirmation key is missing would answer with the raw key."""
    import json
    from pathlib import Path

    catalog = json.loads(
        (Path(__file__).resolve().parents[1] / "src" / "stocks" / "web"
         / "locales" / "en" / "chat.json").read_text(encoding="utf-8")
    )
    assert all(t.reply_key in catalog for t in tools.TOOLS.values())
    for t in tools.TOOLS.values():
        if t.many:
            assert t.reply_key + "_many" in catalog
            assert t.reply_key.replace("action_", "propose_") + "_many" in catalog


# ------------------------------------------------------------------ catalog


def test_system_prompt_lists_every_tool():
    """The router can only pick an action the prompt told it about."""
    assert all(f'"{name}"' in tools._SYSTEM
               for name in tools.TOOLS if name not in tools._UNROUTED)


def test_kinds_tracks_the_registry():
    assert set(tools.KINDS) == set(tools.TOOLS) | set(tools.BOOK)
    assert not set(tools.TOOLS) & set(tools.BOOK)


def test_search_step_names_the_queries_behind_the_hits():
    from stocks.chat import engine
    from stocks.chat import websearch as chat_web

    hits = [chat_web.Result("a", "https://a", "", query="HODO stock news"),
            chat_web.Result("b", "https://b", "", query="HODO stock news"),
            chat_web.Result("pasted", "https://c", "")]
    (step,) = engine.trace(None, hits, [])
    assert step["tool"] == "search_web" and step["arg"] == "HODO stock news"


def test_book_snapshot_survives_a_book_with_no_price_at_all(tmp_path):
    import pandas as pd

    from stocks.chat import engine

    tbl = pd.DataFrame(
        {"shares": [3.0], "value": [None], "cost": [30.0], "pnl": [None],
         "pnl_pct": [None], "day_pct": [None], "weight": [None]},
        index=["CAT"], dtype=object)
    watchlist = tmp_path / "watchlist.yaml"
    watchlist.write_text("watchlist: []\n")
    assert "- CAT: 3 sh" in engine.book_snapshot(tbl, watchlist)



# ----------------------------------------------------------------- exit rules


def _criteria_action() -> Action:
    return parse_action(json.dumps({
        "action": "set_criteria", "ticker": "AMD",
        "criteria": [{"rule": "below", "level": "95,5"},
                     {"rule": "drawdown_cost", "level": 30},
                     {"rule": "moon", "level": 1}],
        "thesis": "  Data-centre   share gains ",
    }))


def test_exit_rules_parse_to_known_measures_with_their_thesis():
    act = _criteria_action()
    assert act.kind == "set_criteria" and act.ticker == "AMD"
    assert act.args == {"criteria": [{"rule": "below", "level": 95.5},
                                     {"rule": "drawdown_cost", "level": 30.0}],
                        "thesis": "Data-centre share gains"}
    # A thesis with no rule to check is a note, not an exit rule.
    assert parse_action(json.dumps({"action": "set_criteria", "ticker": "AMD",
                                    "thesis": "long term"})) is None


def test_exit_rules_are_written_to_the_journal_never_the_watchlist(tmp_path):
    from stocks.chat import journal

    act = _criteria_action()
    watchlist = tmp_path / "watchlist.yaml"
    with pytest.raises(ValueError):
        execute(act, watchlist)
    execute(act, watchlist, journal_path=tmp_path / "journal.json")
    assert not watchlist.exists()
    rules = journal.criteria(journal.load(tmp_path / "journal.json"))
    assert {(r.ticker, r.snapshot["rule"]) for r in rules} == {
        ("AMD", "below"), ("AMD", "drawdown_cost")}
    assert all(r.evidence == "Data-centre share gains" for r in rules)


def test_the_exit_rule_card_round_trips_its_fields():
    act = _criteria_action()
    form = tools.form_of(act)
    assert form["crit_below"] == "95.5" and form["crit_drawdown_cost"] == "30"
    assert form["crit_weight_above"] == "" and form["thesis"] == "Data-centre share gains"
    edited = {**form, "crit_below": "", "crit_weight_above": "20"}
    revised = tools.revise(act, "AMD", tools.args_from_form("set_criteria", edited))
    assert revised.args == {
        "criteria": [{"rule": "drawdown_cost", "level": 30.0},
                     {"rule": "weight_above", "level": 20.0}],
        "thesis": "Data-centre share gains"}
    # Every box emptied leaves nothing to check: not a usable edit.
    blank = {k: "" for k in form if k.startswith("crit_")}
    assert tools.revise(act, "AMD", tools.args_from_form(
        "set_criteria", {**form, **blank})) is None


def test_a_thesis_rule_rides_the_card_as_its_pillars():
    # Drafted by the answer (`propose_action`), which reads its call as is.
    act = tools.proposed({
        "action": "set_criteria", "ticker": "AMD",
        "criteria": [{"rule": "thesis", "pillars": ["AI share grows", "Margins hold"]},
                     {"rule": "below", "level": 90}]})
    assert "crit_thesis" in tools.form_names(act)
    # A card without a thesis keeps the box out.
    assert "crit_thesis" not in tools.form_names(_criteria_action())
    form = tools.form_of(act)
    assert form["crit_thesis"] == "AI share grows · Margins hold"
    edited = {**form, "crit_thesis": "AI share grows; Margins hold · FCF positive"}
    revised = tools.revise(act, "AMD", tools.args_from_form("set_criteria", edited))
    assert revised.args["criteria"][-1] == {
        "rule": "thesis", "pillars": ["AI share grows", "Margins hold", "FCF positive"]}
    from stocks.i18n import translate

    line = tools.reply(act, lambda key, **kw: translate(key, "en", **kw))
    assert "AI share grows · Margins hold" in line


def test_the_exit_rule_confirmation_names_each_rule():
    from stocks.i18n import translate

    act = _criteria_action()
    for lang in ("en", "es"):
        def tr(key, lang=lang, **kw):
            return translate(key, lang, **kw)

        line = tools.reply(act, tr)
        assert "AMD" in line and "95.5" in line and "30" in line and "{" not in line
        asked = tools.proposal(act, tr)
        assert "AMD" in asked and "chat." not in asked


def _buy_criteria_action() -> Action:
    return parse_action(json.dumps({
        "action": "set_criteria", "ticker": "NVDA",
        "criteria": [{"rule": "buy_below", "level": 100},
                     {"rule": "buy_pe_fwd_below", "level": 30}],
        "thesis": "Inference demand",
    }))


def test_a_buy_zone_card_shows_no_exit_price_fields():
    names = tools.form_names(_buy_criteria_action())
    assert {"crit_buy_below", "crit_buy_pe_fwd_below"} <= set(names)
    assert not {"crit_below", "crit_drawdown_cost", "crit_weight_above"} & set(names)
    assert "crit_buy_gross_margin_above" not in names


def test_the_buy_zone_card_round_trips_and_says_entry():
    act = _buy_criteria_action()
    form = tools.form_of(act)
    assert form["crit_buy_below"] == "100" and form["crit_buy_pe_fwd_below"] == "30"
    revised = tools.revise(act, "NVDA", tools.args_from_form(
        "set_criteria", {**form, "crit_buy_below": "95"}))
    assert revised.args["criteria"] == [{"rule": "buy_below", "level": 95.0},
                                        {"rule": "buy_pe_fwd_below", "level": 30.0}]
    assert tools._reply_key(act) == "chat.action_entry_set"
    both = parse_action(json.dumps({
        "action": "set_criteria", "ticker": "NVDA",
        "criteria": [{"rule": "buy_below", "level": 100},
                     {"rule": "below", "level": 80}]}))
    assert tools._reply_key(both) == "chat.action_rules_set"
    assert tools._reply_key(_criteria_action()) == "chat.action_criteria_set"


def test_a_buy_zone_follows_the_name_so_its_closes_are_fetched(tmp_path):
    from stocks.chat import journal

    watchlist = tmp_path / "watchlist.yaml"
    execute(_buy_criteria_action(), watchlist, journal_path=tmp_path / "journal.json")
    assert "NVDA" in watchlist.read_text()
    rules = journal.criteria(journal.load(tmp_path / "journal.json"), side="buy")
    assert {r.snapshot["rule"] for r in rules} == {"buy_below", "buy_pe_fwd_below"}

def _slow_criteria_action() -> Action:
    return parse_action(json.dumps({
        "action": "set_criteria", "ticker": "AMD",
        "criteria": [{"rule": "operating_margin_below", "level": 15, "quarters": 2},
                     {"rule": "ceo_change"}],
    }))


def test_a_card_shows_only_the_slow_rules_its_proposal_uses():
    assert "crit_ceo_change" not in tools.form_names(_criteria_action())
    assert "crit_quarters" not in tools.form_names(_criteria_action())
    names = tools.form_names(_slow_criteria_action())
    assert {"crit_operating_margin_below", "crit_quarters",
            "crit_ceo_change"} <= set(names)
    assert "crit_gross_margin_below" not in names and "crit_dividend_cut" not in names
    assert "crit_below" in names  # the price rules are always offered


def test_slow_rules_round_trip_the_card_with_their_run_and_boxes():
    act = _slow_criteria_action()
    form = tools.form_of(act)
    assert form["crit_operating_margin_below"] == "15" and form["crit_quarters"] == "2"
    assert form["crit_ceo_change"] is True
    edited = {**form, "crit_quarters": "3", "crit_ceo_change": False}
    revised = tools.revise(act, "AMD", tools.args_from_form("set_criteria", edited))
    assert revised.args["criteria"] == [
        {"rule": "operating_margin_below", "level": 15.0, "quarters": 3}]
    # The A2UI renderer posts a ticked box back as a string.
    ticked = {**form, "crit_ceo_change": "true"}
    back = tools.args_from_form("set_criteria", ticked)
    assert {"rule": "ceo_change"} in back["criteria"]


def test_slow_rules_read_in_the_confirmation():
    from stocks.i18n import translate

    act = _slow_criteria_action()
    for lang in ("en", "es"):
        def tr(key, lang=lang, **kw):
            return translate(key, lang, **kw)

        line = tools.reply(act, tr)
        assert "15" in line and "CEO" in line and "{" not in line and "chat." not in line


def _alert(price, kind="below"):
    return ('{"action": "set_alerts", "ticker": "NVDA", '
            f'"alerts": [{{"type": "{kind}", "price": {price}}}]}}')


@pytest.mark.parametrize("message", [
    "avísame si NVDA cae un 5%",
    "avisa'm si NVDA baixa un 5 %",
    "let me know if NVDA drops 5 percent",
])
def test_an_alert_in_percent_is_a_level_from_the_current_price(message):
    # It once saved "below $5" for "cae un 5%".
    act = detect(_StubProvider(_alert(5)), "key", message, price=lambda t: 200.0)
    assert act.alerts == [{"type": "below", "price": 190.0}]
    up = detect(_StubProvider(_alert(5, "above")), "key", message,
                price=lambda t: 200.0)
    assert up.alerts == [{"type": "above", "price": 210.0}]


def test_a_price_alert_is_left_as_typed():
    def no_quote(ticker):
        raise AssertionError("quoted a price alert")

    act = detect(_StubProvider(_alert(150)), "key", "avísame si NVDA cae a 150",
                 price=no_quote)
    assert act.alerts == [{"type": "below", "price": 150.0}]


def test_an_alert_in_percent_without_a_price_is_no_alert():
    assert detect(_StubProvider(_alert(5)), "key", "avísame si NVDA cae un 5%",
                  price=lambda t: None) is None
