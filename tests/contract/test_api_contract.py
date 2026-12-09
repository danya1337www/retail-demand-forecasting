import csv
import io
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from autozakaz import api as api_module
from autozakaz.service import AutoOrder


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest_plugins = ("test_logging",)

RECOMMENDATION_KEYS = {
    "id", "created_at", "store", "delivery_date", "as_of", "cutoff", "sku", "category_group",
    "model_version", "reference_qty", "recommended_qty", "p50", "p80", "confidence", "reasons",
    "fallback_used", "fallback_reason", "autopilot_eligible",
}
DECISION_KEYS = {
    "id", "recommendation_id", "created_at", "user", "final_qty", "action", "delta_qty", "delta_pct",
    "comment",
}
OUTCOME_KEYS = {
    "id", "recommendation_id", "decision_id", "created_at", "actual_sales", "stockout_hours",
    "recovered_demand", "forecast_error", "recommended_sold", "recommended_waste", "recommended_short",
    "manager_sold", "manager_waste", "manager_short",
}
TOTAL_KEYS = {"sold", "waste", "short", "rows"}
EMPTY_LOG = {"recommendations_log": [], "decisions_log": [], "outcomes_log": []}


@pytest.fixture
def client(scenario):
    service, _, _ = scenario
    with TestClient(api_module.create_app(service)) as test_client:
        yield test_client


def get_recommendation(client, day, **params):
    return client.get(
        "/api/recommendation",
        params={"store": 1, "delivery_date": day.isoformat(), **params},
    )


def decision(item, action="принято", final_qty=None, comment=None):
    return {
        "recommendation_id": item["id"],
        "final_qty": item["recommended_qty"] if final_qty is None else final_qty,
        "action": action,
        "comment": comment,
    }


def post_decision(client, item, **kwargs):
    return client.post("/api/decisions", json={"items": [decision(item, **kwargs)]})


def assert_validation_error(response, expected_locations):
    assert response.status_code == 422, response.text
    body = response.json()
    assert set(body) == {"detail"}
    assert isinstance(body["detail"], list)
    locations = {tuple(error["loc"]) for error in body["detail"]}
    assert set(expected_locations) <= locations
    for error in body["detail"]:
        assert {"type", "loc", "msg", "input"} <= set(error)


def test_public_api_route_and_method_set_contract(client):
    actual = Counter(
        (route.path, method)
        for route in client.app.routes
        if route.path.startswith("/api")
        for method in route.methods
    )
    expected = Counter({
        ("/api/health", "GET"): 1,
        ("/api/stores", "GET"): 1,
        ("/api/recommendation", "GET"): 1,
        ("/api/decisions", "POST"): 1,
        ("/api/log", "GET"): 1,
        ("/api/log/export", "GET"): 1,
        ("/api/review", "GET"): 1,
        ("/api/metrics", "GET"): 1,
        ("/api/metrics/export", "GET"): 1,
    })
    assert actual == expected


def test_health_response_contract(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "model_version": "20240201"}


def test_stores_response_contract(client):
    response = client.get("/api/stores")
    assert response.status_code == 200
    assert response.json() == {
        "stores": [1],
        "as_of": "2024-02-12",
        "demo": True,
        "delivery_date": "2024-02-15",
        "first_delivery": "2024-02-04",
        "last_delivery": "2024-02-20",
        "lead_days": 3,
    }


def test_static_root_asset_and_missing_file_contract(client):
    root = client.get("/")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith("text/html")
    assert "<title>Прогноз спроса</title>" in root.text
    assert 'id="root"' in root.text


    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', root.text)
    assert assets, "index.html должен ссылаться на собранные ассеты /assets/..."
    for path in assets:
        asset = client.get(path)
        assert asset.status_code == 200, path
        media_type = asset.headers["content-type"].split(";")[0]
        assert media_type in {"text/css", "text/javascript", "application/javascript"}, (path, media_type)

    missing = client.get("/missing-contract-file.js")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/json")
    assert missing.json() == {"detail": "Not Found"}


