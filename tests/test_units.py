import ast
import json
import os
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from autozakaz.api import confidence_context, previous_sale_stockouts
from autozakaz.evaluate import (
    choose_portfolio_order_pct,
    last_complete_month,
    portfolio_orders,
    select_cap_skus,
    volume_report,
)
from autozakaz.repository import report_needs_refresh, report_source_files
from autozakaz.units import PieceScale, piece_scale, recommendation_in_pieces


def item(**overrides):
    return {
        "sku": 3, "category_group": 2, "reference_qty": 1.65, "recommended_qty": 1.25,
        "p50": 2.0, "p80": 0.25, "confidence": "средняя", "fallback_used": False,
        "fallback_reason": None, **overrides,
    }


def test_scale_uses_median_per_series_before_training_cutoff():
    daily = pd.DataFrame({
        "store": [1, 1, 1, 1, 2, 2], "sku": [1, 1, 1, 1, 1, 1],
        "date": pd.to_datetime(["2024-01-01"] * 3 + ["2024-01-02"] * 3),
        "sold": [0, 1, 3, 0, 6, 8],
    })
    scale = piece_scale(daily, "2024-01-03")
    assert scale.factor == 4 / 4.5
    assert piece_scale(daily, "2024-01-02").factor == 2
    assert piece_scale(daily, "2024-01-03", demo=False).factor == 1


def test_piece_outputs_are_nonnegative_integers_and_range_covers_recommendation():
    scale = PieceScale(2)
    assert scale.to_pieces([-2, 0, 0.24, 0.25, 0.75]).tolist() == [0, 0, 0, 1, 2]
    for raw in (item(), item(recommended_qty=-1, p50=-1, p80=-1), item(
        name="Тестовый товар", group="Тестовая группа", fallback_used=True, fallback_reason="история короче 14 дней",
    )):
        result = recommendation_in_pieces(raw, scale)
        for field in ("reference_qty", "recommended_qty", "p50", "p80"):
            assert type(result[field]) is int and result[field] >= 0
        assert result["p50"] <= result["recommended_qty"] <= result["p80"]
    assert result["name"] == "Тестовый товар" and result["group"] == "Тестовая группа"
    assert result["recommended_qty"] == result["reference_qty"]
    assert result["confidence"] == "низкая"


def test_only_to_pieces_multiplies_by_factor():
    source = Path(__file__).resolve().parents[1] / "api" / "src" / "autozakaz"
    matches = []
    for module in source.rglob("*.py"):
        for func in ast.walk(ast.parse(module.read_text())):
            if not isinstance(func, ast.FunctionDef):
                continue
            for node in ast.walk(func):
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
                    if any(isinstance(child, ast.Attribute) and child.attr == "factor" for child in ast.walk(node)):
                        matches.append((module.name, func.name))
    assert matches == [("units.py", "to_pieces")]


def test_recommendations_have_neutral_labels():
    recommendation = recommendation_in_pieces(item(store=3, sku=834, category_group=0), PieceScale(2))
    assert recommendation["name"] == "Товар 834"
    assert recommendation["group"] == "Категория 0"


def test_reference_stockout_is_from_the_matching_day_and_known_at_order_time():
    daily = pd.DataFrame({
        "date": pd.to_datetime(["2024-06-18", "2024-06-19", "2024-06-19"]),
        "sku": [834, 834, 835], "stockout_hours": [1, 15, 0],
    })
    assert previous_sale_stockouts(daily, date(2024, 6, 26), date(2024, 6, 23)) == {834: 15}
    assert previous_sale_stockouts(daily, date(2024, 6, 26), date(2024, 6, 19)) == {}


def test_confidence_context_uses_unrounded_model_estimates():
    context = confidence_context(item(p50=5.358561617, p80=7.595923741), {"age": 87.0})
    assert context == {
        "history_days": 87, "required_history_days": 28, "upper_gap_pct": 41.8,
        "max_upper_gap_pct": 30, "within_upper_gap": False,
    }
    assert confidence_context(item(p50=0, p80=0), {})["upper_gap_pct"] is None
    assert confidence_context(item(p50=10, p80=13), {"age": 28})["within_upper_gap"] is True


