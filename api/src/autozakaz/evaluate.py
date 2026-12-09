from hashlib import blake2b
from pathlib import Path

import numpy as np
import pandas as pd

from .config import DEFAULT_UNIT_PRICE_RUB
from .config import ALPHAS, REPORTS, SEED
from .files import write_json_atomic, write_text_atomic
from .models import order_quantities
from .units import DATA_NOTE, piece_scale, positive_training_sales

ERROR_BINS = (-1, -0.6, -0.3, -0.1, 0.1, 0.3, 0.6, 1)
ERROR_LABELS = (
    "−100% и меньше", "−100–60%", "−60–30%", "−30–10%", "Почти точно",
    "+10–30%", "+30–60%", "+60–100%", "+100% и больше",
)
MAIN_POLICIES = ("last_week", "gbm_recovered_quantile", "oracle")
MEDIAN_ORDER_CAP_PCT = 125
MIN_CAP_CHECK_ROWS = 20
PORTFOLIO_ORDER_PCTS = range(65, 100)


def replay(order, demand):
    sold = np.minimum(order, demand)
    return sold, order - sold, demand - sold


def divide(num, den):
    return float(num / den) if den else None


def forecast_metrics(prediction, actual):
    error = prediction - actual
    return {
        "wape": divide(np.abs(error).sum(), actual.sum()),
        "bias": divide(error.sum(), actual.sum()),
    }


def quantile_metrics(prediction, actual, level):
    error = actual - prediction
    return {
        "pinball": float(np.maximum(level * error, (level - 1) * error).mean()),
        "calibration": float(np.mean(actual <= prediction)),
    }


def decision_metrics(order, actual, cost):
    sold, waste, lost = replay(order, actual)
    return {
        "profit": float((sold - cost * order).sum()),
        "waste": divide(waste.sum(), order.sum()),
        "short_days": float((lost > 1e-8).mean()),
        "fill": divide(sold.sum(), actual.sum()),
    }


def last_complete_month(dates):
    days = pd.DatetimeIndex(dates.unique())
    counts = days.to_period("M").value_counts()
    for month in sorted(counts.index, reverse=True):
        if counts[month] == month.days_in_month:
            return month.start_time, month.end_time.normalize()
    return None


def turnover(order, demand, price, cost):
    sold, waste, missed = replay(order, demand)
    sales_revenue = int(sold.sum()) * price
    return {
        "ordered": int(order.sum()), "sold": int(sold.sum()), "waste": int(waste.sum()),
        "missed": int(missed.sum()), "waste_rate": divide(waste.sum(), order.sum()),
        "missed_rate": divide(missed.sum(), demand.sum()), "wape": forecast_metrics(order, demand)["wape"],
        "revenue_rub": sales_revenue, "profit_rub": sales_revenue - int(order.sum()) * cost,
    }


def portfolio_orders(level, median, percent):
    return order_quantities(level * percent / 100, median)


def choose_portfolio_order_pct(level, median, demand, scale, *, price, cost):
    actual = scale.to_pieces(demand)
    baseline = turnover(scale.to_pieces(median), actual, price, cost)
    eligible = []
    for candidate in PORTFOLIO_ORDER_PCTS:
        order = scale.to_pieces(portfolio_orders(level, median, candidate))
        result = turnover(order, actual, price, cost)
        if result["sold"] >= baseline["sold"] and result["waste"] <= baseline["waste"]:
            eligible.append((result["profit_rub"], candidate))
    return max(eligible)[1] if eligible else None


def cap_by_median(order, median):
    limit = median * MEDIAN_ORDER_CAP_PCT // 100
    return np.where(median > 0, np.minimum(order, limit), order)


def select_cap_skus(sku, demand, median, model, scale, *, price, cost_share):
    order, median, demand = (scale.to_pieces(values) for values in (model, median, demand))
    capped = cap_by_median(order, median)
    sold_loss = np.minimum(order, demand) - np.minimum(capped, demand)
    gains = (order - capped) * (price * cost_share) - sold_loss * price
    by_sku = pd.DataFrame({"sku": np.asarray(sku), "gain": gains, "changed": order != capped}).groupby("sku").sum()
    return by_sku.index[by_sku["gain"].gt(0) & by_sku["changed"].ge(MIN_CAP_CHECK_ROWS)].tolist()


