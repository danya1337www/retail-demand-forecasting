from datetime import date

import pandas as pd

from autozakaz.config import CATEGORICAL
from autozakaz.features import feature_frame


def test_calendar_window_excludes_cutoff_day_and_missing_lags():
    daily = pd.DataFrame({
        **dict.fromkeys(CATEGORICAL, 1), "date": pd.to_datetime(["2024-01-01", "2024-01-06", "2024-01-07"]),
        "sold": [1.0, 3.0, 50.0], "stockout_flag": [False, True, True], "stockout_hours": [0, 2, 9],
    })
    target = daily.tail(1).assign(date=pd.Timestamp("2024-01-10"))
    row = feature_frame(daily, target, as_of=date(2024, 1, 7)).iloc[0]
    assert row.mean_7 == 2.0
    assert row.stockout_hours_14 == 1.0
    assert pd.isna(row.lag_7)


def test_training_history_window_preserves_validation_dates():
    from autozakaz.cli import splits

    start = pd.Timestamp("2025-07-07")
    daily = pd.DataFrame({"date": pd.date_range(end=start, periods=500)})
    _, original_valid, original_cutoff = splits(daily, start)
    training, valid, cutoff = splits(daily, start, history_days=365)

    assert cutoff == original_cutoff
    pd.testing.assert_series_equal(valid, original_valid)
    assert training.sum() == 365
    assert daily.loc[training, "date"].min() == cutoff - pd.Timedelta(days=365)
    assert daily.loc[training, "date"].max() == cutoff - pd.Timedelta(days=1)
