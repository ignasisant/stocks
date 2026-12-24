"""A2UI surfaces the server builds for the drawer to draw.

A2UI (a2ui.org, v0.9) is UI as data: a surface is a flat list of components
from a catalog the client already knows how to draw, plus a JSON data model
the components bind to by JSON Pointer. Nothing in it is code, so a surface
cannot run anything in the reader's browser — the worst a malformed one can do
is draw nothing — and the drawer grows a new card without growing a component
for it.

Most surfaces here are built by the server from data it already holds — a
proposal's fields, a mapping's columns — and never written by a model: a model
at most chooses *which* surface and with what arguments, the way the classifier
chooses a tool, and this module lays it out. The one exception is
`draw_layout`: a model composes a small panel from the DRAWABLE components,
styled only by the token names in VOCABULARY, and `drawn` checks every part
(literal values, no bindings, no actions, capped in size) before the drawer
sees it. A part the check refuses is never sent, so a bad panel draws nothing
rather than something unchecked.

The catalog is the app's own: the basic catalog's layout and input components the
drawer needs (a `DateTimeInput` among them, drawn as a day), plus four of its
own — `Metric` (a label over a figure, the KPI readout), `Ticker` (a symbol
with its logo, linking to its page: every ticker on screen is one), `Chart`
(closes drawn as a line, one per symbol, the figures a server fetched and
never a model's), `Donut` (weights as a ring, one split or several keyed by
name with `by` picking one) and `TradeImpact` (what a trade being typed does
to the position: the shares left and the sale's gain, or the new average
cost, worked out live from the held parcels the server sent) — and a `Slider` and a
`ChoicePicker` that may carry an `action`, sent when the reader lets go of the
one or picks from the other. `chat/a2ui.tsx` draws exactly this set, and
`tests/test_chat_a2ui.py` holds the two to each other.

On the AG-UI wire a surface travels as an activity: `ACTIVITY_SNAPSHOT` with
`activityType` "a2ui" and the surface's messages as its content.
"""

from __future__ import annotations

from typing import Any

VERSION = "v0.9"
# A URI naming the catalog, as A2UI asks. A URN rather than a URL: there is no
# document to fetch at it, the drawer carries the catalog in its bundle.
CATALOG_ID = "urn:mybrainstock:a2ui:catalog:v1"
ACTIVITY_TYPE = "a2ui"

# component -> (required props, optional props). What the drawer draws.
CATALOG: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "Column": (frozenset({"children"}), frozenset({"align", "justify"})),
    "Row": (frozenset({"children"}), frozenset({"align", "justify"})),
    "Box": (frozenset({"children"}),
            frozenset({"surface", "space", "accent", "columns"})),
    "Text": (frozenset({"text"}), frozenset({"variant", "color"})),
    "Divider": (frozenset(), frozenset({"axis"})),
    "TextField": (frozenset({"label", "value"}), frozenset({"variant"})),
    "DateTimeInput": (frozenset({"value"}), frozenset({"label"})),
    "ChoicePicker": (frozenset({"options", "value"}),
                     frozenset({"label", "variant", "action"})),
    "CheckBox": (frozenset({"label", "value"}), frozenset()),
    "Slider": (frozenset({"value", "min", "max"}),
               frozenset({"label", "step", "action"})),
    "Button": (frozenset({"text"}), frozenset({"variant", "action"})),
    "Metric": (frozenset({"label", "value"}), frozenset({"tone", "hint"})),
    "Ticker": (frozenset({"symbol"}), frozenset()),
    "Chart": (frozenset({"series"}), frozenset({"mode", "label"})),
    "Donut": (frozenset({"slices"}), frozenset({"by", "label", "other"})),
    "TradeImpact": (frozenset({"trade", "quantity", "price", "lots"}),
                    frozenset({"amount", "currency", "labels"})),
}


# The design tokens a composed surface may name, by the prop that takes them.
# A name maps to a `--ag-*` token (`web/ds.py`); the drawer reads the token, so
# a value the model invents is refused here, never painted. Every target must
# exist in `ds.tokens()` (`tests/test_chat_a2ui.py` holds that).
SURFACES = {"page": "surface-page", "raised": "surface-raised",
            "card": "surface-card", "band": "surface-band",
            "hover": "surface-hover"}
TONES = {"up": "up", "down": "down", "info": "info", "warn": "warn",
         "brand": "brand-accent", "primary": "text-primary",
         "secondary": "text-secondary", "muted": "text-muted"}
SPACES = {"sm": "space-sm", "md": "space-md", "lg": "space-lg"}
VOCABULARY: dict[str, dict[str, str]] = {
    "surface": SURFACES, "accent": TONES, "color": TONES, "space": SPACES,
}
COLUMNS = (1, 2, 3)

