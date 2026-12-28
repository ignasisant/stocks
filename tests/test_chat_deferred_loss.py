"""When a loss the two-month rule defers comes back.

Prod eval 2026-12-27: asked about selling at a loss and buying back a week
later, the assistant said the loss could be used "once the two months pass".
It comes back when the repurchased shares are sold (`knowledge/tax-engine.md`),
and neither text it had read said so.
"""

import re

from stocks.chat import harvest, skills

BACK = re.compile(r"until the repurchased shares are themselves sold")


def test_the_harvest_block_says_when_a_deferred_loss_returns():
    found = harvest.Harvest(
        candidates=(harvest.Candidate("NOW", 3.0, -2311.0, 229.0, 0.0),),
        gains=1200.0, losses=0.0, tax=229.0, tax_all=0.0, carry=1111.0,
        offset=0.0, carry_years=4, currency="EUR", jurisdiction="es",
        year="2026", window="2m", clear="2027-02-28")
    block = found.line("es")
    assert BACK.search(block)
    assert "a repurchase is clear from 2027-02-28" in block


def test_the_spain_skill_says_when_a_deferred_loss_returns():
    body = next(s.body for s in skills.catalog() if s.id == "spain-tax")
    assert BACK.search(body)