def waste_breakdown(rows, *, price, cost):
    demand = rows["demand"]
    model_delta = rows["model"] - demand
    baseline_delta = rows["manager_plan"] - demand
    by_product = rows.assign(
        baseline_waste=baseline_delta.clip(lower=0), model_waste=model_delta.clip(lower=0),
        added_sales=(-baseline_delta).clip(lower=0) - (-model_delta).clip(lower=0),
    ).groupby(["sku", "category_group"])[["baseline_waste", "model_waste", "added_sales"]].sum().reset_index()
    by_product["extra_waste"] = by_product["model_waste"] - by_product["baseline_waste"]
    increases = by_product.loc[by_product["extra_waste"].gt(0)].sort_values(
        ["extra_waste", "sku", "category_group"], ascending=[False, True, True],
    )
    return {
        "net_pieces": int(by_product["extra_waste"].sum()),
        "extra_pieces": int(increases["extra_waste"].sum()),
        "saved_pieces": int(-by_product["extra_waste"].clip(upper=0).sum()),
        "products": [
            {
                "sku": int(row.sku), "group": int(row.category_group),
                "baseline_waste": int(row.baseline_waste), "model_waste": int(row.model_waste),
                "extra_waste": int(row.extra_waste), "added_sales": int(row.added_sales),
                "profit_delta_rub": int(row.added_sales) * price - (int(row.extra_waste) + int(row.added_sales)) * cost,
            }
            for row in increases.itertuples(index=False)
        ],
    }


def export_monthly_replay(rows, test, scale, reports_dir, *, price, cost):
    facts = test[["date", "store", "sku", "category_group"]].assign(
        observed_sales=scale.to_pieces(test.sold),
        stockout=test.stockout_flag.astype(int),
    )
    facts = facts.merge(rows, on=["date", "store", "sku", "category_group"], validate="one_to_one")
    common = facts[["date", "store", "sku", "category_group", "observed_sales", "stockout", "demand"]]
    records = []
    for policy, field in (("baseline", "manager_plan"), ("autozakaz", "model"), ("goal", "demand")):
        ordered = facts[field].to_numpy()
        sold, waste, missed = replay(ordered, facts.demand.to_numpy())
        records.append(common.assign(
            policy=policy, ordered=ordered, sold=sold, waste=waste, missed=missed,
            price_rub=price, unit_cost_rub=cost, revenue_rub=sold * price,
            order_cost_rub=ordered * cost, profit_rub=sold * price - ordered * cost,
        ))
    csv = pd.concat(records, ignore_index=True).to_csv(index=False, sep=";", decimal=",")
    digest = blake2b(csv.encode("utf-8"), digest_size=12).hexdigest()
    filename = f"order-replay-{digest}.csv"
    write_text_atomic(reports_dir / filename, "\ufeff" + csv)
    return filename