# What a model may compose: layout and figures only. Nothing that binds to the
# data model, presses back to the server, or draws a chart it was not sent.
DRAWABLE = frozenset({"Column", "Row", "Box", "Text", "Divider", "Metric",
                      "Ticker"})
TEXT_VARIANTS = ("body", "h3", "caption")
DRAW_SURFACE = "draw_layout"
DRAW_MAX_PARTS = 40
DRAW_MAX_TEXT = 240


def tokens_named() -> dict[str, list[str]]:
    """The names a composed surface may use, per prop, for the model's prompt."""
    return {prop: sorted(names) for prop, names in VOCABULARY.items()} | {
        "columns": [str(n) for n in COLUMNS]}


def path(pointer: str) -> dict[str, str]:
    """A binding to the data model, `{"path": "/form/shares"}`."""
    return {"path": pointer}


def component(cid: str, kind: str, **props: Any) -> dict:
    """One component, checked against the catalog as it is built."""
    required, optional = CATALOG[kind]
    given = {k for k, v in props.items() if v is not None}
    missing = required - given
    unknown = given - required - optional
    if missing or unknown:
        raise ValueError(f"{kind} {cid}: missing {sorted(missing)}, "
                         f"unknown {sorted(unknown)}")
    for prop, names in VOCABULARY.items():
        value = props.get(prop)
        if value is not None and not (isinstance(value, str) and value in names):
            raise ValueError(f"{kind} {cid}: {prop} {value!r} is not one "
                             f"of {sorted(names)}")
    columns = props.get("columns")
    if columns is not None and not (type(columns) is int and columns in COLUMNS):
        raise ValueError(f"{kind} {cid}: columns {columns!r} is not 1-3")
    return {"id": cid, "component": kind,
            **{k: v for k, v in props.items() if v is not None}}


def event(name: str, **context: Any) -> dict:
    """A server action: sent back as `{name, surfaceId, context}` on press."""
    return {"event": {"name": name, "context": context}}


def surface(surface_id: str, components: list[dict], data: dict) -> list[dict]:
    """The three messages that put one surface on screen, whole.

    The root is the component with id "root", as A2UI requires; every child a
    component names has to be in the list, which `check` holds a test to.
    """
    return [
        {"version": VERSION,
         "createSurface": {"surfaceId": surface_id, "catalogId": CATALOG_ID,
                           "sendDataModel": True}},
        {"version": VERSION,
         "updateComponents": {"surfaceId": surface_id, "components": components}},
        {"version": VERSION,
         "updateDataModel": {"surfaceId": surface_id, "value": data}},
    ]


def data_update(surface_id: str, pointer: str, value: Any) -> dict:
    """One change to a surface's data model, for a surface already drawn."""
    return {"version": VERSION,
            "updateDataModel": {"surfaceId": surface_id, "path": pointer,
                                "value": value}}


def check(messages: list[dict]) -> None:
    """Raise unless `messages` is one well-formed surface in this catalog."""
    ids: set[str] = set()
    refs: set[str] = set()
    for message in messages:
        if message.get("version") != VERSION:
            raise ValueError("wrong A2UI version")
        body = message.get("updateComponents")
        if not body:
            continue
        for comp in body["components"]:
            kind = comp.get("component")
            if kind not in CATALOG:
                raise ValueError(f"{kind} is not in the catalog")
            props = {k: v for k, v in comp.items() if k not in ("id", "component")}
            component(comp["id"], kind, **props)
            ids.add(comp["id"])
            refs.update(comp.get("children") or [])
    if "root" not in ids:
        raise ValueError("no root component")
    if refs - ids:
        raise ValueError(f"children not in the surface: {sorted(refs - ids)}")


def drawn(parts: Any) -> list[dict]:
    """The surface a model composed, checked, or ValueError saying why not.

    `parts` is the flat list the model sent: each item `{id, component, ...}`,
    the root named "root". Literal values only: a `{path}` binding or an
    `action` is refused, a kind outside DRAWABLE is refused, and the size is
    capped, so the most a composed surface can do is show text and figures.
    """
    if not isinstance(parts, list) or not 1 <= len(parts) <= DRAW_MAX_PARTS:
        raise ValueError(f"components: a list of 1 to {DRAW_MAX_PARTS} parts")
    built: list[dict] = []
    for raw in parts:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            raise ValueError("every part needs a string id")
        kind = raw.get("component")
        if not isinstance(kind, str) or kind not in DRAWABLE:
            raise ValueError(f"{kind!r} cannot be composed; use one of "
                             f"{sorted(DRAWABLE)}")
        props = {k: v for k, v in raw.items() if k not in ("id", "component")}
        if kind == "Text" and props.get("variant") not in (None, *TEXT_VARIANTS):
            raise ValueError(f"{raw['id']}: variant must be one of "
                             f"{sorted(TEXT_VARIANTS)}")
        for key, value in props.items():
            if key == "children":
                if not (isinstance(value, list)
                        and all(isinstance(c, str) for c in value)):
                    raise ValueError(f"{raw['id']}: children are part ids")
            elif isinstance(value, (dict, list)):
                raise ValueError(f"{raw['id']}: {key} must be a plain value")
            elif isinstance(value, str) and len(value) > DRAW_MAX_TEXT:
                raise ValueError(f"{raw['id']}: {key} is longer than "
                                 f"{DRAW_MAX_TEXT} characters")
        built.append(component(raw["id"], kind, **props))
    messages = surface(DRAW_SURFACE, built, {})
    check(messages)
    return messages


