import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import (
    CATEGORICAL,
    DATA,
    HIGH_CONFIDENCE_DAYS,
    HIGH_CONFIDENCE_RATIO,
    LEAD_DAYS,
    PROMO,
    TEST_DAYS,
    TIME_ZONE,
    WEATHER,
)
from .evaluate import replay
from .features import baselines, feature_frame, history_end, local_as_of, order_cutoff
from .models import calibrated_quantities, order_quantities, policy_quantiles, predict
from .recovery import recover
from .repository import (
    ACCEPT,
    AUTO,
    DDL,
    EDIT,
    REJECT,
    TABLES,
    Journal,
    load_daily,
    read_metrics,
    recommendation_row,
    timestamp,
)
from .schema import DecisionItem, RecommendationResponse

__all__ = [
    "ACCEPT",
    "AUTO",
    "DDL",
    "EDIT",
    "REJECT",
    "TABLES",
    "AutoOrder",
    "Journal",
    "recommendation_row",
    "timestamp",
]

NAMES = {
    "month": "месяц", "lag_7": "продажи неделю назад", "lag_14": "продажи две недели назад",
    "lag_28": "продажи четыре недели назад", "mean_7": "продажи за 7 дней", "mean_14": "продажи за 14 дней",
    "discount": "скидка", "holiday_flag": "праздник", "activity_flag": "акция", "precpt": "осадки",
    "avg_temperature": "температура", "avg_humidity": "влажность", "avg_wind_level": "ветер",
    "stockout_lag_7": "дефицит неделю назад", "stockout_rate_14": "частота недавнего дефицита",
    "stockout_hours_14": "часы недавнего дефицита", "age": "длина истории",
    "store": "точка", "city": "город", "sku": "товар", "category_group": "группа",
    "first_category": "категория", "second_category": "подкатегория", "third_category": "тип товара",
}
WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
INACTIVE = {
    "holiday_flag": (0, "без праздника"), "activity_flag": (0, "без акции"),
    "precpt": (0, "без осадков"), "discount": (1, "без скидки"),
}


def explain(name, value):
    if name == "weekday":
        return WEEKDAYS[int(value)]
    if name in INACTIVE and value == INACTIVE[name][0]:
        return INACTIVE[name][1]
    return NAMES[name]