def test_security_headers_and_cache_policy(client):
    html = client.get("/")
    assert html.headers["x-content-type-options"] == "nosniff"
    assert html.headers["referrer-policy"] == "no-referrer"
    assert html.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in html.headers["content-security-policy"]
    assert html.headers["cache-control"] == "no-cache"

    assert client.get("/api/health").headers["cache-control"] == "no-store"

    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html.text)
    assert assets, "index.html должен ссылаться на собранные ассеты"
    asset = client.get(assets[0])
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_recommendation_response_and_item_schema(client, scenario):
    _, _, day = scenario
    response = get_recommendation(client, day)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items", "latest_decisions", "weather_enabled"}
    assert body["latest_decisions"] == {}
    assert body["weather_enabled"] is False
    assert len(body["items"]) == 1

    item = body["items"][0]
    assert set(item) == RECOMMENDATION_KEYS
    assert item["id"] > 0
    assert item["store"] == 1
    assert item["delivery_date"] == day.isoformat()
    assert item["as_of"] == item["cutoff"] == "2024-02-11T12:00:00+10:00"
    assert item["model_version"] == "20240201"
    assert item["p50"] <= item["p80"]
    assert item["recommended_qty"] >= 0
    assert item["confidence"] in {"высокая", "средняя", "низкая"}
    assert isinstance(item["reasons"], list)
    assert all(isinstance(reason, str) for reason in item["reasons"])
    assert isinstance(item["fallback_used"], bool)
    assert isinstance(item["autopilot_eligible"], bool)
    assert datetime.fromisoformat(item["created_at"]).tzinfo is not None


def test_recommendation_reuses_logged_item_and_exposes_latest_decision(client, scenario):
    _, _, day = scenario
    first = get_recommendation(client, day).json()["items"][0]
    accepted = post_decision(client, first).json()["items"][0]
    edited = post_decision(
        client, first, action="изменено", final_qty=first["recommended_qty"] - 2,
    ).json()["items"][0]

    second_response = get_recommendation(client, day)
    assert second_response.status_code == 200
    second = second_response.json()
    assert second["items"][0]["id"] == first["id"]
    assert second["items"][0]["created_at"] == first["created_at"]
    assert set(second["latest_decisions"]) == {str(first["sku"])}
    latest = second["latest_decisions"][str(first["sku"])]
    assert set(latest) == DECISION_KEYS
    assert latest["id"] == edited["id"]
    assert latest["id"] != accepted["id"]
    assert latest["action"] == "изменено"
    assert latest["final_qty"] == first["recommended_qty"] - 2

    history = client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json()
    assert [row["id"] for row in history["decisions_log"]] == [accepted["id"], edited["id"]]


@pytest.mark.parametrize(
    ("params", "status", "detail"),
    [
        ({"store": 999}, 404, "Точка отсутствует"),
        ({"as_of": "2024-01-31"}, 422, "На эту дату расчёта ещё не было доступной версии модели"),
    ],
    ids=["unknown-store", "model-not-yet-available"],
)
def test_recommendation_domain_errors(client, scenario, params, status, detail):
    _, _, day = scenario
    query = {"store": 1, "delivery_date": day.isoformat(), **params}
    response = client.get("/api/recommendation", params=query)
    assert response.status_code == status
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    ("path", "kwargs", "locations"),
    [
        ("/api/recommendation", {}, [("query", "store"), ("query", "delivery_date")]),
        (
            "/api/recommendation",
            {"params": {"store": "not-an-int", "delivery_date": "not-a-date"}},
            [("query", "store"), ("query", "delivery_date")],
        ),
        ("/api/log", {}, [("query", "store"), ("query", "date")]),
        ("/api/review", {}, [("query", "store"), ("query", "date")]),
        (
            "/api/review",
            {"params": {"store": 1, "date": "2024-02-14", "as_of": "bad-date"}},
            [("query", "as_of")],
        ),
        ("/api/metrics", {"params": {"as_of": "bad-date"}}, [("query", "as_of")]),
    ],
    ids=[
        "recommendation-required", "recommendation-types", "log-required", "review-required",
        "review-as-of", "metrics-as-of",
    ],
)
def test_get_request_validation_contract(client, path, kwargs, locations):
    assert_validation_error(client.get(path, **kwargs), locations)