def test_last_complete_month_skips_partial_month_and_calendar_gaps():
    dates = pd.Series(pd.date_range("2024-05-01", "2024-07-02"))
    assert last_complete_month(dates) == (pd.Timestamp("2024-06-01"), pd.Timestamp("2024-06-30"))
    assert last_complete_month(dates[dates.ne("2024-06-15")]) == (
        pd.Timestamp("2024-05-01"), pd.Timestamp("2024-05-31"),
    )


def test_monthly_volume_is_a_sum_and_manager_uses_matching_rows_only(tmp_path):
    start, end = pd.Timestamp("2024-06-01"), pd.Timestamp("2024-06-30")
    daily = pd.DataFrame({
        "date": [start, end], "store": [1, 2], "sku": [4, 4], "category_group": [7, 8],
        "stockout_flag": [False, True], "sold": [5, 4],
    }, index=[3, 5])
    saved = [{"store": 2, "sku": 4, "date": "2024-06-30", "final_qty": 6}]
    recovery = {"rows": 1, "uncorrected": {"wape": 0.4}, "recovered": {"wape": 0.2}}
    report = volume_report(
        daily, start, end, [5, 6], [3, 7], [5, 8], PieceScale(1), saved, recovery, pd.Timestamp("2024-05-19"),
        price=100, cost_share=0.3, reports_dir=tmp_path,
    )
    assert report["options"]["model"]["sold"] == 11
    assert report["options"]["model"]["waste"] == 2
    assert report["options"]["median"]["missed"] == 2
    assert report["options"]["median"]["wape"] == 3 / 11
    assert report["options"]["goal"]["missed"] == 0
    assert report["manager"]["rows"] == 1
    assert report["manager"]["options"]["model"]["sold"] == report["manager"]["options"]["manager"]["sold"] == 6
    assert report["leading_groups"]["avoided_shortage"] == {"name": "Группа 7", "pieces": 2}
    assert report["options"]["model"]["profit_rub"] == 710
    assert report["options"]["manager_plan"]["ordered"] == 9
    assert report["options"]["manager_plan"]["profit_rub"] == 630
    assert report["waste_breakdown"]["net_pieces"] == 2
    assert report["waste_breakdown"]["products"][0]["extra_waste"] == 2

    replay = pd.read_csv(tmp_path / report["replay_csv"], sep=";", decimal=",")
    for policy, key in (("baseline", "manager_plan"), ("autozakaz", "model"), ("goal", "goal")):
        selected = replay.loc[replay.policy.eq(policy)]
        assert len(selected) == report["rows"]
        for field in ("ordered", "sold", "waste", "missed", "revenue_rub", "profit_rub"):
            assert selected[field].sum() == report["options"][key][field]
    assert replay.loc[replay.stockout.eq(1), "observed_sales"].eq(4).all()


def test_cap_candidates_need_enough_improved_validation_rows():
    sku = [1] * 20 + [2] * 20 + [3] * 19 + [4] * 20
    demand = [4] * 20 + [10] * 20 + [4] * 39
    median = [4] * 59 + [0] * 20
    assert select_cap_skus(sku, demand, median, [10] * 79, PieceScale(1), price=100, cost_share=0.3) == [1]


def test_portfolio_calibration_preserves_baseline_sales_and_waste_on_validation():
    scale = PieceScale(1)
    median, demand = np.array([6.0]), np.array([6.0])
    level = np.array([8.0])
    pct = choose_portfolio_order_pct(level, median, demand, scale, price=100, cost=30)
    assert pct == 81
    assert scale.to_pieces(portfolio_orders(level, median, pct)).tolist() == [6]
    assert choose_portfolio_order_pct(np.array([10.0]), median, demand, scale, price=100, cost=30) is None


def test_report_refresh_detects_source_changes(tmp_path):
    metadata = tmp_path / "metadata.json"
    parquet = tmp_path / "daily.parquet"
    report = tmp_path / "metrics.json"
    assert not report_needs_refresh(tmp_path, tmp_path)
    metadata.write_text("{}")
    parquet.touch()
    assert report_needs_refresh(tmp_path, tmp_path)
    report.write_text(json.dumps({"source_files": report_source_files(tmp_path)}))
    assert not report_needs_refresh(tmp_path, tmp_path)
    timestamp = metadata.stat().st_mtime_ns + 1_000_000_000
    os.utime(metadata, ns=(timestamp, timestamp))
    assert report_needs_refresh(tmp_path, tmp_path)
