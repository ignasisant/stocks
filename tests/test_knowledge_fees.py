"""Where the reader sees what the broker charged.

Prod eval 2026-12-27: the assistant read the cost-basis document for "¿Dónde
veo cuánto me cobra el bróker en comisiones?", which spoke of commissions and
never of the Fees tab, and invented a column and a report line instead.
"""

from stocks.chat import toolbox


def test_the_cost_basis_document_points_to_the_fees_tab():
    text = toolbox._lookup_knowledge(
        {"doc": "cost-basis-and-currency",
         "query": "¿Dónde veo cuánto me cobra el bróker en comisiones?"},
        toolbox.Context())
    assert "Fees tab" in text