@pytest.mark.parametrize("payload", [{}, {"items": []}], ids=["missing-items", "empty-items"])
def test_decision_collection_validation_contract(client, payload):
    assert_validation_error(client.post("/api/decisions", json=payload), [("body", "items")])


@pytest.mark.parametrize(
    ("override", "location"),
    [
        ({"recommendation_id": 0}, ("body", "items", 0, "recommendation_id")),
        ({"final_qty": -0.01}, ("body", "items", 0, "final_qty")),
        ({"action": "неизвестное действие"}, ("body", "items", 0, "action")),
        ({"comment": "x" * 2001}, ("body", "items", 0, "comment")),
    ],
    ids=["positive-id", "nonnegative-quantity", "action-literal", "comment-length"],
)
def test_decision_item_validation_contract(client, scenario, override, location):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    payload = decision(item) | override
    response = client.post("/api/decisions", json={"items": [payload]})
    assert_validation_error(response, [location])


def test_empty_history_is_an_empty_successful_recommendation(scenario):
    service, daily, day = scenario
    daily = daily.loc[daily.date >= pd.Timestamp("2024-02-01")].copy()
    service = AutoOrder(daily, service.releases, service.journal)
    with TestClient(api_module.create_app(service)) as client:
        response = get_recommendation(client, day, as_of="2024-02-01")
        assert response.status_code == 200, response.text
        assert response.json() == {"items": [], "latest_decisions": {}, "weather_enabled": False}
        assert client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json() == EMPTY_LOG


@pytest.mark.parametrize(
    ("action", "quantity_rule", "expected_user"),
    [
        ("принято", "same", "менеджер"),
        ("изменено", "minus-two", "менеджер"),
        ("отклонено", "zero", "менеджер"),
        ("принято автоматически", "same", "авто"),
    ],
)
def test_decision_success_response_and_order_csv_contract(
    client, scenario, action, quantity_rule, expected_user,
):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    recommended = item["recommended_qty"]
    quantity = {"same": recommended, "minus-two": recommended - 2, "zero": 0}[quantity_rule]
    response = post_decision(client, item, action=action, final_qty=quantity, comment="contract")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items", "csv"}
    assert len(body["items"]) == 1

    saved = body["items"][0]
    expected_delta = 0.0 if quantity_rule == "same" else round(quantity - recommended, 8)
    assert set(saved) == DECISION_KEYS | {"sku"}
    assert saved["id"] > 0
    assert saved["recommendation_id"] == item["id"]
    assert saved["sku"] == item["sku"]
    assert saved["user"] == expected_user
    assert saved["action"] == action
    assert saved["final_qty"] == quantity
    assert saved["delta_qty"] == expected_delta
    assert saved["delta_pct"] == pytest.approx(100 * expected_delta / recommended)
    assert saved["comment"] == "contract"
    assert datetime.fromisoformat(saved["created_at"]).tzinfo is not None

    rows = list(csv.reader(io.StringIO(body["csv"]), delimiter=";"))
    assert rows[0] == ["Номенклатура", "Количество"]
    assert len(rows) == 2
    assert rows[1][0] == str(item["sku"])
    assert float(rows[1][1]) == quantity


@pytest.mark.parametrize(
    ("action", "quantity_rule", "detail"),
    [
        ("принято", "plus-one", "При принятии количество должно совпадать с рекомендацией"),
        (
            "принято автоматически", "plus-one",
            "При принятии количество должно совпадать с рекомендацией",
        ),
        ("изменено", "same", "При изменении количество должно отличаться от рекомендации"),
        ("отклонено", "same", "При отклонении количество должно быть равно нулю"),
    ],
)
def test_decision_action_quantity_rules_and_failed_write_isolation(
    client, scenario, action, quantity_rule, detail,
):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    quantity = item["recommended_qty"] + (1 if quantity_rule == "plus-one" else 0)
    response = post_decision(client, item, action=action, final_qty=quantity)
    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    history = client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json()
    assert history["decisions_log"] == []