def volume_report(
    test, start, end, demand, median, model, scale, decisions, recovery, train_before, *,
    price, cost_share, cap_skus=(), reports_dir=None,
):
    rows = test[["date", "store", "sku", "category_group"]].assign(
        demand=scale.to_pieces(demand), median=scale.to_pieces(median), model=scale.to_pieces(model),
    )
    cost = price * cost_share
    model_delta = rows["model"] - rows["demand"]
    median_delta = rows["median"] - rows["demand"]
    group_changes = rows.assign(
        extra_waste=model_delta.clip(lower=0) - median_delta.clip(lower=0),
        avoided_shortage=(-median_delta).clip(lower=0) - (-model_delta).clip(lower=0),
    ).groupby("category_group")[["extra_waste", "avoided_shortage"]].sum()
    leading_groups = {}
    for key in group_changes.columns:
        group = group_changes[key].idxmax()
        if group_changes.at[group, key] > 0:
            leading_groups[key] = {"name": f"Группа {group}", "pieces": int(group_changes.at[group, key])}

    rows["manager_plan"] = rows["median"]
    manager = None
    if decisions:
        saved = pd.DataFrame(decisions)
        saved["date"] = pd.to_datetime(saved.date)
        rows = rows.merge(saved, on=["store", "sku", "date"], how="left", validate="one_to_one")
        matched = rows.loc[rows.final_qty.notna()].copy()
        if not matched.empty:
            matched["manager"] = scale.to_pieces(matched.final_qty)
            rows.loc[matched.index, "manager_plan"] = matched["manager"]
            manager = {
                "rows": len(matched), "stores": int(matched.store.nunique()), "days": int(matched.date.nunique()),
                "start": str(matched.date.min().date()), "end": str(matched.date.max().date()),
                "options": {
                    key: turnover(matched[column], matched.demand, price, cost)
                    for key, column in (("median", "median"), ("model", "model"), ("manager", "manager"), ("goal", "demand"))
                },
            }
    totals = {key: turnover(rows[key], rows.demand, price, cost) for key in ("median", "manager_plan", "model", "demand")}
    totals["goal"] = totals.pop("demand")
    cap_trial = None
    if cap_skus:
        eligible = rows["sku"].isin(cap_skus)
        limited = rows["model"].where(~eligible, cap_by_median(rows["model"], rows["median"]))
        cap_trial = {
            "pct_of_median": MEDIAN_ORDER_CAP_PCT, "skus": int(rows.loc[eligible, "sku"].nunique()),
            "volume": turnover(limited, rows.demand, price, cost),
        }
    result = {
        "start": str(start.date()), "end": str(end.date()), "days": int(rows.date.nunique()),
        "train_before": str(train_before.date()), "stores": int(rows.store.nunique()),
        "rows": len(rows), "estimated_rows": int(test.stockout_flag.sum()),
        "options": totals, "leading_groups": leading_groups, "manager": manager,
        "economics": {"price_per_piece": price, "cost_per_piece": cost},
        "waste_breakdown": waste_breakdown(rows, price=price, cost=cost),
        "cap_trial": cap_trial,
        "recovery_wape": {
            "rows": recovery["rows"], "before": recovery["uncorrected"]["wape"], "after": recovery["recovered"]["wape"],
        },
    }

    if reports_dir is not None:
        result["replay_csv"] = export_monthly_replay(rows, test, scale, reports_dir, price=price, cost=cost)
    return result


def paired_profit(order, reference, demand, dates, cost):
    delta = np.minimum(order, demand) - cost * order - np.minimum(reference, demand) + cost * reference
    daily = pd.Series(delta).groupby(np.asarray(dates)).sum().to_numpy()
    rng = np.random.default_rng(SEED)
    values = rng.choice(daily, (2000, len(daily)), replace=True).mean(axis=1)
    return [float(daily.mean()), *np.quantile(values, [0.025, 0.975]).tolist()]


def assess(daily, inputs, demand, point, quantiles, orders, cost):
    volume = pd.qcut(inputs.mean_14.fillna(0).rank(method="first"), 3, labels=["низкий", "средний", "высокий"])
    result = {}
    for name, mask in {
        "all": np.ones(len(daily), dtype=bool), "clean": ~daily.stockout_flag.to_numpy(dtype=bool),
    }.items():
        if not mask.any():
            continue
        actual = demand[mask] if name == "all" else daily.sold.to_numpy()[mask]
        policies = {}
        for label, order in orders.items():
            kept = order[mask] if label != "oracle" else actual
            values = decision_metrics(kept, actual, cost)
            values["profit_delta_per_day"] = paired_profit(
                kept, orders["last_week"][mask], actual, daily.date.to_numpy()[mask], cost,
            )
            policies[label] = values
        by_group = inputs.category_group.to_numpy()[mask]
        by_volume = volume.to_numpy()[mask]
        result[name] = {
            "rows": int(mask.sum()),
            "policies": policies,
            "forecast": {label: forecast_metrics(values[mask], actual) for label, values in point.items()},
            "quantiles": {
                str(alpha): quantile_metrics(quantiles[alpha][mask], actual, alpha) for alpha in ALPHAS
            },
            "slices": {
                key: {
                    str(label): forecast_metrics(point["service"][mask][values == label], actual[values == label])
                    for label in np.unique(values)
                }
                for key, values in {"management_group": by_group, "volume": by_volume}.items()
            },
        }
    return result


