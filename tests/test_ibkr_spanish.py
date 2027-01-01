"""A Spanish IBKR year statement, under the column names IBKR really prints.

The names come from statements published in other projects' test data; every
figure here is invented. "Precio trans." is the one that mattered: without it
all the trades were dropped and the dividends went in alone.
"""

from __future__ import annotations

import pytest

from stocks.portfolio import autodetect, ibkr

HEAD = (
    "Statement,Header,Nombre del campo,Valor del campo\n"
    "Statement,Data,Title,Resumen de actividad\n"
    'Statement,Data,Period,"Enero 1, 2024 - Diciembre 31, 2024"\n'
)
POSITIONS = (
    "Posiciones abiertas,Header,DataDiscriminator,Categoría de activo,Divisa,"
    "Símbolo,Cantidad,Mult.,Precio de coste,Base de coste,Precio de cierre,Valor,"
    "PyG no realizadas,Código\n"
    "Posiciones abiertas,Data,Summary,Acciones,EUR,SAP,20,1,100.15,2003,110,2200,197,\n"
)
TRADES = (
    "Operaciones,Header,DataDiscriminator,Categoría de activo,Divisa,{account}"
    "Símbolo,Fecha/Hora,Cantidad,Precio trans.,Precio de cier.,Productos,"
    "Tarifa/com.,Básico,PyG realizadas,MTM P/G,Código\n"
    'Operaciones,Data,Order,Acciones,EUR,{id}SAP,"2024-02-05, 10:15:00",30,100,'
    "101,-3000,-3,3003,0,30,O\n"
    'Operaciones,Data,Order,Acciones,EUR,{id}SAP,"2024-06-05, 10:15:00",-10,120,'
    "121,1200,-3,-1001,196,-10,C\n"
    "Operaciones,SubTotal,,Acciones,EUR,{id}SAP,,20,,,-1800,-6,2002,196,20,\n"
    "Operaciones,Header,DataDiscriminator,Categoría de activo,Divisa,{account}"
    "Símbolo,Fecha/Hora,Cantidad,Precio trans.,,Productos,Com. en EUR,,,MTM en EUR,"
    "Código\n"
    'Operaciones,Data,Order,Fórex,USD,{id}EUR.USD,"2024-03-05, 09:00:00","-1,000",'
    "1.1,,1100,-2,,,0.5,\n"
)
DIVIDENDS = (
    "Dividendos,Header,Divisa,Fecha,Descripción,Cantidad\n"
    "Dividendos,Data,EUR,2024-05-20,SAP(DE0007164600) Dividendo en efectivo EUR "
    "2.00 por acción (Dividendo ordinario),60\n"
    "Dividendos,Data,EUR,2024-11-20,SAP(DE0007164600) Dividendo en efectivo EUR "
    "0.50 por acción (Retorno del capital),10\n"
    "Dividendos,Data,Total,,,70\n"
    "Retención de impuestos,Header,Divisa,Fecha,Descripción,Cantidad,Código\n"
    "Retención de impuestos,Data,EUR,2024-05-20,SAP(DE0007164600) Dividendo en "
    "efectivo EUR 2.00 por acción - DE Impuestos,-15,\n"
)
INSTRUMENTS = (
    "Información de instrumento financiero,Header,Categoría de activo,Símbolo,"
    "Descripción,Conid,Id. de seguridad,Underlying,Merc. de cotización,"
    "Multiplicador,Tipo,Código\n"
    "Información de instrumento financiero,Data,Acciones,SAP,SAP SE,1,"
    "DE0007164600,SAP,IBIS,1,COMMON,\n"
)


def _rows(text: str) -> list[tuple]:
    return [
        (t.date, t.ticker, t.action, t.quantity, t.price, t.currency, t.fee)
        for t in ibkr.parse_csv(text).transactions
    ]