def test_decision_equality_tolerance_is_shared_by_accept_and_edit(client, scenario):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    almost_equal = item["recommended_qty"] + 5e-9

    accepted = post_decision(client, item, final_qty=almost_equal)
    assert accepted.status_code == 200
    saved = accepted.json()["items"][0]
    assert saved["final_qty"] == pytest.approx(almost_equal)
    assert saved["delta_qty"] == saved["delta_pct"] == 0.0

    edited = post_decision(client, item, action="изменено", final_qty=almost_equal)
    assert edited.status_code == 422
    assert edited.json() == {"detail": "При изменении количество должно отличаться от рекомендации"}
    history = client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json()
    assert len(history["decisions_log"]) == 1


def test_autopilot_requires_eligible_recommendation(scenario):
    service, daily, day = scenario
    short_history = daily.loc[daily.date >= pd.Timestamp("2024-01-25")].copy()
    service = AutoOrder(short_history, service.releases, service.journal)
    with TestClient(api_module.create_app(service)) as client:
        response = get_recommendation(client, day, as_of="2024-02-01")
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        assert item["fallback_used"] is True
        assert item["autopilot_eligible"] is False

        rejected = post_decision(client, item, action="принято автоматически")
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": "Строка требует ручного подтверждения"}
        history = client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json()
        assert history["decisions_log"] == []


def test_unknown_recommendation_returns_404_and_rolls_back_whole_batch(client, scenario):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    missing_id = item["id"] + 99999
    response = client.post("/api/decisions", json={"items": [
        decision(item),
        {"recommendation_id": missing_id, "final_qty": 1, "action": "изменено"},
    ]})
    assert response.status_code == 404
    assert response.json() == {"detail": f"Рекомендация {missing_id} отсутствует"}
    history = client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json()
    assert history["decisions_log"] == []


def test_batch_rejects_duplicate_delivery_sku_across_recommendation_versions(client, scenario):
    _, _, day = scenario
    first = get_recommendation(client, day, as_of="2024-02-10").json()["items"][0]
    second = get_recommendation(client, day, as_of="2024-02-11").json()["items"][0]
    assert first["id"] != second["id"]
    assert (first["store"], first["delivery_date"], first["sku"]) == (
        second["store"], second["delivery_date"], second["sku"],
    )

    response = client.post("/api/decisions", json={"items": [decision(first), decision(second)]})
    assert response.status_code == 422
    assert response.json() == {"detail": "В заявке с одной поставкой разрешена одна запись на товар"}
    history = client.get("/api/log", params={"store": 1, "date": day.isoformat()}).json()
    assert len(history["recommendations_log"]) == 2
    assert history["decisions_log"] == []


def test_log_and_review_empty_results_are_not_store_lookup_errors(client, scenario):
    _, _, day = scenario
    params = {"store": 999, "date": day.isoformat()}
    log = client.get("/api/log", params=params)
    assert log.status_code == 200
    assert log.json() == EMPTY_LOG

    review = client.get("/api/review", params=params | {"as_of": "2024-02-15"})
    assert review.status_code == 200
    assert review.json() == {"items": [], "totals": {}, "pending": False}


