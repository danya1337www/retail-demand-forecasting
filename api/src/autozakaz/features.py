from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from .config import CATEGORICAL, FEATURES, KEY, LEAD_DAYS, TIME_ZONE


def local_as_of(value: date | datetime) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=TIME_ZONE) if value.tzinfo is None else value.astimezone(TIME_ZONE)
    return datetime.combine(value, time(12), TIME_ZONE)


def order_cutoff(delivery: date) -> datetime:
    return local_as_of(delivery - timedelta(days=LEAD_DAYS))


def history_end(delivery: date, as_of: date | datetime) -> date:
    return min(order_cutoff(delivery), local_as_of(as_of)).date() - timedelta(days=1)


def feature_frame(daily, targets=None, as_of=None):
    daily = daily.sort_values([*KEY, "date"])
    if targets is None:
        targets = daily
    targets = targets.reset_index(drop=True)
    dates = targets.date
    end = dates - pd.Timedelta(days=LEAD_DAYS + 1)
    if as_of is not None:
        end = end.clip(upper=pd.Timestamp(local_as_of(as_of).date() - timedelta(days=1)))
    result = targets[CATEGORICAL].copy()
    result["weekday"] = dates.dt.day_of_week
    result["month"] = dates.dt.month

    indexed = daily.set_index([*KEY, "date"])
    first = daily.groupby(KEY).date.min().reindex(pd.MultiIndex.from_frame(targets[KEY]))
    result["age"] = (end - pd.Series(first.to_numpy())).dt.days.add(1).clip(lower=0).fillna(0)
    for lag in (7, 14, 28):
        previous = dates - pd.Timedelta(days=lag)
        index = pd.MultiIndex.from_arrays([targets.store, targets.sku, previous])
        result[f"lag_{lag}"] = indexed.sold.reindex(index).to_numpy()
        result.loc[previous.gt(end), f"lag_{lag}"] = np.nan
        if lag == 7:
            result["stockout_lag_7"] = indexed.stockout_flag.reindex(index).astype(float).to_numpy()
            result.loc[previous.gt(end), "stockout_lag_7"] = np.nan

    daily_values = daily.assign(observations=1, stockout_flag=daily.stockout_flag.astype(int))
    columns = ["sold", "stockout_flag", "stockout_hours", "observations"]
    sums = daily_values.groupby(KEY)[columns].cumsum().astype(float)
    sums[[*KEY, "date"]] = daily_values[[*KEY, "date"]]
    sums = sums.sort_values("date")

    def cumulative_at(at):
        query = targets[KEY].assign(date=at, row=targets.index).sort_values("date")
        values = pd.merge_asof(query, sums, on="date", by=KEY).sort_values("row")
        return values[columns].fillna(0).to_numpy()

    last = cumulative_at(end)
    for window in (7, 14):
        window_values = last - cumulative_at(end - pd.Timedelta(days=window))
        totals = window_values[:, 3]
        averages = np.divide(
            window_values[:, :3], totals[:, None],
            out=np.full((len(result), 3), np.nan), where=totals[:, None] > 0,
        )
        result[f"mean_{window}"] = averages[:, 0]
        if window == 14:
            result["stockout_rate_14"] = averages[:, 1]
            result["stockout_hours_14"] = averages[:, 2]

    for column in set(FEATURES) - set(result):
        result[column] = targets.get(column, np.nan)
    return result[FEATURES]


def baselines(features):
    weekday = features[["lag_7", "lag_14", "lag_28"]].median(axis=1)
    weekday = weekday.fillna(features.mean_7).fillna(0).to_numpy(dtype=float)
    last_week = features.lag_7.to_numpy(dtype=float)
    return weekday, np.nan_to_num(last_week, nan=0.0) * 1.10
