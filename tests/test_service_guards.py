from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd

from autozakaz.config import CATEGORICAL, FEATURES, PROMO, WEATHER
from autozakaz.features import local_as_of
from autozakaz.models import Quantiles
from autozakaz.service import AutoOrder, Journal


class AllFeaturesModel:
    def feature_name(self):
        return list(FEATURES)

    def predict(self, features, pred_contrib=False, num_threads=1):
        if pred_contrib:
            return np.zeros((len(features), len(FEATURES) + 1))
        return features.lag_7.fillna(0).to_numpy()


def daily_frame():
    dates = pd.date_range("2024-01-01", "2024-02-20")
    records = []
    for sku, category_group in ((1, 2), (2, 1)):
        for day in dates:
            records.append({
                **dict.fromkeys(CATEGORICAL, 1),
                "store": 1, "sku": sku, "category_group": category_group,
                "date": day, "sold": 4.0, "stockout_hours": 0.0, "stockout_flag": False,
                **dict.fromkeys(PROMO, 0), "discount": 1.0,
                "precpt": 0.5, "avg_temperature": 10.0, "avg_humidity": 60.0, "avg_wind_level": 2.0,
            })
    return pd.DataFrame(records)


def service_with_weather(tmp_path):
    release = SimpleNamespace(
        version="20240201", available_from=local_as_of(date(2024, 2, 1)),
        model=AllFeaturesModel(), quantiles=Quantiles(np.zeros(4), np.ones(5), {}, {}),
        alpha=0.7, weather=True, cost=0.30, outcome_profile_before="2024-02-01",
        demo_date="2024-02-12", test_wape=0.05,
    )
    return AutoOrder(daily_frame(), [release], Journal(tmp_path / "app.db"))


def test_weather_enabled_adds_weather_features_to_journal(tmp_path):
    service = service_with_weather(tmp_path)
    response = service.recommendation(1, date(2024, 2, 14), None)

    assert response.weather_enabled is True
    logged = service.journal.history(1, "2024-02-14")["recommendations_log"][0]
    assert set(logged["features"]) >= set(WEATHER)
    assert all(logged["features"][name] is not None for name in WEATHER)


def test_recommendation_items_are_ordered_by_category_group_then_sku(tmp_path):
    service = service_with_weather(tmp_path)
    response = service.recommendation(1, date(2024, 2, 14), None)

    assert [(item.category_group, item.sku) for item in response.items] == [(1, 2), (2, 1)]


def test_recent_catalog_excludes_stale_and_future_items_even_from_cache(tmp_path):
    service = service_with_weather(tmp_path)
    daily = daily_frame()
    stale = (daily.sku == 2) & daily.date.between("2024-01-12", "2024-02-13")
    daily.loc[daily.sku.eq(1), "sold"] = 0
    service.stores[1] = daily.loc[~stale]
    cached = service.recommendation(1, date(2024, 2, 14), None)
    assert {item.sku for item in cached.items} == {1, 2}

    service.recent_catalog = True
    for delivery in (date(2024, 2, 14), date(2024, 2, 15)):
        response = service.recommendation(1, delivery, None)
        assert [item.sku for item in response.items] == [1]
        assert response.items[0].recommended_qty == 0
