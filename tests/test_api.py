from fastapi.testclient import TestClient

from autozakaz.api import create_app

pytest_plugins = ("test_logging",)


def test_journal_api(scenario):
    service, _, day = scenario
    with TestClient(create_app(service)) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/").status_code == 200
        params = {"store": 1, "date": day.isoformat()}
        response = client.get("/api/recommendation", params={"store": 1, "delivery_date": day.isoformat()})
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        request = {"recommendation_id": item["id"], "final_qty": item["recommended_qty"], "action": "принято"}
        assert client.post("/api/decisions", json={"items": [request]}).status_code == 200
        bad_id = {"recommendation_id": item["id"] + 1, "final_qty": 3, "action": "изменено"}
        assert client.post("/api/decisions", json={"items": [request, bad_id]}).status_code == 404
        assert len(client.get("/api/log", params=params).json()["decisions_log"]) == 1
        assert client.get("/api/review", params=params).json()["pending"]
        review = client.get("/api/review", params=params | {"as_of": "2024-02-15"}).json()
        assert review["items"][0]["outcome"]["actual_sales"] == 4.0
        assert review["totals"]["manager"]["rows"] == 1
        metrics = client.get("/api/metrics", params={"as_of": "2024-02-15"}).json()["journal"]
        assert metrics["acceptance_rate"] == 1
        assert metrics["wape_14d"] == 0
        export = client.get("/api/log/export")
        assert "text/csv" in export.headers["content-type"]
        assert "outcomes_log" in export.text


def test_metrics_in_pieces_read_only_decisions(scenario):
    service, _, day = scenario
    service.export_log = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("полная выгрузка журнала для сводки не нужна")
    )
    with TestClient(create_app(service)) as client:
        response = client.get("/api/recommendation", params={"store": 1, "delivery_date": day.isoformat()})
        item = response.json()["items"][0]
        assert client.post("/api/decisions", json={"items": [
            {"recommendation_id": item["id"], "final_qty": item["recommended_qty"], "action": "принято"},
        ]}).status_code == 200
        journal = client.get("/api/metrics", headers={"x-autozakaz-units": "pieces"}).json()["journal"]
        assert journal["decisions"] == 1
        assert journal["acceptance_rate"] == 1
        assert journal["average_edit"] is None
