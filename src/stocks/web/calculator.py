"""The FIFO calculator: a public tool page beside the public guides.

"Calculadora FIFO acciones" is what people type in April with a list of buys
and one sale in front of them, and the guides explain FIFO but do not do the
sum. This page does it: paste operations, see which lot each sale consumed, the
gain in euros, the losses the two-month rule holds back, and the tax the
savings scale makes of the year's result.

No account and no request: the maths is `calculator.js`, run in the reader's
browser, so a statement never leaves it. The scale is the engine's own
(`portfolio.tax.es.SAVINGS_BRACKETS_BY_YEAR`), handed to the script as data so
the page and the app cannot drift apart. Delivery is the guides' (`web/guides`):
built from constants, cached, the script hashed into the page's own CSP.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from stocks.portfolio.tax.es import SAVINGS_BRACKETS_BY_YEAR
from stocks.web import guides
from stocks.web.markup import esc

SLUGS = guides.CALCULATOR_SLUGS

# Lessons whose reader is one click from doing the sum themselves.
TOOL_LESSONS = ("fifo", "two-month-rule", "revolut-tax-return",
                "trade-republic-tax-return", "ibkr-tax-return")

AS_OF = "2026-11-27"

_JS = (Path(__file__).with_name("calculator.js")).read_text(encoding="utf-8")

_EXAMPLE = (
    "2024-01-10;compra;ASML;10;650;1\n"
    "2024-03-15;compra;ASML;10;720;1\n"
    "2026-12-10;venta;ASML;12;610;1\n"
    "2026-12-20;compra;ASML;5;615;1\n"
)

_COPY: dict[str, dict[str, Any]] = {
    "es": {
        "title": "Calculadora FIFO de acciones para la renta",
        "desc": "Pega tus compras y ventas y calcula la ganancia por FIFO en euros, "
                "la regla de los dos meses y el IRPF estimado. Sin registro.",
        "h1": "Calculadora FIFO de acciones",
        "lede": "Pega tus operaciones y ve qué compra consume cada venta, la ganancia "
                "en euros y el impuesto estimado. Se calcula en tu navegador: no "
                "enviamos nada.",
        "label": "Tus operaciones, una por línea",
        "format": "Fecha; compra o venta; valor; cantidad; precio por acción; comisión "
                  "(opcional). Todo en euros. Fechas como 2026-12-10 o 10/12/2026.",
        "year": "Año de las ventas",
        "example": "Cargar ejemplo",
        "clear": "Borrar",
        "how_h": "Cómo calcula",
        "how": [
            "**FIFO.** Cada venta consume primero las acciones más antiguas del mismo "
            "valor, como exige el art. 37 de la ley del IRPF. El coste de cada compra "
            "incluye su comisión; el valor de cada venta la descuenta.",
            "**Regla de los dos meses.** Si vendes con pérdidas y compras el mismo valor "
            "en los dos meses anteriores o posteriores, esa pérdida no se puede aplicar "
            "todavía. La calculadora la aparta y te dice cuánto es.",
            "**Impuesto.** El resultado neto del año tributa en la base del ahorro con "
            "la escala de ese año: 19 % hasta 6.000 €, 21 % hasta 50.000 €, 23 % hasta "
            "200.000 €, 27 % hasta 300.000 € y 30 % por encima desde 2025.",
        ],
        "limits_h": "Lo que no hace",
        "limits": [
            "Todo en euros. Si operas en dólares, pasa cada operación a euros con el "
            "cambio de su fecha antes de pegarla.",
            "No cuenta los dividendos, las pérdidas de años anteriores ni el límite del "
            "25 % de compensación con dividendos.",
            "Una compra que desbloquea una pérdida al venderla después no se modela: "
            "la pérdida sigue apartada. Es una estimación para preparar la renta, no "
            "asesoramiento fiscal.",
        ],
        "t": {
            "err_row": "Línea {n}: no entiendo «{text}».",
            "err_oversell": "{ticker}: la venta del {date} supera en {qty} acciones "
                            "lo que tenías. Falta alguna compra.",
            "no_sales": "No hay ventas en {year}.",
            "res_net": "Resultado neto de {year}",
            "res_deferred": "Pérdidas apartadas por la regla de los dos meses",
            "res_tax": "Impuesto estimado",
            "res_rate": "Tipo medio",
            "res_carry": "Pérdida a compensar en los 4 años siguientes",
            "note_deferred": "Esas pérdidas no se restan este año: se aplican cuando "
                             "vendas las acciones que compraste de nuevo.",
            "deferred_row": "Dos meses: {amount} apartados",
            "cols": ["Venta", "Valor", "Cant.", "Compra", "Coste", "Valor venta",
                     "Resultado"],
            "empty_h": "Aún no hay operaciones",
            "empty_p": "Pega una por línea o carga el ejemplo para ver cómo funciona.",
            "no_sales_p": "Cambia el año o añade una venta.",
            "card_title": "{ticker} · {qty} acc.",
            "card_dates": "Vendidas el {sale} · compradas el {bought}",
        },
        "reviewed": "Revisada",
        "local": "No sale de tu navegador",
        "result_h": "Resultado",
        "sales_h": "Venta a venta",
        "sales_p": "Qué compra consume cada venta, por FIFO",
        "cta_note": "¿Tienes decenas de operaciones o varios brókers?",
        "related": "Guías relacionadas",
        "home": "Calculadora FIFO",
    },
    "en": {
        "title": "FIFO share calculator for your Spanish tax return",
        "desc": "Paste your buys and sells to get the FIFO gain in euros, the "
                "two-month rule and the estimated Spanish income tax. No sign-up.",
        "h1": "FIFO share calculator",
        "lede": "Paste your trades and see which purchase each sale uses up, the "
                "gain in euros and the estimated tax. It runs in your browser: we "
                "send nothing.",
        "label": "Your trades, one per line",
        "format": "Date; buy or sell; security; quantity; price per share; fee "
                  "(optional). All in euros. Dates like 2026-12-10 or 10/12/2026.",
        "year": "Year of the sales",
        "example": "Load example",
        "clear": "Clear",
        "how_h": "How it works",
        "how": [
            "**FIFO.** Each sale uses up the oldest shares of the same security "
            "first, as article 37 of the Spanish income tax law requires. Each "
            "purchase's cost includes its fee; each sale's value is net of it.",
            "**Two-month rule.** If you sell at a loss and buy the same security in "
            "the two months before or after, that loss cannot be used yet. The "
            "calculator sets it aside and shows how much.",
            "**Tax.** The year's net result is taxed in the savings base on that "
            "year's scale: 19 % up to €6,000, 21 % up to €50,000, 23 % up to "
            "€200,000, 27 % up to €300,000 and 30 % above from 2025.",
        ],
        "limits_h": "What it does not do",
        "limits": [
            "Everything in euros. If you trade in dollars, convert each trade to "
            "euros at its own date's rate before pasting it.",
            "It leaves out dividends, losses from earlier years and the 25 % cap on "
            "offsetting against dividends.",
            "A loss held back by a later buy is not released when you sell that buy: "
            "it stays set aside. This is an estimate to prepare your return, not "
            "tax advice.",
        ],
        "t": {
            "err_row": "Line {n}: I do not understand “{text}”.",
            "err_oversell": "{ticker}: the sale on {date} is {qty} shares more than "
                            "you held. A purchase is missing.",
            "no_sales": "No sales in {year}.",
            "res_net": "Net result for {year}",
            "res_deferred": "Losses set aside by the two-month rule",
            "res_tax": "Estimated tax",
            "res_rate": "Average rate",
            "res_carry": "Loss to carry forward for the next 4 years",
            "note_deferred": "Those losses are not deducted this year: they apply "
                             "when you sell the shares you bought again.",
            "deferred_row": "Two months: {amount} set aside",
            "cols": ["Sale", "Security", "Qty", "Bought", "Cost", "Sale value",
                     "Result"],
            "empty_h": "No trades yet",
            "empty_p": "Paste one per line, or load the example to see how it works.",
            "no_sales_p": "Change the year or add a sale.",
            "card_title": "{ticker} · {qty} sh.",
            "card_dates": "Sold {sale} · bought {bought}",
        },
        "reviewed": "Reviewed",
        "local": "Never leaves your browser",
        "result_h": "Result",
        "sales_h": "Sale by sale",
        "sales_p": "Which purchase each sale uses up, by FIFO",
        "cta_note": "Dozens of trades or several brokers?",
        "related": "Related guides",
        "home": "FIFO calculator",
    },
    "it": {
        "title": "Calcolatore FIFO per azioni e fisco spagnolo",
        "desc": "Incolla acquisti e vendite: plusvalenza FIFO in euro, regola dei "
                "due mesi e IRPF stimata. Senza registrazione.",
        "h1": "Calcolatore FIFO per azioni",
        "lede": "Incolla le tue operazioni e vedi quale acquisto consuma ogni "
                "vendita, la plusvalenza in euro e l'imposta stimata. Il calcolo "
                "avviene nel tuo browser: non inviamo nulla.",
        "label": "Le tue operazioni, una per riga",
        "format": "Data; acquisto o vendita; titolo; quantità; prezzo per azione; "
                  "commissione (facoltativa). Tutto in euro. Date come 2026-12-10 "
                  "o 10/12/2026.",
        "year": "Anno delle vendite",
        "example": "Carica esempio",
        "clear": "Cancella",
        "how_h": "Come calcola",
        "how": [
            "**FIFO.** Ogni vendita consuma prima le azioni più vecchie dello "
            "stesso titolo, come richiede l'art. 37 della legge IRPF. Il costo di "
            "ogni acquisto include la commissione; il valore di ogni vendita la "
            "detrae.",
            "**Regola dei due mesi.** Se vendi in perdita e riacquisti lo stesso "
            "titolo nei due mesi prima o dopo, quella perdita non è ancora "
            "utilizzabile. Il calcolatore la mette da parte e ti dice quanto è.",
            "**Imposta.** Il risultato netto dell'anno è tassato nella base del "
            "risparmio con la scala di quell'anno: 19 % fino a 6.000 €, 21 % fino a "
            "50.000 €, 23 % fino a 200.000 €, 27 % fino a 300.000 € e 30 % oltre dal "
            "2025.",
        ],
        "limits_h": "Cosa non fa",
        "limits": [
            "Tutto in euro. Se operi in dollari, converti ogni operazione in euro "
            "al cambio della sua data prima di incollarla.",
            "Non conta i dividendi, le perdite degli anni precedenti né il limite "
            "del 25 % di compensazione con i dividendi.",
            "Una perdita trattenuta da un riacquisto non si libera quando vendi "
            "quel riacquisto: resta da parte. È una stima per preparare la "
            "dichiarazione, non consulenza fiscale.",
        ],
        "t": {
            "err_row": "Riga {n}: non capisco «{text}».",
            "err_oversell": "{ticker}: la vendita del {date} supera di {qty} azioni "
                            "quelle che avevi. Manca un acquisto.",
            "no_sales": "Nessuna vendita nel {year}.",
            "res_net": "Risultato netto del {year}",
            "res_deferred": "Perdite messe da parte dalla regola dei due mesi",
            "res_tax": "Imposta stimata",
            "res_rate": "Aliquota media",
            "res_carry": "Perdita da compensare nei 4 anni successivi",
            "note_deferred": "Queste perdite non si sottraggono quest'anno: si "
                             "applicano quando vendi le azioni riacquistate.",
            "deferred_row": "Due mesi: {amount} da parte",
            "cols": ["Vendita", "Titolo", "Quant.", "Acquisto", "Costo",
                     "Valore vendita", "Risultato"],
            "empty_h": "Ancora nessuna operazione",
            "empty_p": "Incollane una per riga o carica l'esempio per vedere come "
                       "funziona.",
            "no_sales_p": "Cambia anno o aggiungi una vendita.",
            "card_title": "{ticker} · {qty} az.",
            "card_dates": "Vendute il {sale} · acquistate il {bought}",
        },
        "reviewed": "Rivisto",
        "local": "Non lascia il tuo browser",
        "result_h": "Risultato",
        "sales_h": "Vendita per vendita",
        "sales_p": "Quale acquisto consuma ogni vendita, con FIFO",
        "cta_note": "Decine di operazioni o più broker?",
        "related": "Guide correlate",
        "home": "Calcolatore FIFO",
    },
}

_ICON_LOAD = (
    '<svg viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M4 6h16M4 12h10M4 18h7"/></svg>'
)
_ICON_LOCK = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14"'
    ' height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>'
)

# The tool inside the guides' brand (`guides._INDEX_CSS`, `_LESSON_CSS`): input
# and result side by side where there is room, the result following the reader
# down the input; each sale as a table, or as cards on a phone.
_CSS = """
:root { --down: #FFD2CB; --down-fill: #8C1F00; --down-band: rgba(204,64,47,.22);
  --warn: #F4C600; --warn-edge: #6B5C00; --warn-wash: rgba(61,48,0,.35); }
.calc-page { padding-block: 40px 56px; }
.calc-page .l-head { padding-bottom: 24px; }
/* the dot sits in the gap and is clipped when the date wraps: no line ends on it */
.calc-page .l-meta { gap: 4px 20px; overflow: hidden; }
.calc-page .l-meta .dot::before { content: "·" / ""; display: inline-block; width: 20px;
  margin-left: -20px; text-align: center; }
.calc-tool { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px;
  align-items: start; }
.calc-in, .calc-res { display: flex; flex-direction: column; gap: 12px; min-width: 0;
  padding: 20px; border-radius: 16px; border: 1px solid var(--border);
  background: var(--raised); }
.calc-in label { font-weight: 600; }
.calc-hint { color: var(--muted); font-size: 0.8125rem; line-height: 1.45;
  max-width: 70ch; }
.calc-in textarea { box-sizing: border-box; width: 100%; min-height: 220px; margin: 0;
  resize: vertical; padding: 12px 14px; border-radius: 12px;
  border: 1px solid var(--border-2); background: var(--page); color: var(--text);
  font: 0.8125rem/1.7 var(--f-mono); tab-size: 4; outline: 0;
  white-space: pre; overflow-wrap: normal; overflow-x: auto; }
.calc-in textarea:focus-visible { border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(169,142,247,.25); }
.calc-acts { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.calc-btn { display: inline-flex; align-items: center; gap: 6px; height: 36px;
  padding: 0 14px; border-radius: 999px; border: 1px solid var(--border-2);
  background: transparent; color: var(--text); font: 600 0.8125rem/1 var(--f-body);
  cursor: pointer; }
.calc-btn svg { width: 15px; height: 15px; }
.calc-btn.q { border-color: transparent; color: var(--text-2); }
.calc-btn:active { transform: scale(0.97); transition: transform 100ms ease-out; }
@media (prefers-reduced-motion: reduce) { .calc-btn:active { transform: none; } }
.calc-btn:focus-visible, .calc-res select:focus-visible {
  outline: 2px solid var(--accent); outline-offset: 2px; }
.calc-local { margin-left: auto; display: inline-flex; align-items: center; gap: 6px;
  color: var(--muted); font-size: 0.75rem; }
.calc-local svg { width: 14px; height: 14px; color: var(--up); }
.calc-res { border-color: var(--accent-edge);
  background: linear-gradient(160deg, rgba(169,142,247,.12), rgba(169,142,247,0) 60%),
    var(--raised); }
.calc-res-h { display: flex; align-items: center; justify-content: space-between;
  gap: 10px; flex-wrap: wrap; }
.calc-res-h h2 { font-size: 1rem; font-weight: 600; }
.calc-year { display: inline-flex; align-items: center; gap: 8px; color: var(--muted);
  font-size: 0.8125rem; }
.calc-year[hidden] { display: none; }
.calc-res select { height: 34px; padding: 0 30px 0 12px; border-radius: 999px;
  border: 1px solid var(--border-2); background-color: var(--page); color: var(--text);
  font: 600 0.875rem var(--f-body); appearance: none; cursor: pointer;
  background-image: linear-gradient(45deg, transparent 50%, var(--muted) 50%),
    linear-gradient(135deg, var(--muted) 50%, transparent 50%);
  background-position: right 14px center, right 9px center;
  background-size: 5px 5px; background-repeat: no-repeat; }
.calc-big { display: flex; flex-direction: column; gap: 2px; padding-block: 4px 2px; }
.calc-big span { color: var(--text-2); font-size: 0.875rem; }
.calc-big b { font-family: var(--f-display); font-size: clamp(2.25rem, 4.4vw, 3rem);
  font-weight: 700; letter-spacing: -0.02em; line-height: 1.05;
  font-variant-numeric: tabular-nums; }
.calc-sum { display: grid; grid-template-columns: minmax(0, 1fr) auto; margin: 0;
  border-top: 1px solid var(--border); }
.calc-sum dt, .calc-sum dd { padding: 10px 0; border-bottom: 1px solid var(--border);
  font-size: 0.875rem; }
.calc-sum dt { color: var(--text-2); padding-right: 12px; }
.calc-sum dd { margin: 0; text-align: right; white-space: nowrap; color: var(--text);
  font-family: var(--f-mono); font-size: 0.8125rem; }
.calc-page .gain { color: var(--up); }
.calc-page .loss { color: var(--down); }
.calc-sum .held { color: var(--warn); }
.calc-note { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px;
  border-radius: 12px; border: 1px solid var(--warn-edge); background: var(--warn-wash);
  color: var(--text-2); font-size: 0.8125rem; line-height: 1.45; }
.calc-note::before { content: "!"; flex: none; box-sizing: border-box; width: 16px;
  height: 16px; margin-top: 1px; border-radius: 50%; border: 1.5px solid var(--warn);
  color: var(--warn); font: 700 11px/13px var(--f-body); text-align: center; }
.calc-err { list-style: none; margin: 0; padding: 10px 12px; display: grid; gap: 4px;
  border-radius: 12px; border: 1px solid var(--down-fill); background: var(--down-band);
  color: var(--down); font-size: 0.8125rem; overflow-wrap: anywhere; }
.calc-empty { color: var(--muted); font-size: 0.875rem; padding: 18px 0 6px; }
.calc-empty b { display: block; color: var(--text); font-weight: 600;
  margin-bottom: 4px; }
.calc-sales { display: flex; flex-direction: column; gap: 12px; padding-top: 28px; }
.calc-sales[hidden] { display: none; }
.calc-tbl { border-radius: 16px; border: 1px solid var(--border);
  background: var(--raised); overflow-x: auto; }
.calc-tbl table { width: 100%; border-collapse: collapse; font-size: 0.875rem; }
.calc-tbl th, .calc-tbl td { padding: 11px 14px; text-align: left; white-space: nowrap;
  border-bottom: 1px solid var(--border); }
.calc-tbl th { padding-block: 10px; color: var(--muted); font-weight: 600;
  font-size: 0.8125rem; }
.calc-tbl td { color: var(--text-2); }
.calc-tbl tbody tr:last-child td { border-bottom: 0; }
.calc-tbl .n { text-align: right; font-variant-numeric: tabular-nums; }
.calc-tbl td.n { font-family: var(--f-mono); font-size: 0.8125rem; }
.calc-tbl td.gain { color: var(--up); }
.calc-tbl td.loss { color: var(--down); }
.calc-tbl b { color: var(--text); font-weight: 600; }
.calc-tbl small { display: block; color: var(--warn); font: 0.75rem var(--f-body);
  white-space: normal; }
.calc-cards { display: none; list-style: none; margin: 0; padding: 0; gap: 10px; }
.calc-card { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 12px;
  padding: 14px; border-radius: 12px; border: 1px solid var(--border);
  background: var(--raised); }
.calc-card .t { font-weight: 600; }
.calc-card .g { font-family: var(--f-mono); font-size: 0.875rem; text-align: right; }
.calc-card .s { grid-column: 1 / -1; color: var(--muted); font-size: 0.8125rem; }
.calc-card dl { grid-column: 1 / -1; display: grid; grid-template-columns: 1fr 1fr;
  gap: 8px; margin: 6px 0 0; padding-top: 8px; border-top: 1px solid var(--border); }
.calc-card dt { color: var(--muted); font-size: 0.75rem; }
.calc-card dd { margin: 0; font-family: var(--f-mono); font-size: 0.8125rem; }
.calc-card .h { grid-column: 1 / -1; color: var(--warn); font-size: 0.8125rem; }
.calc-info { display: grid; grid-template-columns: minmax(0, 1fr); gap: 28px 48px;
  padding-top: 44px; }
.calc-info h2 { font-size: 1.25rem; font-weight: 700; margin-bottom: 12px; }
.calc-info ul { list-style: none; padding: 0; display: grid; gap: 12px; }
.calc-info li { position: relative; padding-left: 1.35em; max-width: 68ch;
  color: var(--text-2); font-size: 0.9375rem; line-height: 1.6; }
.calc-info li::before { content: ""; position: absolute; left: 0.3em; top: 0.62em;
  width: 6px; height: 6px; border-radius: 50%; background: var(--accent); }
.calc-info .off li::before { background: var(--muted); }
.calc-info strong { color: var(--text); font-weight: 600; }
.calc-page .cta { margin-top: 44px; }
.calc-page .cta p { max-width: 62ch; }
.calc-eye { font-family: var(--f-mono); font-size: 0.6875rem; letter-spacing: .06em;
  text-transform: uppercase; color: var(--accent); }
@media (min-width: 900px) {
  .calc-tool { grid-template-columns: minmax(0, 1.25fr) minmax(340px, 1fr);
    gap: 20px; }
  .calc-res { position: sticky; top: 76px; }
  .calc-info { grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr); } }
@media (max-width: 760px) { .calc-tbl { display: none; } .calc-cards { display: grid; } }
@media (max-width: 640px) {
  .calc-page { padding-block: 24px 32px; }
  .calc-in, .calc-res { padding: 16px; }
  .calc-in textarea { min-height: 180px; padding: 10px 12px; font-size: 0.75rem; }
  .calc-local { margin-left: 0; width: 100%; } }
@media (hover: hover) {
  .calc-btn:hover { border-color: var(--accent); }
  .calc-btn.q:hover { color: var(--text); border-color: var(--border-2); }
  .calc-tbl tbody tr:hover td { background: var(--card); } }
@media (pointer: coarse) {
  .calc-btn { height: 44px; }
  .calc-res select { min-height: 44px; }
  /* iOS zooms into any field under 16px on focus */
  .calc-in textarea, .calc-res select { font-size: 1rem; } }
"""


def path(lang: str) -> str:
    """The tool's public path in `lang`."""
    return f"{guides.PATHS[guides._lang(lang)]}{SLUGS[guides._lang(lang)]}"


def find(slug: str, lang: str) -> bool:
    """Whether `slug` is the calculator's in `lang`."""
    return SLUGS.get(guides._lang(lang)) == slug


def _alternates() -> dict[str, str]:
    out = {code: path(code) for code in guides.PATHS}
    return {**out, "x-default": out[guides.X_DEFAULT]}


def _scales() -> dict[str, list[list[float | None]]]:
    """The engine's savings scales as JSON: an open top bracket is null."""
    return {
        str(year): [[None if up == float("inf") else up, rate] for up, rate in rows]
        for year, rows in SAVINGS_BRACKETS_BY_YEAR.items()
    }


def _config(lang: str) -> str:
    # `<` escaped so the data block can never close itself early.
    return json.dumps(
        {"lang": lang, "t": _COPY[lang]["t"], "scales": _scales(),
         "example": _EXAMPLE},
        ensure_ascii=False,
    ).replace("<", "\\u003c")


def _list(items: list[str], cls: str = "") -> str:
    attr = f' class="{cls}"' if cls else ""
    return (f"<ul{attr}>"
            + "".join(f"<li>{guides._inline(i)}</li>" for i in items) + "</ul>")


def _main(lang: str, crumbs: str) -> str:
    c, base, ui = _COPY[lang], guides._UI[lang], guides._INDEX_UI[lang]
    recent_from = guides._recent_from()
    related = "".join(
        guides._card(x, lang, recent_from) for i in TOOL_LESSONS
        if (x := guides.learn.lesson(i, lang)) is not None
    )
    cols = c["t"]["cols"]
    head = "".join(
        f'<th scope="col" class="n">{esc(x)}</th>' if i in (2, 4, 5, 6)
        else f'<th scope="col">{esc(x)}</th>'
        for i, x in enumerate(cols)
    )
    return (
        '<div class="wrap calc-page"><header class="l-head">'
        f"{crumbs}<h1>{esc(c['h1'])}</h1>"
        f'<p class="lede">{esc(c["lede"])}</p>'
        f'<p class="l-meta"><span>{esc(ui["calc_tag"])}</span>'
        f'<span class="dot">{esc(c["reviewed"])} <time datetime="{AS_OF}">'
        f"{esc(guides._when(AS_OF, lang))}</time></span></p></header>"
        '<section class="calc-tool">'
        '<div class="calc-in">'
        f'<label for="calc-input">{esc(c["label"])}</label>'
        f'<p class="calc-hint" id="calc-hint">{esc(c["format"])}</p>'
        '<textarea id="calc-input" aria-describedby="calc-hint" spellcheck="false"'
        ' autocomplete="off"></textarea>'
        '<div class="calc-acts">'
        f'<button type="button" class="calc-btn" id="calc-example">{_ICON_LOAD}'
        f'{esc(c["example"])}</button>'
        f'<button type="button" class="calc-btn q" id="calc-clear">{esc(c["clear"])}'
        "</button>"
        f'<span class="calc-local">{_ICON_LOCK}{esc(c["local"])}</span></div></div>'
        '<div class="calc-res">'
        f'<div class="calc-res-h"><h2>{esc(c["result_h"])}</h2>'
        f'<label class="calc-year" id="calc-year-w" hidden>{esc(c["year"])}'
        '<select id="calc-year"></select></label></div>'
        '<div id="calc-out" aria-live="polite"></div></div></section>'
        '<section class="calc-sales" id="calc-sales" aria-labelledby="calc-sales-h"'
        " hidden>"
        f'<div class="group-h"><h2 id="calc-sales-h">{esc(c["sales_h"])}</h2>'
        f'<p>{esc(c["sales_p"])}</p></div>'
        f'<div class="calc-tbl"><table><thead><tr>{head}</tr></thead>'
        '<tbody id="calc-rows"></tbody></table></div>'
        '<ul class="calc-cards" id="calc-cards"></ul></section>'
        '<div class="calc-info">'
        f'<section><h2>{esc(c["how_h"])}</h2>{_list(c["how"])}</section>'
        f'<section><h2>{esc(c["limits_h"])}</h2>{_list(c["limits"], "off")}</section>'
        "</div>"
        '<aside class="cta">'
        f'<span class="calc-eye">{esc(c["cta_note"])}</span>'
        f"<h2>{esc(base['cta_title'])}</h2><p>{esc(base['cta_body'])}</p>"
        '<div class="row">'
        f'<a class="cta-btn" rel="nofollow"'
        f' href="{esc(guides._signin_href(lang, "tool-fifo"))}">'
        f'{guides._ICON_G}{esc(base["cta_signin"])}</a></div></aside></div>'
        '<section class="wrap l-more" aria-labelledby="more-h">'
        f'<div class="group-h"><h2 id="more-h">{esc(c["related"])}</h2></div>'
        f'<ul class="cards">{related}</ul>'
        f'<a class="all" href="{esc(guides.PATHS[lang])}">{esc(ui["all"])}'
        f"{guides._ICON_ARROW}</a></section>"
    )


@lru_cache(maxsize=8)
def page(lang: str, base_url: str) -> str:
    """The calculator's page in `lang`, in the guides' bar, faces and footer."""
    lang = guides._lang(lang)
    c = _COPY[lang]
    crumbs, crumbs_ld = guides._crumbs_for(lang, base_url, (c["home"], path(lang)))
    alternates = _alternates()
    app = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": c["h1"],
        "description": c["desc"],
        "inLanguage": lang,
        "applicationCategory": "FinanceApplication",
        "operatingSystem": "Any",
        "url": guides._abs(base_url, path(lang)),
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
        "publisher": {"@type": "Organization", "name": "MyBrainStock"},
    }
    return (
        guides._head(lang, base_url, title=c["title"], desc=c["desc"],
                     alternates=alternates, og_type="website", ld=[app, crumbs_ld])
        + f"<style>{guides._INDEX_CSS}{guides._LESSON_CSS}{_CSS}</style>"
        f"{guides._FONT_LINKS}"
        '</head><body class="gu">'
        f'{guides._index_bar(lang, alternates, src="tool-fifo", on="calculator")}'
        f"<main>{_main(lang, crumbs)}</main>"
        f"{guides._index_footer(lang, alternates)}"
        f'<script type="application/json" id="calc-cfg">{_config(lang)}</script>'
        f"<script>{_JS}</script></body></html>"
    )


def sitemap_pages() -> list[tuple[str, dict[str, str], str]]:
    alts = _alternates()
    return [(alts[lang], alts, AS_OF) for lang in guides.PATHS]