def test_completed_review_log_and_export_preserve_ids_and_distinct_shapes(client, scenario):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    saved = post_decision(client, item).json()["items"][0]
    params = {"store": 1, "date": day.isoformat()}

    pending = client.get("/api/review", params=params)
    assert pending.status_code == 200
    assert pending.json() == {"items": [], "totals": {}, "pending": True}

    completed = client.get("/api/review", params=params | {"as_of": "2024-02-15"})
    assert completed.status_code == 200, completed.text
    review = completed.json()
    assert set(review) == {"items", "totals", "pending"}
    assert review["pending"] is False
    assert len(review["items"]) == 1
    reviewed = review["items"][0]
    assert set(reviewed) == {"recommendation", "decision", "outcome"}
    assert reviewed["recommendation"]["id"] == item["id"]
    assert reviewed["decision"]["id"] == saved["id"]
    assert reviewed["outcome"]["recommendation_id"] == item["id"]
    assert reviewed["outcome"]["decision_id"] == saved["id"]
    assert set(review["totals"]) == {"recommended", "manager", "reference"}
    for total in review["totals"].values():
        assert set(total) == TOTAL_KEYS
        assert total["rows"] == 1
    assert review["totals"]["recommended"]["sold"] == 4.0
    assert review["totals"]["manager"]["waste"] == 0.0
    assert review["totals"]["reference"]["waste"] == pytest.approx(0.4)

    history_response = client.get("/api/log", params=params)
    assert history_response.status_code == 200
    history = history_response.json()
    assert set(history) == set(EMPTY_LOG)
    assert [len(history[name]) for name in ("recommendations_log", "decisions_log", "outcomes_log")] == [1, 1, 1]
    logged_recommendation = history["recommendations_log"][0]
    assert set(logged_recommendation) == RECOMMENDATION_KEYS | {"features"}
    assert "features_json" not in logged_recommendation
    assert isinstance(logged_recommendation["features"], dict)
    assert set(history["decisions_log"][0]) == DECISION_KEYS
    assert set(history["outcomes_log"][0]) == OUTCOME_KEYS
    assert history["outcomes_log"][0]["decision_id"] == saved["id"]

    exported = client.get("/api/log/export")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert exported.headers["content-disposition"] == 'attachment; filename="autozakaz-log.csv"'
    assert exported.content.startswith(b"\xef\xbb\xbf")
    reader = csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig")))
    assert reader.fieldnames[0] == "table"
    assert "features_json" in reader.fieldnames
    assert "features" not in reader.fieldnames
    rows = list(reader)
    assert [row["table"] for row in rows] == ["recommendations_log", "decisions_log", "outcomes_log"]
    assert rows[0]["id"] == str(item["id"])
    assert rows[1]["recommendation_id"] == str(item["id"])
    assert rows[2]["decision_id"] == str(saved["id"])

    report_day = day.isoformat()
    filtered = client.get("/api/log/export", params={"units": "pieces", "start": report_day, "end": report_day})
    assert filtered.status_code == 200
    assert report_day in filtered.headers["content-disposition"]
    monthly_rows = list(csv.DictReader(io.StringIO(filtered.content.decode("utf-8-sig"))))
    assert [row["table"] for row in monthly_rows] == ["recommendations_log", "decisions_log", "outcomes_log"]
    excluded = client.get("/api/log/export", params={"units": "pieces", "start": "2024-01-01", "end": "2024-01-31"})
    assert excluded.status_code == 200
    assert list(csv.DictReader(io.StringIO(excluded.content.decode("utf-8-sig")))) == []


@pytest.mark.parametrize("store", [0, -1, 2**63])
def test_review_store_is_bounded_like_other_operations(client, store):
    response = client.get("/api/review", params={"store": store, "date": "2024-02-12"})
    assert response.status_code == 422, response.text


def test_review_without_decision_omits_manager_totals(client, scenario):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    response = client.get("/api/review", params={
        "store": 1, "date": day.isoformat(), "as_of": "2024-02-15",
    })
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["pending"] is False
    assert set(review["totals"]) == {"recommended", "reference"}
    assert len(review["items"]) == 1
    reviewed = review["items"][0]
    assert reviewed["recommendation"]["id"] == item["id"]
    assert reviewed["decision"] is None
    assert reviewed["outcome"]["decision_id"] is None
    assert reviewed["outcome"]["manager_sold"] is None
    assert reviewed["outcome"]["manager_waste"] is None
    assert reviewed["outcome"]["manager_short"] is None


