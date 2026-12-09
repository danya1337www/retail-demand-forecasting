import argparse
import json
import pickle
from datetime import date, datetime, timedelta
from hashlib import blake2b
from pathlib import Path

import numpy as np
import pandas as pd

from .config import (
    ALPHAS,
    ARTIFACTS,
    DATA,
    FEATURES,
    LEAD_DAYS,
    LT_HISTORY_DAYS,
    LT_REPO,
    PROMO,
    REPORTS,
    STOCKOUT,
    TEST_DAYS,
    TIME_ZONE,
    WEATHER,
    Settings,
)
from .data_frn import prepare
from .evaluate import (
    assess,
    decision_metrics,
    forecast_metrics,
    last_complete_month,
    report_in_pieces,
    select_cap_skus,
    turnover,
    volume_report,
    write_report,
)
from .features import baselines, feature_frame, local_as_of, order_cutoff
from .models import (
    OrderCalibration,
    Quantiles,
    Release,
    calibrated_quantities,
    fit,
    guarded,
    order_quantities,
    policy_quantiles,
    predict,
)
from .recovery import recover
from .repository import Journal, load_daily, load_releases, publish, report_source_files
from .units import piece_scale


def splits(daily, test_start, *, history_days=None):
    valid_end = pd.Timestamp(test_start) - pd.Timedelta(days=LEAD_DAYS)
    valid_start = valid_end - pd.Timedelta(days=7)
    train_end = valid_start - pd.Timedelta(days=LEAD_DAYS)
    train, valid = daily.date.lt(train_end), daily.date.ge(valid_start) & daily.date.lt(valid_end)
    if history_days is not None:
        train &= daily.date.ge(train_end - pd.Timedelta(days=history_days))
    if not train.any() or not valid.any():
        raise ValueError("Для обучения недостаточно истории до даты оценки")
    return train, valid, train_end


def evaluation_month(daily):
    month = last_complete_month(daily.date)
    if month is None:
        return None
    try:
        splits(daily, month[0])
    except ValueError:
        return None
    return month


def policy_level(model, calibration, alpha, features):
    median, _ = baselines(features)
    levels = policy_quantiles(predict(model, features), features, calibration)
    return median, levels[alpha]


def model_suite(
    daily, features, test_start, cost, full=False, allow_weather=True, *,
    recovery_score_mask=None, history_days=None,
):
    train, valid, train_end = splits(daily, test_start, history_days=history_days)
    target, recovery = recover(daily, profile_before=train_end, score_mask=recovery_score_mask)
    observed = daily.sold.to_numpy()
    variants = {"gbm_recovered": (FEATURES, target)}
    without_weather = [key for key in FEATURES if key not in WEATHER]
    if full:
        variants.update({
            "gbm_naive": (FEATURES, observed),
            "without_weather": (without_weather, target),
            "without_promo": ([key for key in FEATURES if key not in PROMO], target),
            "without_stockout": ([key for key in FEATURES if key not in STOCKOUT], target),
        })
    elif not allow_weather:
        variants["gbm_recovered"] = (without_weather, target)

    models, validation = {}, {}
    valid_x = features.loc[valid]
    weekday, _ = baselines(valid_x)
    for name, (columns, y) in variants.items():
        model = fit(features.loc[train], y[train], valid_x, y[valid], columns)
        models[name] = model
        forecast = guarded(predict(model, valid_x), weekday, valid_x.age)
        validation[name] = forecast_metrics(forecast, target[valid])["wape"]
    choice = "gbm_recovered"
    if full:
        wet, dry = validation[choice], validation["without_weather"]
        if not allow_weather or wet is None or dry is None or dry <= 0 or (dry - wet) / dry < 0.01:
            choice = "without_weather"

    chosen = models[choice]
    raw = predict(chosen, valid_x)
    base = guarded(raw, weekday, valid_x.age)
    quantiles = Quantiles.fit(base, target[valid], valid_x.category_group)
    sensitivity = {
        str(level): {
            "profit": decision_metrics(order_quantities(values, weekday), target[valid], cost)["profit"],
            "calibration": float(np.mean(target[valid] <= values)),
        }
        for level, values in policy_quantiles(raw, valid_x, quantiles).items()
    }
    alpha = max(ALPHAS, key=lambda level: sensitivity[str(level)]["profit"])
    return chosen, quantiles, alpha, train_end, target, recovery, models, validation, sensitivity


