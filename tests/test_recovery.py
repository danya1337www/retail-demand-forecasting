import numpy as np
import pandas as pd

from autozakaz.recovery import recover


def test_stockout_recovery_and_artificial_censoring():
    dates = pd.date_range("2024-01-01", periods=7)
    intact = np.ones(24)
    mask = np.array([0] * 18 + [1] * 6)
    daily = pd.DataFrame({
        "store": 1, "sku": 2, "category_group": 3, "date": dates,
        "sold": [24] * 6 + [18], "hours_sale": [intact] * 6 + [intact * (1 - mask)],
        "hours_stock_status": [np.zeros(24)] * 6 + [mask],
    })
    restored, check = recover(daily, dates[5])
    np.testing.assert_allclose(restored, 24)
    assert check["recovered"]["mape"] < check["uncorrected"]["mape"]
