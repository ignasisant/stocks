"""An IBKR activity statement whose period saw nothing: said so, never guessed."""

from __future__ import annotations

import pytest

from stocks.api.routes.import_statement.upload import _unreadable
from stocks.portfolio import autodetect, ibkr, llm_map
from stocks.portfolio.statement import ParseResult
from stocks.web import tx_text

ES = (
    "Statement,Header,Nombre del campo,Valor del campo\n"
    "Statement,Data,Title,Informe de actividad\n"
    'Statement,Data,Period,"Diciembre 1, 2025"\n'
    'Statement,Data,WhenGenerated,"2026-12-25, 11:20:36 EST"\n'
    "Valor liquidativo,Header,Clase de activo,Total previo,Actual (total),Cambio\n"
    "Valor liquidativo,Data,Efectivo,0,0,0\n"
    "Valor liquidativo,Data,Acción,0,0,0\n"
    "Código,Header,Código,Significado\n"
    "Código,Data,A,Asignación\n"
)
EN = (
    "Statement,Header,Field Name,Field Value\n"
    "Statement,Data,Title,Activity Statement\n"
    'Statement,Data,Period,"January 1, 2025 - March 31, 2025"\n'
    "Net Asset Value,Header,Asset Class,Prior Total,Current Total,Change\n"
    "Net Asset Value,Data,Cash,0,0,0\n"
)


@pytest.fixture
def model(monkeypatch):
    """A model that finds five holdings in anything, and counts its calls."""
    calls = []

    def extract(*args, **kwargs):
        calls.append(args)
        return llm_map.Extraction(
            ParseResult(), kind=llm_map.KIND_POSITIONS,
            holdings=tuple({"row": n, "ticker": "CASH"} for n in range(5)),
        )

    monkeypatch.setattr(llm_map, "extract", extract)
    return calls


@pytest.mark.parametrize(("text", "day"), [(ES, "2025-12-01"), (EN, "")])
def test_an_empty_statement_says_so_and_no_holdings_are_made_up(model, text, day):
    found = autodetect.read("ibkr.csv", text.encode(), provider=object())
    assert (found.platform, found.holdings, model) == ("ibkr", (), [])
    (skip,) = found.result.skipped
    assert (skip["reason"], skip["date"]) == (ibkr.EMPTY, day)
    assert _unreadable(found) is None  # a preview with its reason, not a 422


@pytest.mark.parametrize("lang", ["en", "es", "it"])
def test_the_reason_is_told_in_the_readers_language(lang):
    assert tx_text.skip_reason(ibkr.EMPTY) == ("import.skip_ibkr_empty", True)
    assert "IBKR" in tx_text.skip_text(ibkr.EMPTY, lang)


@pytest.mark.parametrize("text", [
    # A trades section under headers this parser does not know.
    ES + "Operaciones,Header,Valor,Títulos\nOperaciones,Data,AAPL,10\n",
    # A language it does not read, where any section could be the trades.
    ES.replace("Informe de actividad", "Umsatzübersicht"),
])
def test_a_layout_it_cannot_read_still_goes_to_the_model(model, text):
    autodetect.read("ibkr.csv", text.encode(), provider=object())
    assert model
