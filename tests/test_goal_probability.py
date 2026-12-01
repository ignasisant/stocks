"""The chance of reaching a goal comes off the paths that draw the fan.

One simulation, two readings: the percentile bands and the share of paths that
end at or above the goal. These pin that they agree, so the sentence beside
the chart can never contradict the chart.
"""

from __future__ import annotations

import numpy as np
import pytest

from stocks.analysis.portfolio import Sleeve, project_sleeves


def _fan(monthly=200.0, years=10):
    sleeve = Sleeve(key="stocks", value=20_000.0, growth=0.08, volatility=0.18, share=1.0)
    return project_sleeves([sleeve], monthly=monthly, years=years)


def _chance(finals, goal):
    return float((finals >= goal).mean())


def test_the_fans_own_quantiles_are_the_odds_of_reaching_them():
    fan, finals = _fan()
    for column, expected in (
        ("p10", 0.90),
        ("p25", 0.75),
        ("p50", 0.50),
        ("p75", 0.25),
        ("p90", 0.10),
    ):
        assert _chance(finals, fan[column].iloc[-1]) == pytest.approx(expected, abs=0.01)


def test_a_higher_goal_is_never_likelier():
    _, finals = _fan()
    goals = np.linspace(10_000, 400_000, 40)
    odds = [_chance(finals, g) for g in goals]
    assert odds == sorted(odds, reverse=True)
    assert odds[0] == 1.0 and odds[-1] < 0.05


def test_a_bigger_contribution_is_never_less_likely():
    goal = 150_000
    odds = [_chance(_fan(monthly=m)[1], goal) for m in (0, 100, 300, 600, 1200)]
    assert odds == sorted(odds)
    assert odds[0] < odds[-1]


def test_same_inputs_same_odds_on_every_reload():
    assert _chance(_fan()[1], 100_000) == _chance(_fan()[1], 100_000)