def fit_order_calibration(features, train, valid, demand, scale, columns):
    valid_x = features.loc[valid]
    median, _ = baselines(valid_x)
    age = valid_x.age.to_numpy()
    actual = scale.to_pieces(demand[valid])
    baseline_pieces = scale.to_pieces(median)
    baseline_sold = np.minimum(baseline_pieces, actual).sum()
    waste_budget = baseline_pieces.sum() - baseline_sold

    model = fit(
        features.loc[train], demand[train], valid_x, demand[valid], columns,
        objective="regression_l1", num_leaves=63,
    )
    center = predict(model, valid_x)

    def totals(multiplier):
        order = scale.to_pieces(calibrated_quantities(center, median, age, multiplier / 1000))
        sold = np.minimum(order, actual).sum()
        return sold, order.sum() - sold


    low, high = 250, 4000
    if totals(low)[1] > waste_budget:
        return None
    while low < high:
        middle = (low + high + 1) // 2
        if totals(middle)[1] <= waste_budget:
            low = middle
        else:
            high = middle - 1
    return OrderCalibration(model, low / 1000) if totals(low)[0] >= baseline_sold else None


def calibration_orders(calibration, features, median):
    return calibrated_quantities(
        predict(calibration.model, features), median, features.age.to_numpy(), calibration.multiplier,
    )


def order_volume(order, actual, scale):
    return turnover(scale.to_pieces(order), scale.to_pieces(actual), price=1, cost=0)


