import pandas as pd

from stocks.analysis import downside


def _closes(n=260, start=100.0, step=0.5):
    idx = pd.bdate_range("2025-01-01", periods=n)
    return pd.Series([start + step * (i % 20) - (i % 7) for i in range(n)], index=idx)


def test_read_has_var_and_distance_from_high():
    r = downside.read(_closes())
    assert r and r.var_pct is not None and r.var_pct < 0
    assert r.cvar_pct is not None and r.cvar_pct <= r.var_pct
    assert r.from_high_pct <= 0 and r.high >= r.price >= r.low


def test_short_series_has_no_var():
    r = downside.read(_closes(n=30))
    assert r and r.var_pct is None and r.cvar_pct is None


def test_loss_is_value_times_fall():
    assert downside.loss(1000.0, -20.0) == -200.0


def test_ladder_orders_nearest_first_and_places_rules():
    r = downside.Reading(price=100.0, high=120.0, low=80.0, from_high_pct=-16.7,
                         var_pct=-2.0, cvar_pct=-3.0)
    rules = [
        {"rule": "drawdown_high", "level": 33},  # 120 * .67 = 80.4
        {"rule": "below", "level": 95},
        {"rule": "below", "level": 130},  # already met: no step
        {"rule": "weight_above", "level": 20},  # no price: no step
        {"rule": "drawdown_cost", "level": 10},
    ]
    steps = downside.ladder(r, rules, avg_cost=90.0)
    drops = [s.drop_pct for s in steps]
    assert drops == sorted(drops, reverse=True)
    by = {(s.kind, s.rule): s for s in steps}
    assert round(by[("rule", "below")].price, 2) == 95.0
    assert round(by[("rule", "drawdown_high")].price, 2) == 80.4
    assert round(by[("rule", "drawdown_cost")].price, 2) == 81.0
    assert ("rule", "weight_above") not in by
    assert len([s for s in steps if s.rule == "below"]) == 1
    assert by[("low", None)].price == 80.0