def test_metrics_merges_report_and_empty_journal_contract(client, monkeypatch, tmp_path):
    (tmp_path / "metrics.json").write_text('{"report_marker": {"kept": true}}', encoding="utf-8")
    monkeypatch.setattr(api_module, "REPORTS", tmp_path)
    response = client.get("/api/metrics", params={"as_of": "2024-02-15"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"report_marker", "model_version", "generated_at", "journal"}
    assert body["report_marker"] == {"kept": True}
    assert body["model_version"] == "20240201"
    assert datetime.fromisoformat(body["generated_at"]).tzinfo is not None
    assert body["journal"] == {
        "decisions": 0,
        "acceptance_rate": None,
        "average_edit": None,
        "up_rate": None,
        "down_rate": None,
        "forecast_rows": 0,
        "wape_14d": None,
        "test_wape": 0.05,
        "date_from": "2024-02-01",
        "date_to_exclusive": "2024-02-15",
        "warning": False,
    }


def journal_count(service):
    with service.journal.connect() as db:
        return db.execute("SELECT count(*) FROM recommendations_log").fetchone()[0]


def break_journal(service):
    service.journal.path = service.journal.path.parent / "missing" / "app.db"


def test_delivery_window_boundaries_are_accepted(client, scenario):
    service, _, _ = scenario
    deliveries = (service.first_delivery, service.clock() + timedelta(days=3))
    for delivery in deliveries:
        response = get_recommendation(client, delivery)
        assert response.status_code == 200, response.text
    service.check_delivery(service.last_delivery)


@pytest.mark.parametrize("delivery", ["0001-01-01", "9999-12-31"], ids=["too-early", "too-late"])
def test_delivery_outside_data_window_is_422_and_not_logged(client, scenario, delivery):
    service, _, day = scenario
    before = journal_count(service)
    response = client.get(
        "/api/recommendation",
        params={"store": 1, "delivery_date": delivery},
    )
    assert response.status_code == 422, response.text
    assert "Дата поставки вне доступного окна" in response.json()["detail"]
    assert journal_count(service) == before


@pytest.mark.parametrize("store", [0, -1, 2**63], ids=["zero", "negative", "sqlite-overflow"])
def test_store_out_of_range_is_422_for_recommendation_and_log(client, scenario, store):
    _, _, day = scenario
    requests = [
        ("/api/recommendation", {"store": store, "delivery_date": day.isoformat()}),
        ("/api/log", {"store": store, "date": day.isoformat()}),
    ]
    for path, params in requests:
        assert_validation_error(client.get(path, params=params), [("query", "store")])


@pytest.mark.parametrize("as_of", ["0001-01-01", "2030-01-01"], ids=["before-history", "after-clock"])
def test_recommendation_as_of_outside_window_is_422_and_not_logged(client, scenario, as_of):
    service, _, day = scenario
    before = journal_count(service)
    response = get_recommendation(client, day, as_of=as_of)
    assert response.status_code == 422, response.text
    assert "Дата расчёта" in response.json()["detail"]
    assert journal_count(service) == before


@pytest.mark.parametrize("as_of", ["0001-01-01", "2030-01-01"], ids=["before-history", "after-data"])
def test_review_and_metrics_as_of_outside_demo_window_are_422(client, scenario, as_of):
    _, _, day = scenario
    review = client.get(
        "/api/review", params={"store": 1, "date": day.isoformat(), "as_of": as_of},
    )
    assert review.status_code == 422, review.text
    assert "Дата расчёта" in review.json()["detail"]

    metrics = client.get("/api/metrics", params={"as_of": as_of})
    assert metrics.status_code == 422, metrics.text
    assert "Дата расчёта" in metrics.json()["detail"]


def test_live_review_and_metrics_reject_as_of_instead_of_ignoring_it(scenario):
    service, daily, day = scenario
    live = AutoOrder(daily, service.releases, service.journal, demo=False)
    live.close_days = lambda before=None: 0
    with TestClient(api_module.create_app(live)) as client:
        review = client.get(
            "/api/review", params={"store": 1, "date": day.isoformat(), "as_of": "2024-02-15"},
        )
        metrics = client.get("/api/metrics", params={"as_of": "2024-02-15"})
    for response in (review, metrics):
        assert response.status_code == 422, response.text
        assert "только в демо-режиме" in response.json()["detail"]


@pytest.mark.parametrize(
    "comment",
    ["=1+1", "+1+1", "-1+1", "@SUM(A1)", "\tcommand", "\rcommand"],
    ids=["equals", "plus", "minus", "at", "tab", "carriage-return"],
)
def test_log_export_escapes_csv_formula_prefixes(client, scenario, comment):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    assert post_decision(client, item, comment=comment).status_code == 200

    exported = client.get("/api/log/export")
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    comments = [row["comment"] for row in rows if row["table"] == "decisions_log"]
    assert comments == ["'" + comment]


def test_decision_csv_keeps_numeric_values_without_comment_escaping(client, scenario):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    response = post_decision(client, item, comment="=1+1")
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.json()["csv"]), delimiter=";"))
    assert rows == [["Номенклатура", "Количество"], [str(item["sku"]), str(item["recommended_qty"])]]