def activity(surface_id: str, messages: list[dict]) -> dict:
    """A surface as an AG-UI activity: `{id, type, content}`."""
    return {"id": surface_id, "type": ACTIVITY_TYPE,
            "content": {"messages": messages}}


# ------------------------------------------------------------------ surfaces


def proposal_form(offer: dict, translate) -> list[dict]:
    """The edit fields under a proposal card: its symbol and its tool's values.

    Only the fields — the card's Confirm and Cancel are the drawer's own, and
    they send this surface's `/form` back as the answer to the interrupt
    (`tools.args_from_form` turns it back into the tool's arguments).
    """
    from stocks.chat import tools

    act = tools.Action(str(offer["kind"]), str(offer["ticker"]),
                       dict(offer.get("args") or {}))
    sid = f"form_{offer['id']}"
    names = ("ticker", *tools.form_names(act))
    fields = [
        component(
            f"f_{name}", "CheckBox",
            label=translate(f"chat.action_field_{name}"),
            value=path(f"/form/{name}"),
        ) if name in tools.CHECK_FIELDS else component(
            f"f_{name}", "TextField",
            label=translate(f"chat.action_field_{name}"),
            value=path(f"/form/{name}"),
            variant="number" if name in tools.NUMERIC_FIELDS else "shortText",
        )
        for name in names
    ]
    root = component("root", "Row", children=[f["id"] for f in fields],
                     align="end")
    return surface(sid, [root, *fields], {"form": tools.form_of(act)})


def report_form(offer: dict, translate) -> list[dict]:
    """The edit field under a report to the team (`chat/support.py`): its
    words, which are all that is sent."""
    field = component("f_report", "TextField",
                      label=translate("chat.team_field"),
                      value=path("/form/report"), variant="longText")
    root = component("root", "Column", children=["f_report"])
    text = str((offer.get("args") or {}).get("text") or "")
    return surface(f"form_{offer['id']}", [root, field], {"form": {"report": text}})


def trade_form(offer: dict, translate) -> list[dict]:
    """The figures a reported trade is missing, as a form under its card.

    Preset with what the reader already said ("he vendido S a 26,51 el
    viernes": a sale, the price, the day), so only the gap is typed. The
    card's own Review sends `/trade` back (`tools.trade_args` reads it), and
    the card turns into the planned trade to confirm (`engine._fill`).
    """
    from stocks.chat import tools

    fill = (offer.get("book") or {}).get("fill") or {}
    sid = f"form_{offer['id']}"
    trade = str(fill.get("trade") or "")
    # Unsaid, the side starts blank rather than on "buy": a guess the reader
    # does not notice is a sale booked as a purchase.
    blank = [] if trade else [{"label": "—", "value": ""}]
    side = component(
        "f_trade", "ChoicePicker",
        label=translate("chat.action_field_trade"),
        options=blank + [{"label": translate(f"import.action_{t}"), "value": t}
                         for t in tools.TRADE_SIDES],
        value=path("/form/trade"), variant="mutuallyExclusive")
    currency = str(fill.get("currency") or "")
    # A fund is held in units ("participaciones"), a coin in an amount.
    unit = fill.get("unit") if fill.get("unit") in ("fund", "coin") else "share"
    # And a fund is as often bought by the sum, as is anything the reader told
    # by its sum ("200 euros de Sterling"): either one fills the form, the
    # units then being the sum at the NAV (`tools.trade_args`).
    amount = [component("f_amount", "TextField",
                        label=translate("chat.action_field_amount",
                                        currency=currency),
                        value=path("/form/amount"), variant="number")
              ] if unit == "fund" or fill.get("amount") else []
    figures = [
        *amount,
        component("f_quantity", "TextField",
                  label=translate(f"chat.action_field_quantity_{unit}"),
                  value=path("/form/quantity"), variant="number"),
        component("f_price", "TextField",
                  label=translate("chat.action_field_price_fund" if unit == "fund"
                                  else "chat.action_field_price", currency=currency),
                  value=path("/form/price"), variant="number"),
        component("f_date", "DateTimeInput",
                  label=translate("chat.action_field_date"),
                  value=path("/form/date")),
    ]
    row = component("f_row", "Row",
                    children=["f_trade", *[f["id"] for f in figures]],
                    align="end")
    # How the position stands after the trade, as it is typed: the parcels
    # come from the book (`book._lots`), the arithmetic runs in the drawer.
    impact = component(
        "f_impact", "TradeImpact",
        trade=path("/form/trade"), quantity=path("/form/quantity"),
        amount=path("/form/amount"),
        price=path("/form/price"), lots=path("/position/lots"),
        currency=currency,
        labels={
            "held": translate("chat.book_metric_held"),
            "gain": translate("chat.book_metric_gain"),
            "avg": translate("chat.book_metric_avg"),
            "over": translate("chat.book_metric_over", held="{held}"),
        })
    root = component("root", "Column", children=["f_row", "f_impact"])
    data = {
        "form": {
            "trade": trade,
            "quantity": _figure(fill.get("quantity")),
            **({"amount": _figure(fill.get("amount"))} if amount else {}),
            "price": _figure(fill.get("price")),
            "date": str(fill.get("date") or ""),
        },
        "position": {"lots": list(fill.get("lots") or [])},
    }
    return surface(sid, [root, row, side, *figures, impact], data)


