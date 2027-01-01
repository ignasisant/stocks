"""Which coin a harvested loss may move into (`analysis.crypto_swap`)."""

from datetime import date

import numpy as np
import pandas as pd

from stocks.analysis.crypto_swap import barred, rank
from stocks.portfolio import tax
from stocks.portfolio.positions import RealizedSale


def _close(returns) -> pd.Series:
    days = pd.date_range("2025-01-01", periods=len(returns))
    return pd.Series(100 * np.cumprod(1 + returns), index=days)


def test_the_closest_coin_comes_first_and_a_stranger_is_left_out():
    rng = np.random.default_rng(1)
    own, a, b, c = (rng.normal(0, 0.03, 400) for _ in range(4))
    closes = {"SOL": _close(own), "ETH": _close(own + 0.3 * a),
              "BTC": _close(own + 0.7 * b), "XRP": _close(c),
              "BNB": _close(own[:60])}
    assert [coin for coin, _ in rank("SOL", closes)] == ["ETH", "BTC"]
    assert rank("DOGE", closes) == []


def _sale(ticker, sold, proceeds):
    return RealizedSale(ticker, "2024-01-02", sold, 1, 1000, proceeds, "EUR")


def test_only_a_coin_sold_at_a_loss_with_its_window_open_is_barred():
    today = date(2027, 1, 1)
    sales = [_sale("ETH-EUR", "2026-06-01", 500),   # a loss, seven months ago
             _sale("BTC-EUR", "2025-06-01", 500),   # a loss, its year is over
             _sale("XRP-EUR", "2026-06-01", 1500),  # a gain
             _sale("MSFT", "2026-12-20", 500)]      # no coin
    assert barred(sales, tax.get("es"), today) == {"ETH"}
    assert barred(sales, tax.get("us"), today) == set()
