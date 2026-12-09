import csv
import io
import sqlite3
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from autozakaz.cli import rows_available_at
from autozakaz.config import CATEGORICAL, FEATURES, WEATHER
from autozakaz.features import feature_frame, local_as_of, order_cutoff
from autozakaz.models import OrderCalibration, Quantiles
from autozakaz.schema import DecisionItem
from autozakaz.service import ACCEPT, EDIT, TABLES, AutoOrder, Journal


class FixedModel:
    def feature_name(self):
        return [name for name in FEATURES if name not in WEATHER]

    def predict(self, features, pred_contrib, num_threads):
        if pred_contrib:
            values = np.zeros((len(features), len(self.feature_name()) + 1))
            values[:, self.feature_name().index("lag_7")] = 1.0
            return values
        return features.lag_7.to_numpy()


@pytest.fixture
def scenario(tmp_path):
    dates = pd.date_range("2024-01-01", "2024-02-20")
    daily = pd.DataFrame({
        **dict.fromkeys(CATEGORICAL, 1), "date": dates, "sold": 4.0, "stockout_hours": 0.0,
        "stockout_flag": False, "holiday_flag": 0, "activity_flag": 0, "discount": 1.0,
    })
    release = SimpleNamespace(
        version="20240201", available_from=local_as_of(date(2024, 2, 1)), model=FixedModel(),
        quantiles=Quantiles(np.zeros(4), np.ones(5), {}, {}), alpha=0.7,
        weather=False, cost=0.30, outcome_profile_before="2024-02-01",
        demo_date="2024-02-12", test_wape=0.05,
    )
    journal = Journal(tmp_path / "app.db")
    service = AutoOrder(daily, [release], journal)
    return service, daily, date(2024, 2, 14)


def recommend(scenario):
    service, _, day = scenario
    return service.recommend(1, day, order_cutoff(day))[1][0]


def save(service, recommendation, quantity, action):
    return service.journal.decide([DecisionItem(
        recommendation_id=recommendation["id"], final_qty=quantity, action=action,
    )])[0]


def test_log_records_cannot_be_overwritten(scenario):
    service, _, day = scenario
    item = recommend(scenario)
    assert recommend(scenario)["id"] == item["id"]
    save(service, item, 4, ACCEPT)
    assert service.close_days(day.replace(day=15)) == 1
    with sqlite3.connect(service.journal.path) as db:
        for table in TABLES:
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                db.execute(f"UPDATE {table} SET created_at='rewritten'")
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                db.execute(f"DELETE FROM {table}")
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                db.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 1


def test_calibrated_recommendations_preserve_saved_orders(scenario):
    service, _, day = scenario
    original = recommend(scenario)
    saved = save(service, original, 5, EDIT)
    release = service.releases[-1]
    service.releases.append(SimpleNamespace(**{
        **vars(release),
        "version": "20240201-calibrated",
        "order_calibration": OrderCalibration(FixedModel(), 0.75),
    }))

    reopened = service.recommendation(1, day, None)
    assert reopened.items[0].id == original["id"]
    assert reopened.latest_decisions[original["sku"]]["id"] == saved["id"]
    following = service.recommendation(1, day.replace(day=15), None)
    assert following.items[0].model_version == "20240201-calibrated"
    assert following.items[0].recommended_qty == 3


def test_late_edit_appends_decision_and_later_outcome(scenario):
    service, _, day = scenario
    item = recommend(scenario)
    first = save(service, item, 4, ACCEPT)
    assert service.close_days(day) == 0
    before = day.replace(day=15)
    assert service.close_days(before) == 1
    second = save(service, item, 2, EDIT)
    assert service.close_days(before) == 1
    assert service.close_days(before) == 0

    history = service.journal.history(1, day.isoformat())
    assert history["decisions_log"] == [
        {key: value for key, value in decision.items() if key != "sku"} for decision in (first, second)
    ]
    assert [(row["id"], row["final_qty"]) for row in history["decisions_log"]] == [(1, 4), (2, 2)]
    assert history["decisions_log"][1]["delta_pct"] == -50
    assert [(row["decision_id"], row["manager_short"]) for row in history["outcomes_log"]] == [(1, 0), (2, 2)]
    latest = service.journal.latest(1, day.isoformat())[1]
    assert latest["decision"]["id"] == 2 and latest["outcome"]["decision_id"] == 2
    table_names = [row["table"] for row in csv.DictReader(io.StringIO(service.journal.export()))]
    assert table_names == [TABLES[0], TABLES[1], TABLES[1], TABLES[2], TABLES[2]]
    quality = service.journal.quality(before, {"20240201": 0.05})
    assert quality["acceptance_rate"] == 0
    assert quality["average_edit"] == 2
    assert quality["down_rate"] == 1
    assert quality["forecast_rows"] == 1


@pytest.mark.parametrize("as_of_day", [9, 11])
def test_logged_features_match_cutoff_only_recalculation(scenario, as_of_day):
    service, daily, day = scenario
    as_of = date(2024, 2, as_of_day)
    end = pd.Timestamp(min(as_of, order_cutoff(day).date())) - pd.Timedelta(days=1)
    daily.loc[daily.date.gt(end), ["sold", "stockout_hours", "stockout_flag"]] = [999.0, 17.0, True]
    service = AutoOrder(daily, service.releases, service.journal)
    _, (row,) = service.recommend(1, day, as_of)
    (logged,) = service.journal.history(1, day.isoformat())["recommendations_log"]
    cropped = daily.loc[daily.date.le(end)]
    expected = feature_frame(cropped, daily.loc[daily.date.eq(pd.Timestamp(day))], as_of=as_of)
    expected = expected[service.releases[0].model.feature_name()].iloc[0].to_dict()
    assert logged["features"] == {key: None if pd.isna(value) else value for key, value in expected.items()}
    assert logged["cutoff"] == order_cutoff(day).isoformat()
    assert row["p50"] == 4.0
    assert logged["features"]["mean_14"] == 4.0

def test_quality_warning_compares_with_the_version_that_made_the_forecast(scenario):
    service, daily, day = scenario
    daily.loc[daily.date.eq(pd.Timestamp(day)), "sold"] = 9.0
    service = AutoOrder(daily, service.releases, service.journal)
    recommend((service, daily, day))
    before = day.replace(day=15)
    assert service.close_days(before) == 1
    quality = service.journal.quality(before, {"20240201": 0.05}, default_test_wape=0.90)
    assert quality["wape_14d"] == pytest.approx(5 / 9)
    assert quality["test_wape"] == 0.05
    assert quality["warning"]


def test_retrain_excludes_future_as_of_and_unpublished_labels():
    daily = pd.DataFrame({
        "date": pd.to_datetime(["2024-02-01", "2024-02-07", "2024-02-09", "2024-02-10"]),
        "as_of": ["2024-02-12T12:00:00+10:00", None, "2024-02-10T12:00:00+10:00", None],
        "sku": [1, 2, 3, 4],
    })
    available = rows_available_at(daily, date(2024, 2, 10))
    assert available.sku.tolist() == [2, 3]
