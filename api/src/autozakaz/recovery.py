import numpy as np
import pandas as pd

from .config import KEY


def recover(daily, profile_before=None, *, score_mask=None):
    if "hours_sale" not in daily:
        unavailable = {"mape": None, "wape": None, "bias": None}
        return daily.sold.to_numpy(dtype=float), {
            "rows": 0, "uncorrected": unavailable, "recovered": unavailable,
        }
    hours = np.stack(daily.hours_sale)
    stockout = np.stack(daily.hours_stock_status).astype(bool)
    complete = ~stockout.any(axis=1)
    fit = complete.copy()
    if profile_before is not None:
        fit &= daily.date.lt(profile_before).to_numpy()
    dimensions = [*KEY, "category_group"]
    amounts = pd.DataFrame(hours[fit], index=daily.index[fit]).join(daily[dimensions])
    hour_columns = list(range(24))
    pair = amounts.groupby(KEY)[hour_columns].sum()
    has_profile = amounts.groupby(KEY).size().ge(5) & pair.sum(axis=1).gt(0)
    pair = pair.loc[has_profile]
    category = amounts.groupby("category_group")[hour_columns].sum()
    profile = pair.reindex(pd.MultiIndex.from_frame(daily[KEY])).to_numpy()
    backup = category.reindex(daily.category_group).to_numpy()
    profile = np.where(np.isnan(profile), backup, profile)
    total = np.nansum(profile, axis=1, keepdims=True)
    np.divide(profile, total, out=profile, where=total > 0)
    profile[total[:, 0] == 0] = 1 / 24

    sold = daily.sold.to_numpy(dtype=float)
    coverage = (profile * ~stockout).sum(axis=1)
    available_sales = (hours * ~stockout).sum(axis=1)
    recovered = sold.copy()
    partial = ~complete & (coverage > 0)
    recovered[partial] = np.clip(
        available_sales[partial] / coverage[partial], sold[partial], 3 * sold[partial],
    )
    keys = daily[KEY].assign(weekday=daily.date.dt.day_of_week)
    medians = daily.loc[fit, ["sold"]].join(keys).groupby([*KEY, "weekday"]).sold.median()
    fully_censored = ~complete & ~partial
    fallback = medians.reindex(pd.MultiIndex.from_frame(keys.loc[fully_censored])).to_numpy()
    recovered[fully_censored] = np.fmax(sold[fully_censored], fallback)

    check = complete & ~fit if profile_before is not None else complete
    check &= sold > 0
    if score_mask is not None:
        check &= score_mask
    masked_sales = hours[check, :18].sum(axis=1)
    mask_coverage = profile[check, :18].sum(axis=1)
    corrected = np.divide(masked_sales, mask_coverage, out=masked_sales.copy(), where=mask_coverage > 0)
    corrected = np.clip(corrected, masked_sales, 3 * masked_sales)
    actual = hours[check].sum(axis=1)
    positive = actual > 0
    def score(prediction):
        if not positive.any():
            return {"mape": None, "wape": None, "bias": None}
        error = prediction[positive] - actual[positive]
        return {
            "mape": float(np.mean(np.abs(error) / actual[positive])),
            "wape": float(np.abs(error).sum() / actual[positive].sum()),
            "bias": float(error.sum() / actual[positive].sum()),
        }

    return recovered, {
        "rows": int(positive.sum()), "uncorrected": score(masked_sales), "recovered": score(corrected),
    }
