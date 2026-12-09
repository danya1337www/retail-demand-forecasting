import numpy as np
import pandas as pd

from autozakaz.evaluate import paired_profit, replay


def test_balance_and_deterministic_bootstrap():
    order = np.array([2, 8, 4])
    demand = np.array([3, 5, 4])
    sold, waste, short = replay(order, demand)
    np.testing.assert_array_equal(order, sold + waste)
    np.testing.assert_array_equal(demand, sold + short)
    dates = pd.date_range("2024-01-01", periods=3)
    args = (order, order + 2, demand, dates, 0.30)
    assert paired_profit(*args) == paired_profit(*args)
