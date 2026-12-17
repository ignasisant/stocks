"""The A2UI surfaces the server builds, and the catalog the drawer draws.

A surface is data, drawn by `frontend/app/src/chat/a2ui.tsx` from a fixed
catalog (`chat/a2ui.py`). The two failures worth a test are a component the
server emits and the drawer cannot draw — an empty card, silently — and a
surface whose parts do not add up (a child named and never sent, no root).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from stocks.chat import a2ui, tools
from stocks.portfolio import llm_map

APP = Path(__file__).resolve().parents[1] / "frontend" / "app" / "src"
RENDERER = APP / "chat" / "a2ui.tsx"


def _say(key: str) -> str:
    return key


def test_the_drawer_draws_exactly_the_catalog():
    text = RENDERER.read_text()
    block = text[text.index("const CATALOG"):]
    block = block[:block.index("\n};")]
    drawn = set(re.findall(r"^  ([A-Z][A-Za-z]+):", block, re.M))
    assert drawn == set(a2ui.CATALOG)


def test_a_component_is_held_to_the_catalog_as_it_is_built():
    with pytest.raises(ValueError, match="missing"):
        a2ui.component("x", "TextField", label="Shares")
    with pytest.raises(ValueError, match="unknown"):
        a2ui.component("x", "Text", text="hi", onClick="alert(1)")
    with pytest.raises(KeyError):
        a2ui.component("x", "Script", src="evil.js")


def test_a_surface_has_a_root_and_every_child_it_names():
    good = a2ui.surface("s", [a2ui.component("root", "Column", children=["t"]),
                              a2ui.component("t", "Text", text="hi")], {})
    a2ui.check(good)
    orphan = a2ui.surface("s", [a2ui.component("root", "Column", children=["t"])], {})
    with pytest.raises(ValueError, match="children"):
        a2ui.check(orphan)
    rootless = a2ui.surface("s", [a2ui.component("t", "Text", text="hi")], {})
    with pytest.raises(ValueError, match="root"):
        a2ui.check(rootless)


@pytest.mark.parametrize("act", [
    tools.Action("favorite", "AAPL", {}),
    tools.Action("set_alerts", "AAPL", {"alerts": [
        {"type": "above", "price": 200.0}, {"type": "below", "price": 1500000.0},
    ]}),
    tools.Action("tag", "AAPL", {"tags": ["Tech", "Core"]}),
    tools.Action("add_ticker", "NVDA", {"name": "Nvidia"}),
    tools.Action("set_position", "AAPL", {"shares": 10.0, "cost": 187.5}),
])
def test_every_tool_s_form_reads_back_as_the_same_action(act):
    offer = {"id": "act_1", "kind": act.kind, "ticker": act.ticker, "args": act.args}
    messages = a2ui.proposal_form(offer, _say)
    a2ui.check(messages)
    form = messages[-1]["updateDataModel"]["value"]["form"]
    assert "e+" not in "".join(form.values()), "a big number is written out"
    fields = {c["id"] for c in messages[1]["updateComponents"]["components"]}
    names = tools.FORMS.get(act.kind, ())
    assert fields == {"root", "f_ticker", *(f"f_{n}" for n in names)}
    assert tools.revise(act, form["ticker"], tools.args_from_form(act.kind, form)) == act


def test_a_mapping_surface_offers_every_field_over_the_file_s_own_columns():
    mapping = {"header_row": 0, "columns": {"date": 0, "ticker": 1, "action": 2},
               "date_format": "", "decimal": ".", "thousands": "", "action_map": {},
               "asset_class": ""}
    messages = a2ui.column_mapping(mapping, ["When · 02/01", "What · AAPL", "Side"], _say)
    a2ui.check(messages)
    comps = {c["id"]: c for c in messages[1]["updateComponents"]["components"]}
    assert {f"c_{f}" for f in llm_map.FIELDS} <= set(comps)
    assert comps["c_date"]["options"][1] == {"label": "When · 02/01", "value": "0"}
    data = messages[-1]["updateDataModel"]["value"]["mapping"]["columns"]
    assert data["date"] == "0" and data["fee"] == ""


def test_a_grid_s_columns_are_named_by_header_and_sample():
    grid = [["Fecha", "", "Precio"], ["", "", ""], ["02/01/2024", "AAPL", "12,50"]]
    assert llm_map.columns(grid, 0) == (
        "Fecha · 02/01/2024", "#2 · AAPL", "Precio · 12,50",
    )


@pytest.mark.parametrize("said", [{"trade": "sell", "price": 26.51}, {}])
def test_a_trade_form_presets_what_was_said(said):
    offer = {"id": "act_1", "kind": "add_transaction", "ticker": "S",
             "book": {"fill": {**said, "date": "2026-10-09", "currency": "USD"}}}
    messages = a2ui.trade_form(offer, lambda key, **kw: key)
    a2ui.check(messages)
    (data,) = [m["updateDataModel"]["value"] for m in messages
               if "updateDataModel" in m]
    assert data["form"]["date"] == "2026-10-09"
    assert data["form"]["trade"] == said.get("trade", "")
    (side,) = [c for m in messages for c in m.get("updateComponents", {})
               .get("components", []) if c["id"] == "f_trade"]
    # Unsaid, the side starts blank: never a sale booked as a buy by default.
    assert side["options"][0]["value"] == ("buy" if said else "")
    assert data["position"] == {"lots": []}


def test_an_exit_rule_form_ticks_its_events_and_hides_the_rules_it_does_not_use():
    act = tools.Action("set_criteria", "AMD", {"criteria": [
        {"rule": "operating_margin_below", "level": 15.0, "quarters": 2},
        {"rule": "ceo_change"}]})
    offer = {"id": "act_1", "kind": act.kind, "ticker": act.ticker, "args": act.args}
    messages = a2ui.proposal_form(offer, _say)
    a2ui.check(messages)
    comps = {c["id"]: c["component"]
             for c in messages[1]["updateComponents"]["components"]}
    assert comps["f_crit_ceo_change"] == "CheckBox"
    assert comps["f_crit_quarters"] == comps["f_crit_below"] == "TextField"
    assert "f_crit_dividend_cut" not in comps and "f_crit_gross_margin_below" not in comps
    form = messages[-1]["updateDataModel"]["value"]["form"]
    assert form["crit_ceo_change"] is True
    assert tools.revise(act, "AMD", tools.args_from_form(act.kind, form)) == act


@pytest.mark.parametrize("unit, label", [
    ("fund", "chat.action_field_quantity_fund"),
    ("coin", "chat.action_field_quantity_coin"),
    (None, "chat.action_field_quantity_share"),
])
def test_a_trade_form_counts_a_fund_in_units_and_a_coin_in_an_amount(unit, label):
    fill = {"date": "2026-11-18", "currency": "EUR", **({"unit": unit} if unit else {})}
    offer = {"id": "act_1", "kind": "add_transaction", "ticker": "X",
             "book": {"fill": fill}}
    messages = a2ui.trade_form(offer, lambda key, **kw: key)
    (quantity,) = [c for m in messages for c in m.get("updateComponents", {})
                   .get("components", []) if c["id"] == "f_quantity"]
    assert quantity["label"] == label
    ids = {c["id"] for m in messages for c in m.get("updateComponents", {})
           .get("components", [])}
    # A fund is as often bought by the sum: a field for it beside the units.
    assert ("f_amount" in ids) == (unit == "fund")


def test_every_vocabulary_name_is_a_real_design_token():
    from stocks.web import ds

    known = set(ds.tokens())
    for prop, names in a2ui.VOCABULARY.items():
        for name, token in names.items():
            assert token in known, f"{prop}.{name} names no token ({token})"


GOOD_PANEL = [
    {"id": "root", "component": "Box", "children": ["h", "m"],
     "surface": "card", "space": "md", "accent": "up", "columns": 2},
    {"id": "h", "component": "Text", "text": "Hoy", "variant": "h3",
     "color": "muted"},
    {"id": "m", "component": "Metric", "label": "Cartera", "value": "+1,2 %",
     "tone": "up"},
]


def test_a_composed_panel_is_checked_and_becomes_a_surface():
    messages = a2ui.drawn(GOOD_PANEL)
    parts = messages[1]["updateComponents"]["components"]
    assert [p["component"] for p in parts] == ["Box", "Text", "Metric"]
    assert parts[0]["surface"] == "card"


@pytest.mark.parametrize("bad", [
    [{"id": "root", "component": "Chart", "series": []}],          # not drawable
    [{"id": "root", "component": "Text", "text": {"path": "/x"}}],  # a binding
    [{"id": "root", "component": "Text", "text": "a", "action": "go"}],
    [{"id": "root", "component": "Text", "text": "a", "color": "#ff0000"}],
    [{"id": "root", "component": "Box", "children": [], "space": "12px"}],
    [{"id": "root", "component": "Box", "children": [], "surface": "neon"}],
    [{"id": "root", "component": "Box", "children": [], "columns": 4}],
    [{"id": "root", "component": "Box", "children": [], "columns": "2"}],
    [{"id": "root", "component": "Box", "children": ["ghost"]}],   # dangling
    [{"id": "t", "component": "Text", "text": "a"}],               # no root
    [{"id": "root", "component": "Text", "text": "a", "variant": "script"}],
    [{"id": "root", "component": "Text", "text": "x" * 241}],
    [{"id": "root", "component": {"x": 1}}],
    [{"component": "Text", "text": "a"}],                          # no id
    [],
    "root",
    [{"id": f"t{i}", "component": "Text", "text": "a"} for i in range(41)],
])
def test_a_composed_panel_refuses_what_it_should_not_draw(bad):
    with pytest.raises(ValueError):
        a2ui.drawn(bad)


def test_the_draw_tool_is_offered_to_the_drawer_only():
    from stocks.chat import toolbox

    spec = toolbox.TOOLS["draw_layout"][0]
    assert "Box" in spec.description and "card" in spec.description
    assert toolbox._draw({"components": GOOD_PANEL}, toolbox.Context()) \
        == "Nothing can be drawn here."
    drawn = toolbox._draw({"components": GOOD_PANEL},
                          toolbox.Context(proposes=True))
    assert drawn.startswith(toolbox.DRAWN)
    refused = toolbox._draw({"components": [{"id": "root", "component": "Chart"}]},
                            toolbox.Context(proposes=True))
    assert refused.startswith("Not drawn:")