def evaluate(
    publish_model=True, rolling=True, *,
    data_dir: Path = DATA, artifacts_dir: Path = ARTIFACTS, reports_dir: Path = REPORTS,
):
    source_files = report_source_files(data_dir)
    daily, metadata = load_daily(data_dir)
    latest = daily.date.max()
    start = latest - pd.Timedelta(days=TEST_DAYS - 1)
    test = daily.date.ge(start)
    features = feature_frame(daily)
    cost = metadata["cost_share"]
    history_days = LT_HISTORY_DAYS if metadata.get("dataset") == LT_REPO else None
    suite = model_suite(
        daily, features, start, cost, full=True, allow_weather=metadata.get("source") != "1С" and history_days is None,
        history_days=history_days,
    )
    model, calibration, alpha, train_end, demand, recovery, models, validation, sensitivity = suite
    test_x = features.loc[test]
    actual = demand[test]
    weekday, reference = baselines(test_x)
    point = {
        name: guarded(predict(booster, test_x), weekday, test_x.age)
        for name, booster in models.items()
    }
    quantiles = policy_quantiles(predict(model, test_x), test_x, calibration)
    ablation = {
        name: {"validation": wape, "test": forecast_metrics(point[name], actual)["wape"]}
        for name, wape in validation.items()
    }
    train, valid, _ = splits(daily, start, history_days=history_days)
    demo = metadata.get("source") != "1С"
    scale = piece_scale(daily, train_end, demo=demo)
    release_calibration = fit_order_calibration(features, train, valid, demand, scale, model.feature_name())
    service_order = (
        calibration_orders(release_calibration, test_x, weekday) if release_calibration
        else order_quantities(quantiles[alpha], weekday)
    )
    orders = {
        "weekday_median": weekday, "last_week": reference, "gbm_naive": point["gbm_naive"],
        "gbm_recovered": point["gbm_recovered"],
        "gbm_recovered_quantile": service_order, "oracle": actual,
    }
    point.update(weekday_median=weekday, last_week=reference, service=quantiles[0.5])
    evaluation = assess(daily.loc[test], test_x, actual, point, quantiles, orders, cost)
    weather = set(WEATHER).issubset(model.feature_name())
    windows = []
    if rolling:
        for offset in (21, 14, 7):
            first = start - pd.Timedelta(days=offset)
            end = first + pd.Timedelta(days=6)
            subset = daily.date.between(first, end)
            history = daily.date.le(end)
            fold = model_suite(
                daily.loc[history], features.loc[history], first, cost, allow_weather=False,
                history_days=history_days,
            )
            booster, q, _, _, fold_demand, *_ = fold
            x = features.loc[subset]
            p50 = policy_quantiles(predict(booster, x), x, q)[0.5]
            score = forecast_metrics(p50, fold_demand[subset.loc[history]])["wape"]
            windows.append({"start": str(first.date()), "end": str(end.date()), "wape": score})
    scores = [window["wape"] for window in windows if window["wape"] is not None]
    available = order_cutoff(start.date())
    identity = (model.model_to_string(), calibration, alpha, cost)
    metrics = {
        "data": metadata, "test": [str(start.date()), str(latest.date())], "alpha": alpha,
        "source_files": source_files,
        "generated_at": datetime.now(TIME_ZONE).isoformat(timespec="seconds"),
        "order_training_history_days": history_days,
        "weather_enabled": weather, "sensitivity": sensitivity, "ablation": ablation,
        "evaluation": evaluation, "recovery": recovery,
        "rolling": {
            "windows": windows, "mean": float(np.mean(scores)) if scores else None,
            "std": float(np.std(scores)) if scores else None,
        },
    }
    valid_x = features.loc[valid]
    valid_weekday, _ = baselines(valid_x)
    validation_orders = {
        level: order_quantities(values, valid_weekday)
        for level, values in policy_quantiles(predict(model, valid_x), valid_x, calibration).items()
    }
    metrics.update(report_in_pieces(
        daily, train_end, daily.loc[test], test_x, actual, point, quantiles, orders, metadata,
        validation=(validation_orders, demand[valid], sensitivity),
    ))
    price, cost_share = metrics["units"]["price_rub"], metrics["units"]["cost_share"]
    price_cost = price * cost_share
    if month := evaluation_month(daily):
        month_start, month_end = month
        month_rows = daily.date.between(month_start, month_end)
        month_model, month_calibration, month_alpha, month_train_end, month_demand, month_recovery, *_ = model_suite(
            daily, features, month_start, cost, allow_weather=False, recovery_score_mask=month_rows.to_numpy(),
            history_days=history_days,
        )
        month_features = features.loc[month_rows]
        median, month_level = policy_level(month_model, month_calibration, month_alpha, month_features)
        orders_month = order_quantities(month_level, median)
        month_train, month_valid, _ = splits(daily, month_start, history_days=history_days)
        valid_features = features.loc[month_valid]
        valid_median, valid_level = policy_level(month_model, month_calibration, month_alpha, valid_features)
        valid_orders = order_quantities(valid_level, valid_median)
        cap_skus = select_cap_skus(
            valid_features.sku, month_demand[month_valid], valid_median, valid_orders, scale,
            price=price, cost_share=cost_share,
        )
        db_path = data_dir / "app.db"
        decisions = Journal(db_path).decisions_for_period(month_start.date(), month_end.date()) if db_path.is_file() else []
        trial = fit_order_calibration(
            features, month_train, month_valid, month_demand, piece_scale(daily, month_train_end, demo=demo),
            month_model.feature_name(),
        )
        comparison = None
        if trial is not None:
            adjusted = calibration_orders(trial, month_features, median)
            actual_pieces = scale.to_pieces(month_demand[month_rows])
            previous = turnover(scale.to_pieces(orders_month), actual_pieces, price, price_cost)
            candidate = turnover(scale.to_pieces(adjusted), actual_pieces, price, price_cost)
            comparison = {"accepted": True, "previous": previous, "candidate": candidate}
            orders_month = adjusted
        metrics["monthly"] = volume_report(
            daily.loc[month_rows], month_start, month_end, month_demand[month_rows], median, orders_month,
            scale, decisions, month_recovery, month_train_end, price=price, cost_share=cost_share,
            cap_skus=() if trial else cap_skus, reports_dir=reports_dir,
        )
        if comparison is not None:
            metrics["monthly"]["order_calibration"] = comparison
    stage = "initial"
    if release_calibration is not None:
        identity += (release_calibration.model.model_to_string(), release_calibration.multiplier)
        stage = "waste-budget"
    fingerprint = blake2b(pickle.dumps(identity), digest_size=6).hexdigest()
    version = available.strftime("%Y%m%dT%H%M%S") + f"-{stage}-{fingerprint}"
    metrics["model_version"] = version
    write_report(metrics, reports_dir)
    if publish_model:
        publish(Release(
            version, available, model, calibration, alpha, weather, cost,
            evaluation["all"]["forecast"]["service"]["wape"], str(train_end.date()),
            str(latest.date() - timedelta(days=LEAD_DAYS)),
            release_calibration,
        ), artifacts_dir)
    print(f"Отчёт готов. Тест {metrics['test']}; строки {evaluation['all']['rows']:,}")
    return metrics