@pytest.mark.parametrize("ids", [
    {"account": "", "id": ""}, {"account": "Cuenta,", "id": "U0000000,"},
])
def test_a_year_statement_books_its_trades_and_not_only_its_dividends(ids):
    text = HEAD + POSITIONS + TRADES.format(**ids) + DIVIDENDS + INSTRUMENTS
    assert _rows(text) == [
        ("2024-02-05", "SAP.DE", "buy", 30, 100, "EUR", 3),
        ("2024-06-05", "SAP.DE", "sell", 10, 120, "EUR", 3),
        ("2024-05-20", "SAP.DE", "dividend", 0, 60, "EUR", 15),
        ("2024-11-20", "SAP.DE", "capital", 0, 10, "EUR", 0),
    ]
    assert [s["type"] for s in ibkr.parse_csv(text).skipped] == [
        "Fórex", "withholding tax", "open positions",
    ]


def test_the_trades_win_over_the_holdings_they_left():
    """With no dividend either, the holdings used to go in as if bought."""
    text = HEAD + POSITIONS + TRADES.format(account="", id="")
    assert [r[2] for r in _rows(text)] == ["buy", "sell"]


@pytest.mark.parametrize("beside", [DIVIDENDS, POSITIONS])
def test_trades_it_cannot_read_never_leave_half_a_book(beside):
    trades = TRADES.format(account="", id="").replace("Precio trans.", "Otra cosa")
    result = ibkr.parse_csv(HEAD + beside + trades)
    assert result.transactions == []
    assert "not an IBKR activity statement" in result.skipped[0]["reason"]
    assert not result.final  # the model may still read it
    found = autodetect.read("ibkr.csv", (HEAD + beside + trades).encode())
    assert found.result.transactions == []


@pytest.mark.parametrize("words", ["Desdoblamiento 4 para 1", "Split 4 para 1"])
def test_a_split_told_in_spanish_is_a_split(words):
    text = HEAD + TRADES.format(account="", id="") + (
        "Acciones corporativas,Header,Categoría de activo,Divisa,Fecha del informe,"
        "Fecha/Hora,Descripción,Cantidad,Productos,Valor,PyG realizadas,Código\n"
        'Acciones corporativas,Data,Acciones,EUR,2024-08-02,"2024-08-01, 20:25:00",'
        f'"SAP(DE0007164600) {words} (SAP, SAP SE, DE0007164600)",60,0,0,0,\n'
    )
    (split,) = [s for s in ibkr.parse_csv(text).skipped if s["type"] == "stock split"]
    assert (split["ticker"], split["quantity"]) == ("SAP", 60)


def test_a_transfer_is_listed_with_its_shares():
    text = HEAD + TRADES.format(account="", id="") + (
        "Transferencias,Header,Categoría de activo,Divisa,Símbolo,Fecha,Tipo,"
        "Dirección,Cant.,Transferir precio,Valor de mercado,Código\n"
        "Transferencias,Data,Acciones,EUR,SAP,2024-01-12,Inter-Compañía,En,8,--,800,\n"
    )
    (row,) = [s for s in ibkr.parse_csv(text).skipped if s["type"] == "transfer"]
    assert row["quantity"] == 8


@pytest.mark.parametrize(("printed", "venue", "listed"), [
    ("3328.T", "TSEJ", "3328.T"), ("285A.T", "TSEJ", "285A.T"),
    ("7203", "TSEJ", "7203.T"), ("ABC", "VENTURE", "ABC.V"),
])
def test_a_listing_is_spelled_as_yahoo_spells_it(printed, venue, listed):
    text = (HEAD + TRADES.format(account="", id="") + INSTRUMENTS).replace(
        ",SAP,", f",{printed},").replace("IBIS", venue)
    assert {r[1] for r in _rows(text)} == {listed}


@pytest.mark.parametrize("title", ["Resumen de actividad", "Extracto de actividad"])
def test_an_empty_statement_is_said_to_be_empty(title):
    (skip,) = ibkr.parse_csv(HEAD.replace("Resumen de actividad", title)).skipped
    assert skip["reason"] == ibkr.EMPTY
