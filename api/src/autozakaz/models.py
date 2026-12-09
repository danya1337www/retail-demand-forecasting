from dataclasses import dataclass
from datetime import datetime

import lightgbm as lgb
import numpy as np

from .config import ALPHAS, CATEGORICAL, FEATURES, SEED
from .features import baselines


def fit(train, train_y, valid, valid_y, columns=FEATURES, *, objective="poisson", num_leaves=31):
    categories = [column for column in CATEGORICAL if column in columns]
    training = lgb.Dataset(train[columns], label=train_y, categorical_feature=categories)
    validation = training.create_valid(valid[columns], label=valid_y)
    return lgb.train(
        {
            "objective": objective, "learning_rate": 0.08, "num_leaves": num_leaves,
            "min_data_in_leaf": 80, "verbosity": -1, "seed": SEED, "num_threads": 5,
            "deterministic": True, "force_col_wise": True, "max_bin": 127,
        },
        training, num_boost_round=180, valid_sets=[validation],
        callbacks=[lgb.early_stopping(15, verbose=False)],
    )


def predict(model, features, contributions=False):
    return model.predict(features[model.feature_name()], pred_contrib=contributions, num_threads=2)


def guarded(values, weekday, age):
    clipped = np.clip(np.asarray(values), 0.5 * weekday, 2 * weekday)
    return np.where((age >= 14) & (weekday > 0), clipped, weekday)


@dataclass
class Quantiles:
    edges: np.ndarray
    overall: np.ndarray
    groups: dict
    buckets: dict

    @classmethod
    def fit(cls, forecast, actual, group):
        forecast, actual, group = map(np.asarray, (forecast, actual, group))
        active = (forecast > 0) & np.isfinite(actual)
        if not active.any():
            return cls(np.zeros(4), np.ones(len(ALPHAS)), {}, {})
        edges = np.quantile(forecast[active], [0.2, 0.4, 0.6, 0.8])
        bucket = np.searchsorted(edges, forecast, side="right")
        ratio = np.divide(actual, forecast, out=np.zeros(len(forecast)), where=active)
        groups, buckets = {}, {}
        for category in np.unique(group):
            category_mask = active & (group == category)
            if category_mask.sum() >= 30:
                groups[category] = np.quantile(ratio[category_mask], ALPHAS)
            for index in range(len(edges) + 1):
                subset = category_mask & (bucket == index)
                if subset.sum() >= 30:
                    buckets[category, index] = np.quantile(ratio[subset], ALPHAS)
        return cls(edges, np.quantile(ratio[active], ALPHAS), groups, buckets)

    def at(self, forecast, group, alpha):
        bins = np.searchsorted(self.edges, forecast, side="right")
        result = np.empty(len(forecast), dtype=float)
        level = ALPHAS.index(alpha)
        for category in np.unique(group):
            matching_group = np.asarray(group) == category
            base = self.groups.get(category, self.overall)
            for index in range(len(self.edges) + 1):
                chosen = matching_group & (bins == index)
                ratio = self.buckets.get((category, index), base)[level]
                result[chosen] = np.asarray(forecast)[chosen] * ratio
        return result


@dataclass
class OrderCalibration:
    model: object
    multiplier: float


@dataclass
class Release:
    version: str
    available_from: datetime
    model: object
    quantiles: Quantiles
    alpha: float
    weather: bool
    cost: float
    test_wape: float | None
    outcome_profile_before: str
    demo_date: str
    order_calibration: OrderCalibration | None = None


def policy_quantiles(raw, features, quantiles):
    weekday, _ = baselines(features)
    age = features.age.to_numpy()
    base = guarded(raw, weekday, age)
    group = features.category_group.to_numpy()
    return {alpha: guarded(quantiles.at(base, group, alpha), weekday, age) for alpha in ALPHAS}


def order_quantities(values, weekday):
    return bounded_quantities(values, weekday, 0.5, 2)


def bounded_quantities(values, weekday, floor, ceiling):

    low = np.ceil(floor * weekday * 100 - 1e-8) / 100
    high = np.floor(ceiling * weekday * 100 + 1e-8) / 100
    rounded = np.round(values, 2)
    return np.where(low <= high, np.clip(rounded, low, high), weekday)


def calibrated_quantities(prediction, weekday, age, multiplier):
    order = bounded_quantities(prediction * multiplier, weekday, 0.25, 3)
    return np.where(age >= 14, order, weekday)