class AutoOrder:
    def __init__(self, daily, releases, journal, demo=True, *, data_dir: Path = DATA, recent_catalog=False):
        self.stores = dict(tuple(daily.groupby("store", sort=True)))
        self.first_date = daily.date.min().date()
        self.last_date = daily.date.max().date()
        self.releases = releases
        self.journal = journal
        self.demo = demo
        self.data_dir = data_dir
        self.recent_catalog = recent_catalog
        active = releases[-1]
        self.demo_date = date.fromisoformat(active.demo_date)
        self.profile_before = pd.Timestamp(releases[0].outcome_profile_before)
        self.facts = self.fact_frame(daily)

    def fact_frame(self, daily):
        demand, _ = recover(daily, self.profile_before)
        return daily.assign(recovered=demand).set_index(["store", "date", "sku"])[
            ["sold", "stockout_hours", "recovered"]
        ]

    def clock(self):
        return self.demo_date if self.demo else datetime.now(TIME_ZONE).date()

    def check_delivery(self, delivery: date) -> None:
        first, last = self.first_delivery, self.last_delivery
        if not first <= delivery <= last:
            raise ValueError(f"Дата поставки вне доступного окна {first.isoformat()}…{last.isoformat()}")

    def check_as_of(self, as_of, latest: date) -> None:
        try:
            moment = local_as_of(as_of)
        except (OverflowError, ValueError) as error:
            raise ValueError("Дата расчёта вне допустимого диапазона") from error
        if moment.date() < self.first_date:
            raise ValueError("Дата расчёта раньше начала истории")
        if moment.date() > latest:
            raise ValueError("Дата расчёта позже текущей даты")

    def check_demo_as_of(self, as_of) -> None:
        if as_of is None:
            return
        if not self.demo:
            raise ValueError("Параметр as_of поддерживается только в демо-режиме")
        self.check_as_of(as_of, max(self.clock(), self.last_date))

    def health(self):
        self.journal.ping()
        return {"status": "ok", "model_version": self.releases[-1].version}

    def close_days(self, before=None):
        if self.demo:
            facts = self.facts
        else:
            fresh, _ = load_daily(self.data_dir)
            facts = self.fact_frame(fresh)

        def actual(store, day, sku):
            key = (store, pd.Timestamp(day), sku)
            if key not in facts.index:
                return None
            sales, stockout, demand = facts.loc[key]
            return float(sales), float(stockout) if pd.notna(stockout) else None, float(demand)

        return self.journal.close_days((before or self.clock()).isoformat(), actual)

    def assortment_history(self, history, through):
        if not self.recent_catalog:
            return history

        return history.loc[history.date.gt(pd.Timestamp(through) - pd.Timedelta(days=28))]

    def recommendation(
        self, store: int, delivery: date, as_of: date | datetime | None,
    ) -> RecommendationResponse:
        self.check_delivery(delivery)
        if as_of is None:
            as_of = min(self.clock(), order_cutoff(delivery).date())
        release, items = self.recommend(store, delivery, as_of)
        latest = self.journal.latest(store, delivery.isoformat())
        decisions = {sku: row["decision"] for sku, row in latest.items() if row["decision"] is not None}
        active = {item["sku"] for item in items}
        missing = decisions.keys() - active if self.recent_catalog else set()
        stale = getattr(release, "order_calibration", None) is not None and any(
            item["sku"] in decisions and item["id"] != decisions[item["sku"]]["recommendation_id"] for item in items
        )
        if stale or missing:
            history = self.journal.history(store, delivery.isoformat())
            by_id = {row["id"]: row for row in history["recommendations_log"]}
            for index, item in enumerate(items):
                decision = decisions.get(item["sku"])
                if decision is not None:
                    saved = by_id.get(decision["recommendation_id"])
                    if saved is not None and saved["as_of"] == item["as_of"]:
                        items[index] = {key: value for key, value in saved.items() if key != "features"}
            for sku in sorted(missing):
                saved = by_id.get(decisions[sku]["recommendation_id"])
                if saved is not None:
                    items.append({key: value for key, value in saved.items() if key != "features"})
        return RecommendationResponse(items=items, latest_decisions=decisions, weather_enabled=release.weather)

    def recommend(self, store, delivery, as_of):
        self.check_delivery(delivery)
        if store not in self.stores:
            raise LookupError("Точка отсутствует")
        self.check_as_of(as_of, self.clock())
        as_of = local_as_of(as_of)
        cutoff = order_cutoff(delivery)
        effective = min(as_of, cutoff)
        release = next((item for item in reversed(self.releases) if item.available_from <= effective), None)
        if release is None:
            raise ValueError("На эту дату расчёта ещё не было доступной версии модели")
        asked = as_of.isoformat()
        day = delivery.isoformat()
        source = self.stores[store]
        through = history_end(delivery, as_of)
        history = source.loc[source.date.le(pd.Timestamp(through))]
        assortment = self.assortment_history(history, through)
        targets = assortment.drop_duplicates("sku", keep="last")[CATEGORICAL].copy()
        if targets.empty:
            return release, []
        with self.journal.connect() as db:
            rows = self.journal.find(store, day, asked, release.version, db)
        if rows:
            active = set(targets.sku)
            return release, [recommendation_row(row) for row in rows if row["sku"] in active]

        targets["date"] = pd.Timestamp(delivery)

        target_fields = [*PROMO, *(WEATHER if self.demo and release.weather else [])]
        calendar = source.loc[source.date.eq(pd.Timestamp(delivery)), ["sku", *target_fields]]
        targets = targets.merge(calendar, on="sku", how="left", validate="one_to_one")
        inputs = feature_frame(history, targets, as_of=as_of)
        raw = predict(release.model, inputs)
        levels = policy_quantiles(raw, inputs, release.quantiles)
        weekday, reference = baselines(inputs)
        order_model = release.model
        if adjustment := getattr(release, "order_calibration", None):
            order_model = adjustment.model
            recommended = calibrated_quantities(
                predict(order_model, inputs), weekday, inputs.age.to_numpy(), adjustment.multiplier,
            )
        else:
            recommended = order_quantities(levels[release.alpha], weekday)
        model_features = order_model.feature_name()
        contributions = predict(order_model, inputs, contributions=True)
        rows = []
        for i, row in enumerate(inputs.to_dict("records")):
            fallback = bool(row["age"] < 14 or weekday[i] == 0)
            reason = "история короче 14 дней" if row["age"] < 14 else "нулевой ориентир по дню недели"
            p50, p80 = float(levels[0.5][i]), float(levels[0.8][i])
            confident = (
                not fallback and row["age"] >= HIGH_CONFIDENCE_DAYS and p50 > 0 and p80 / p50 <= HIGH_CONFIDENCE_RATIO
            )
            confidence = "низкая" if fallback else ("высокая" if confident else "средняя")
            features = {
                name: (None if pd.isna(row[name]) else row[name])
                for name in (["lag_7", "lag_14", "lag_28", "mean_7", "age"] if fallback else model_features)
            }
            reasons = [reason] if fallback else [
                explain(model_features[j], row[model_features[j]])
                for j in np.argsort(-np.abs(contributions[i, :-1]), kind="stable") if contributions[i, j]
            ][:3]
            rows.append({
                "cutoff": cutoff.isoformat(), "sku": int(row["sku"]), "category_group": int(row["category_group"]),
                "recommended_qty": float(recommended[i]), "p50": p50, "p80": p80,
                "reference_qty": float(reference[i]), "confidence": confidence, "fallback_used": fallback,
                "fallback_reason": reason if fallback else None, "reasons": json.dumps(reasons, ensure_ascii=False),
                "features_json": json.dumps(features, allow_nan=False),
                "autopilot_eligible": bool(not fallback and abs(recommended[i] / weekday[i] - 1) <= 0.30),
            })
        return release, [recommendation_row(row) for row in self.journal.record(
            store, day, asked, release.version, rows,
        )]

    def decide(self, items: list[DecisionItem]) -> list[dict]:
        return self.journal.decide(items)

    def history(self, store: int, day: date) -> dict:
        return self.journal.history(store, day.isoformat())

    def export_log(self, start: date | None = None, end: date | None = None) -> str:
        return self.journal.export(start, end)

    def decision_pairs(self):
        return self.journal.decision_pairs()

    def review(self, store: int, day: date, as_of: date | None) -> dict:
        self.check_demo_as_of(as_of)
        before = as_of if self.demo and as_of is not None else self.clock()
        if day >= before:
            return {"items": [], "totals": {}, "pending": True}
        if self.demo:
            self.close_days(before=before)
        rows = list(self.journal.latest(store, day.isoformat()).values())
        totals = {}
        for item in rows:
            outcome = item["outcome"]
            if outcome is None:
                continue
            reference = replay(item["recommendation"]["reference_qty"], outcome["recovered_demand"])
            for name in ("recommended", "manager", "reference"):
                if name == "manager" and (item["decision"] is None or
                                          item["decision"]["id"] != outcome["decision_id"]):
                    continue
                total = totals.setdefault(name, {"sold": 0.0, "waste": 0.0, "short": 0.0, "rows": 0})
                total["rows"] += 1
                for index, measure in enumerate(("sold", "waste", "short")):
                    total[measure] += reference[index] if name == "reference" else outcome[f"{name}_{measure}"]
        return {"items": rows, "totals": totals, "pending": False}

    def metrics(self, as_of: date | None, reports_dir: Path) -> dict:
        self.check_demo_as_of(as_of)
        before = as_of if self.demo and as_of is not None else self.clock()
        path = reports_dir / "metrics.json"
        result = read_metrics(path)
        release = next(
            (item for item in reversed(self.releases) if item.available_from <= local_as_of(before)),
            self.releases[0],
        )
        if result:
            result.setdefault("model_version", release.version)
            result.setdefault(
                "generated_at",
                datetime.fromtimestamp(path.stat().st_mtime, TIME_ZONE).isoformat(timespec="seconds"),
            )
        if self.demo and as_of is not None:
            self.close_days(before=before)
        result["journal"] = self.journal.quality(
            before, {item.version: item.test_wape for item in self.releases}, release.test_wape,
        )
        return result

    @property
    def first_delivery(self):
        return self.releases[0].available_from.date() + timedelta(days=LEAD_DAYS)

    @property
    def last_delivery(self):
        return self.last_date if self.demo else self.clock() + timedelta(days=TEST_DAYS)