def report_in_pieces(
    daily, train_end, test, inputs, demand, point, quantiles, orders, metadata, *, validation,
):
    demo = metadata.get("source") != "1С"
    scale = piece_scale(daily, train_end, demo=demo)
    price, cost, price_rows = float(DEFAULT_UNIT_PRICE_RUB), float(metadata["cost_share"]), 0
    piece_test = test.assign(sold=scale.to_pieces(test.sold))
    actual = scale.to_pieces(demand)
    piece_orders = {key: scale.to_pieces(value) for key, value in orders.items()}
    evaluation = assess(
        piece_test, inputs, actual,
        {key: scale.to_pieces(value) for key, value in point.items()},
        {key: scale.to_pieces(value) for key, value in quantiles.items()},
        piece_orders, cost,
    )
    clean = ~test.stockout_flag.to_numpy(dtype=bool)
    for mode, evaluation_slice in evaluation.items():
        mask = clean if mode == "clean" else np.ones(len(test), dtype=bool)
        stores = int(test.loc[mask, "store"].nunique())
        measured = piece_test.sold.to_numpy()[mask] if mode == "clean" else actual[mask]
        for key, values in evaluation_slice["policies"].items():
            ordered = measured if key == "oracle" else piece_orders[key][mask]
            sold, waste, lost = replay(ordered, measured)
            values.update(
                profit=float((sold * price - ordered * (cost * price)).sum()),
                waste_pieces=int(waste.sum()), short_demand=divide(lost.sum(), measured.sum()),
                profit_delta_per_day=[value * price for value in values["profit_delta_per_day"]],
            )
            values["profit_per_store"] = values["profit"] / stores

    distribution = {"labels": list(ERROR_LABELS)}
    measured = piece_test.sold.to_numpy()[clean]
    for key in MAIN_POLICIES[:2]:
        error = (piece_orders[key][clean] - measured) / np.maximum(measured, 1)
        indices = np.searchsorted(ERROR_BINS, error, side="right")
        indices[error == -1] = 0
        counts = np.bincount(indices, minlength=len(ERROR_LABELS))
        distribution[key] = (counts / len(error)).tolist() if len(error) else []

    percentiles = {}
    positive = positive_training_sales(daily, train_end).sold
    if not positive.empty:
        percentiles = dict(zip(("p10", "p50", "p90"), np.percentile(scale.to_pieces(positive), [10, 50, 90])))
    summary = None
    if "clean" in evaluation:
        current, model = (evaluation["clean"]["policies"][key] for key in MAIN_POLICIES[:2])
        delta = model["profit_per_store"] - current["profit_per_store"]
        summary = {
            "profit_rub": delta,
            "profit_pct": divide(delta, abs(current["profit_per_store"])),
            "waste_pp": 100 * (current["waste"] - model["waste"])
            if current["waste"] is not None and model["waste"] is not None else None,
        }
    validation_orders, validation_demand, sensitivity = validation
    validation_actual = scale.to_pieces(validation_demand)
    return {
        "evaluation": evaluation, "distribution": distribution, "summary": summary,
        "sensitivity": {
            str(level): {
                **sensitivity[str(level)],
                "profit": decision_metrics(scale.to_pieces(order), validation_actual, cost)["profit"] * price,
            }
            for level, order in validation_orders.items()
        },
        "units": {
            "factor": scale.factor, "sale_percentiles": percentiles, "price_rub": price, "cost_share": cost,
            "price_rows": price_rows, "train_before": str(train_end.date()), "note": DATA_NOTE if demo else "",
        },
    }


def display(value, percent=False):
    if value is None:
        return "—"
    return f"{value:.2%}" if percent else f"{value:,.2f}"