def _figure(value) -> str:
    return format(value, ".12g") if isinstance(value, (int, float)) else ""


def column_mapping(mapping: dict, columns: list[str], translate) -> list[dict]:
    """How an unrecognised export's columns were read, and the way to fix it.

    One picker per ledger field over the file's own columns (header and a
    sample value, so "Column 4 — 12,50" is recognisable), preset to what the
    mapper chose. "Read again" sends the whole mapping back, and the file is
    re-read with it in Python — no model call, so the second read cannot
    disagree with the first about anything the reader did not change.
    """
    from stocks.portfolio import llm_map

    sid = "import_mapping"
    options = [{"label": translate("chat.import_col_none"), "value": ""}] + [
        {"label": label, "value": str(i)} for i, label in enumerate(columns)
    ]
    pickers = [
        component(
            f"c_{field}", "ChoicePicker",
            label=translate(f"chat.import_col_{field}"),
            options=options,
            value=path(f"/mapping/columns/{field}"),
            variant="mutuallyExclusive",
        )
        for field in llm_map.FIELDS
    ]
    intro = component("intro", "Text", text=translate("chat.import_col_intro"),
                      variant="caption")
    again = component("again", "Button", text=translate("chat.import_col_again"),
                      variant="primary",
                      action=event("remap", mapping=path("/mapping")))
    root = component("root", "Column",
                     children=["intro", *[p["id"] for p in pickers], "again"])
    cols = mapping.get("columns") or {}
    data = {"mapping": {
        **mapping,
        "columns": {f: ("" if cols.get(f) is None else str(cols[f]))
                    for f in llm_map.FIELDS},
    }}
    return surface(sid, [root, intro, *pickers, again], data)


def ledger_diff(offer: dict, translate) -> list[dict]:
    """What a ledger proposal would change, as figures under its card.

    Read-only: a book edit is committed exactly as planned (`chat/book.py`),
    so there is no form — only the positions, the shares held and the gain
    per tax year before and after. The same facts are lines in the turn's
    text for a reader without the drawer.
    """
    figures = (offer.get("book") or {}).get("impact") or {}
    sid = f"diff_{offer['id']}"
    metrics: list[dict] = []
    before, after = (figures.get("positions") or [0, 0])[:2]
    if before != after:
        metrics.append(component(
            "m_positions", "Metric",
            label=translate("chat.book_metric_positions"),
            value=f"{before} → {after}", tone="flat"))
    for i, held in enumerate(figures.get("held") or []):
        metrics.append(component(
            f"m_held_{i}", "Metric", label=str(held["ticker"]),
            value=f"{format(held['before'], '.10g')} → "
                  f"{format(held['after'], '.10g')}",
            tone="flat"))
    for year, per in sorted((figures.get("realized") or {}).items()):
        for currency, delta in sorted(per.items()):
            metrics.append(component(
                f"m_gain_{year}_{currency}", "Metric",
                label=translate("chat.book_metric_realized", year=year),
                value=f"{delta:+,.2f} {currency}",
                tone="up" if delta > 0 else "down"))
    if not metrics:
        metrics.append(component(
            "m_same", "Metric", label=translate("chat.book_metric_unchanged"),
            value=translate("chat.book_metric_same"), tone="flat"))
    root = component("root", "Row", children=[m["id"] for m in metrics])
    return surface(sid, [root, *metrics], {})