def test_health_reports_unavailable_journal_as_503(client, scenario):
    service, _, _ = scenario
    break_journal(service)
    response = client.get("/api/health")
    assert response.status_code == 503, response.text
    body = response.json()
    assert body["status"] == "error"
    assert "Журнал недоступен" in body["detail"]


def test_journal_errors_are_503_in_every_api_route(client, scenario):
    service, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    break_journal(service)
    requests = [
        ("get", "/api/recommendation", {"store": 1, "delivery_date": day.isoformat()}),
        ("post", "/api/decisions", {"items": [decision(item)]}),
        ("get", "/api/log", {"store": 1, "date": day.isoformat()}),
        ("get", "/api/log/export", None),
        ("get", "/api/review", {"store": 1, "date": day.isoformat(), "as_of": "2024-02-15"}),
        ("get", "/api/metrics", {"as_of": "2024-02-15"}),
    ]
    for method, path, params in requests:
        response = (
            client.get(path, params=params) if method == "get"
            else client.post(path, json=params)
        )
        assert response.status_code == 503, (path, response.text)
        assert "Журнал недоступен" in response.json()["detail"]


def test_decision_batch_above_limit_is_422(client, scenario):
    _, _, day = scenario
    item = get_recommendation(client, day).json()["items"][0]
    response = client.post("/api/decisions", json={"items": [decision(item)] * 501})
    assert_validation_error(response, [("body", "items")])


def test_metrics_without_report_returns_only_journal(client, monkeypatch, tmp_path):
    monkeypatch.setattr(api_module, "REPORTS", tmp_path)
    response = client.get("/api/metrics", params={"as_of": "2024-02-15"})
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"journal"}


def test_metrics_keeps_report_version_and_generated_at(client, monkeypatch, tmp_path):
    (tmp_path / "metrics.json").write_text(
        '{"model_version": "report-version", "generated_at": "2024-01-01T00:00:00+10:00"}',
        encoding="utf-8",
    )
    monkeypatch.setattr(api_module, "REPORTS", tmp_path)
    response = client.get("/api/metrics", params={"as_of": "2024-02-15"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["model_version"] == "report-version"
    assert body["generated_at"] == "2024-01-01T00:00:00+10:00"


def test_metrics_with_corrupt_report_is_not_masked(scenario, monkeypatch, tmp_path):
    (tmp_path / "metrics.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(api_module, "REPORTS", tmp_path)
    service, _, _ = scenario
    with TestClient(api_module.create_app(service), raise_server_exceptions=False) as client:
        response = client.get("/api/metrics", params={"as_of": "2024-02-15"})
    assert response.status_code == 500


def test_woff2_fonts_keep_their_mime_type(client):
    fonts = sorted((api_module.FRONTEND / "fonts").glob("*.woff2"))
    assert fonts, "в собранном frontend/dist должны быть woff2-шрифты"
    response = client.get(f"/fonts/{fonts[0].name}")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].split(";")[0] == "font/woff2"


def test_results_csv_is_separate_from_order_log(client, monkeypatch, tmp_path):
    monkeypatch.setattr(client.app.state, "reports_dir", lambda: tmp_path)
    assert client.get("/api/metrics/export").status_code == 404

    name = "order-replay-" + "0" * 24 + ".csv"
    (tmp_path / name).write_text("\ufeffdate;policy;profit_rub\n2025-06-01;autozakaz;175\n", encoding="utf-8")
    (tmp_path / "metrics.json").write_text(json.dumps({
        "monthly": {"start": "2025-06-01", "end": "2025-06-30", "replay_csv": name}
    }))
    result = client.get("/api/metrics/export")
    assert result.status_code == 200
    assert "autozakaz-results-2025-06-01_2025-06-30.csv" in result.headers["content-disposition"]
    assert result.content.decode("utf-8-sig").splitlines()[1] == "2025-06-01;autozakaz;175"