def rows_available_at(daily, as_of):
    available = local_as_of(as_of)
    order_times = (daily.date - pd.Timedelta(days=LEAD_DAYS) + pd.Timedelta(hours=12)).dt.tz_localize(
        available.tzinfo,
    )
    if "as_of" in daily:
        explicit = daily["as_of"].map(lambda value: local_as_of(pd.Timestamp(value)) if pd.notna(value) else pd.NaT)
        order_times = explicit.fillna(order_times)
    eligible = daily.date.lt(pd.Timestamp(available.date())) & order_times.le(available)
    return daily.loc[eligible].reset_index(drop=True)


def retrain_order_policy(
    daily, features, start, demand, model, quantiles, alpha, releases, *, demo, history_days=None,
):
    try:
        train, valid, train_end = splits(daily, start, history_days=history_days)
    except ValueError:
        return None, True
    scale = piece_scale(daily, releases[0].outcome_profile_before if releases else train_end, demo=demo)
    trial = fit_order_calibration(features, train, valid, demand, scale, model.feature_name())
    holdout = daily.date.ge(start)
    x, actual = features.loc[holdout], demand[holdout]
    median, base_level = policy_level(model, quantiles, alpha, x)
    new_order = calibration_orders(trial, x, median) if trial else order_quantities(base_level, median)
    result = order_volume(new_order, actual, scale)
    if not releases:
        return trial, True
    previous = releases[-1]
    if previous.order_calibration is None:
        _, previous_level = policy_level(previous.model, previous.quantiles, previous.alpha, x)
        old_order = order_quantities(previous_level, median)
    else:
        old_order = calibration_orders(previous.order_calibration, x, median)
    old_result = order_volume(old_order, actual, scale)
    return trial, result["missed"] <= old_result["missed"] and result["waste"] <= old_result["waste"]