def write_report(metrics, reports: Path = REPORTS):
    reports.mkdir(parents=True, exist_ok=True)
    write_json_atomic(
        reports / "metrics.json", metrics, ensure_ascii=False, indent=2, allow_nan=False,
    )
    source = metrics["data"]
    lines = ["# Автозаказ · оценка", ""]
    if month := metrics.get("monthly"):
        lines += [
            f"## Итоги за {month['start']} — {month['end']}", "",
            f"Суммы по {month['stores']} точкам за {month['days']} дней.",
            "На днях с дефицитом использована оценка спроса.", "",
            "Прибыль = выручка − себестоимость всего заказа.", "",
            "| Вариант | Заказано, шт | Продано, шт | Списано, шт | Не хватило, шт | Прибыль, ₽ | WAPE |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        baseline = "Заказ менеджера + медиана" if month["manager"] else "Заказ по медиане"
        for key, label in (("manager_plan", baseline), ("model", "Автозаказ"), ("goal", "Цель")):
            row = month["options"][key]
            lines.append(
                f"| {label} | {row['ordered']:,} | {row['sold']:,} | {row['waste']:,} | "
                f"{row['missed']:,} | {row['profit_rub']:,.0f} | {display(row['wape'], True)} |"
            )
        if manager := month["manager"]:
            lines += [
                "", f"Сравнение на {manager['rows']} позициях с решениями из журнала "
                f"({manager['start']} — {manager['end']}).", "",
                "| Вариант | Заказано, шт | Продано, шт | Списано, шт | Прибыль, ₽ |",
                "|---|---:|---:|---:|---:|",
            ]
            for key, label in (("manager", "Менеджер"), ("model", "Автозаказ"), ("goal", "Цель")):
                row = manager["options"][key]
                lines.append(
                    f"| {label} | {row['ordered']:,} | {row['sold']:,} | {row['waste']:,} | {row['profit_rub']:,.0f} |"
                )
        waste = month["waste_breakdown"]
        lines += ["", f"Разница списаний между моделью и базовым заказом {waste['net_pieces']:+,} шт.", "",
                  "| SKU | Группа | Доп. списания, шт | Разница продаж, шт | Разница прибыли, ₽ |",
                  "|---|---:|---:|---:|---:|"]
        lines.extend(f"| {row['sku']} | {row['group']} | {row['extra_waste']:+,} | {row['added_sales']:+,} | "
                     f"{row['profit_delta_rub']:+,.0f} |" for row in waste["products"][:10])
        if trial := month["cap_trial"]:
            model, limited = month["options"]["model"], trial["volume"]
            lines += [
                "", f"На данных до июня выбрано {trial['skus']} SKU с лимитом {trial['pct_of_median']}% медианы.",
                (f"В июне относительно исходного автозаказа списания {limited['waste'] - model['waste']:+,} шт, "
                 f"продажи {limited['sold'] - model['sold']:+,} шт, "
                 f"прибыль {limited['profit_rub'] - model['profit_rub']:+,.0f} ₽."),
            ]
        if comparison := month.get("order_calibration"):
            result, previous = comparison["candidate"], comparison["previous"]
            status = "Учтена в месячных итогах." if comparison["accepted"] else "Месячные итоги используют прежнее правило."
            lines += [
                "", "### Калибровка заказов", "",
                f"{status} Настройка выбрана на данных до начала месяца.",
                f"К прежнему автозаказу за этот же месяц: продажи {result['sold'] - previous['sold']:+,} шт, "
                f"списания {result['waste'] - previous['waste']:+,} шт, "
                f"нехватка {result['missed'] - previous['missed']:+,} шт, "
                f"расчётная прибыль {result['profit_rub'] - previous['profit_rub']:+,.0f} ₽.",
            ]
        lines += ["", "## Отдельная оценка модели за 14 дней", ""]
    if units := metrics.get("units"):
        lines += [
            units["note"], "",
            f"Коэффициент F = {units['factor']:.6f}. Цена {units['price_rub']:.2f} ₽ за штуку.", "",
        ]
    if summary := metrics.get("summary"):
        relative = summary["profit_pct"]
        profit = f"{relative:+.1%} " if relative is not None else ""
        profit += f"({summary['profit_rub']:+,.0f} ₽ за 14 дней на точку)"
        waste = summary["waste_pp"]
        direction = "больше" if waste is not None and waste < 0 else "меньше"
        change = f", списаний на {abs(waste):.1f} п. п. {direction}" if waste is not None else ""
        lines += [f"Автозаказ против заказа по прошлой неделе: прибыль {profit}{change}.", ""]
    lines += [
        *(f"- FreshRetailNet {split}: {dates[0]} — {dates[1]}."
          for split, dates in source["source_ranges"].items()),
        f"- Исходная выборка: {source['stores']} точек, {source['rows']:,} строк.",
        f"- Тест {metrics['test'][0]} — {metrics['test'][1]}; {metrics['evaluation']['all']['rows']:,} строк.",
        "- Eval строго позже train и включён в конец теста."
        if source["eval_after_train"] else "- Train и eval объединены и разбиты календарно.",
        (f"- Себестоимость {source['cost_share']:.0%}. "
        f"Теоретическое критическое отношение {1 - source['cost_share']:.0%}."),
        "- Для сервиса используются погодные признаки из демо."
        if metrics["weather_enabled"] else "- Сервис использует модель без погоды.",
        "", "## Реплей политик",
        "", ("Изменение прибыли относительно last_week приведено в среднем за день. "
        "95% интервал получен парным bootstrap календарных дней (2 000 выборок)."),
    ]
    for key, label in [("clean", "Дни без дефицита"), ("all", "Все дни, спрос оценён")]:
        if key not in metrics["evaluation"]:
            continue
        evaluation = metrics["evaluation"][key]
        lines += [
            "", f"### {label} ({evaluation['rows']:,} строк)", "",
            "| Политика | Прибыль, ₽ | Списания | Дни с недобором | Заполнение | Δ прибыли/день [95% ДИ] |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for model, result in evaluation["policies"].items():
            profit, lower, upper = result["profit_delta_per_day"]
            lines.append(
                f"| {model} | {display(result['profit'])} | {display(result['waste'], True)} | "
                f"{display(result['short_days'], True)} | {display(result['fill'], True)} | "
                f"{profit:+.2f} [{lower:+.2f}; {upper:+.2f}] |"
            )
        lines += ["", "| Прогноз | WAPE | Bias |", "|---|---:|---:|"]
        for model, result in evaluation["forecast"].items():
            lines.append(f"| {model} | {display(result['wape'], True)} | {display(result['bias'], True)} |")
        lines += ["", "| Квантиль | Pinball loss | Калибровка |", "|---|---:|---:|"]
        for level, result in evaluation["quantiles"].items():
            lines.append(f"| {level} | {display(result['pinball'])} | {display(result['calibration'], True)} |")
        for key_type, results in evaluation["slices"].items():
            lines += ["", f"| {key_type} | WAPE | Bias |", "|---|---:|---:|"]
            for group, result in results.items():
                lines.append(f"| {group} | {display(result['wape'], True)} | {display(result['bias'], True)} |")

    lines += [
        "", "## Чувствительность на валидации",
        "", f"Выбран квантиль {metrics['alpha']:.1f}.",
        "", "| Квантиль | Прибыль, ₽ | Калибровка |", "|---|---:|---:|",
    ]
    for alpha, values in metrics["sensitivity"].items():
        lines.append(f"| {alpha} | {display(values['profit'])} | {display(values['calibration'], True)} |")
    lines += ["", "## Абляция", "", "| Вариант | WAPE на валидации | WAPE на тесте |", "|---|---:|---:|"]
    for variant, values in metrics["ablation"].items():
        lines.append(f"| {variant} | {display(values['validation'], True)} | {display(values['test'], True)} |")
    rolling = metrics["rolling"]
    lines += ["", "## Скользящие окна", "", "| Неделя | WAPE |", "|---|---:|"]
    for window in rolling["windows"]:
        lines.append(f"| {window['start']} — {window['end']} | {display(window['wape'], True)} |")
    lines += [
        "",
        f"Среднее {display(rolling['mean'], True)}, стандартное отклонение {display(rolling['std'], True)}.",
    ]
    recovery = metrics["recovery"]
    lines += [
        "", "## Восстановление спроса", "",
        f"Цензурирование после 18:00. Проверено {recovery['rows']:,} строк.",
        "", "| Вариант | MAPE | Bias |", "|---|---:|---:|",
    ]
    for label in ("uncorrected", "recovered"):
        values = recovery[label]
        lines.append(f"| {label} | {display(values['mape'], True)} | {display(values['bias'], True)} |")
    raw_mape, fixed_mape = recovery["uncorrected"]["mape"], recovery["recovered"]["mape"]
    if raw_mape is not None and fixed_mape is not None:
        lines += ["", "MAPE снизилась." if fixed_mape < raw_mape else "MAPE не улучшилась."]
    lines += [
        "", "## Допущения и ограничения достоверности", "",
        "- Продажи нормированы, SKU обезличены, наблюдения охватывают примерно один сезон.",
        ("- Реплей оценивает решения на данных без реальных заявок, цен и списаний. "
        "Ориентир прошлой недели — модель поведения; товар живёт один день, недопоставка не моделируется."),
        "- Дни без дефицита смещены к низкому спросу. На остальных днях спрос восстановлен.",
        "- Погода в исходных данных фактическая. Тест погодного признака оценивает демо с известной погодой.",
    ]
    write_text_atomic(reports / "report.txt", "\n".join(lines) + "\n")