def retrain(as_of, *, data_dir: Path = DATA, artifacts_dir: Path = ARTIFACTS):
    available = local_as_of(as_of)
    daily, metadata = load_daily(data_dir)
    previous = load_releases(artifacts_dir)
    old = previous[-1] if previous else None
    daily = rows_available_at(daily, available)
    if daily.empty:
        raise ValueError("До as_of нет опубликованных фактов")
    start = daily.date.max() - pd.Timedelta(days=6)
    features = feature_frame(daily)
    cost = metadata["cost_share"]
    history_days = LT_HISTORY_DAYS if metadata.get("dataset") == LT_REPO else None
    model, quantiles, alpha, train_end, demand, _, *_ = model_suite(
        daily, features, start, cost, allow_weather=bool(old and old.weather and metadata.get("source") != "1С"),
        history_days=history_days,
    )
    holdout = daily.date.ge(start)
    x = features.loc[holdout]
    actual = demand[holdout]
    new_metrics = forecast_metrics(policy_quantiles(predict(model, x), x, quantiles)[0.5], actual)
    old_metrics = None
    if old and old.available_from <= order_cutoff(start.date()):
        old_metrics = forecast_metrics(policy_quantiles(predict(old.model, x), x, old.quantiles)[0.5], actual)
    replace = old is None or (
        old_metrics is not None and new_metrics["wape"] is not None and old_metrics["wape"] is not None
        and available > old.available_from and new_metrics["wape"] < old_metrics["wape"]
    )
    adjustment, order_quality_ok = None, True
    if replace:
        adjustment, order_quality_ok = retrain_order_policy(
            daily, features, start, demand, model, quantiles, alpha, previous,
            demo=metadata.get("source") != "1С", history_days=history_days,
        )
        replace = order_quality_ok
    created = datetime.now().astimezone()
    version = available.strftime("%Y%m%dT%H%M%S") + created.strftime("-%f")
    if replace:
        publish(Release(
            version, available, model, quantiles, alpha, set(WEATHER).issubset(model.feature_name()), cost,
            new_metrics["wape"], str(train_end.date()), old.demo_date if old else str(available.date()),
            adjustment,
        ), artifacts_dir)
    reason = None
    if not order_quality_ok:
        reason = "На отложенном периоде выросли списания или нехватка"
    elif old is not None and old_metrics is None:
        reason = "У действующей модели нет сопоставимого отложенного периода"
    report = {
        "as_of": available.isoformat(), "old_version": old.version if old else None, "new_version": version,
        "data_range": [str(daily.date.min().date()), str(daily.date.max().date())],
        "training_ends_before": str(train_end.date()), "holdout_starts": str(start.date()),
        "old_metrics": old_metrics, "new_metrics": new_metrics, "decision": "заменить" if replace else "оставить",
        "reason": reason,
    }
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    with (artifacts_dir / "retrain.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Автозаказ")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("data", "all"):
        sub = commands.add_parser(command)
        sub.add_argument("--stores", default=150, type=int)
        sub.add_argument("--dataset", choices=("50k", "lt"), default="50k")
        sub.add_argument("--ingest", nargs=4, metavar=("SALES", "WASTE", "REQUESTED", "ACCEPTED"))
    for command in ("train", "evaluate", "retrain", "serve"):
        sub = commands.add_parser(command)
        if command == "serve":
            sub.add_argument("--port", type=int)
        if command == "retrain":
            sub.add_argument("--as-of", required=True)
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.command in {"data", "all"}:
        if args.stores <= 0:
            parser.error("--stores должен быть положительным")
        if args.ingest:
            from .ingest import prepare_ingest
            print(prepare_ingest(args.ingest, data_dir=settings.data_dir))
        else:
            print(prepare(
                args.stores, dataset=args.dataset, data_dir=settings.data_dir,
            ), flush=True)
    if args.command in {"all", "train", "evaluate"}:
        evaluate(
            publish_model=args.command != "evaluate", rolling=args.command != "train",
            data_dir=settings.data_dir, artifacts_dir=settings.artifacts_dir, reports_dir=settings.reports_dir,
        )
    if args.command == "retrain":
        try:
            as_of = date.fromisoformat(args.as_of)
        except ValueError:
            as_of = datetime.fromisoformat(args.as_of)
        retrain(as_of, data_dir=settings.data_dir, artifacts_dir=settings.artifacts_dir)
    if args.command == "serve":
        import uvicorn
        port = args.port if args.port is not None else settings.port
        if not 1 <= port <= 65535:
            raise ValueError("--port должен быть в диапазоне 1..65535")
        uvicorn.run("autozakaz.api:app", host=settings.host, port=port)
