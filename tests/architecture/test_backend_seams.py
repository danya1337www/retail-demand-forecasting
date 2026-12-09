import ast
from collections import Counter
from pathlib import Path

from autozakaz import api
from autozakaz.cli import Release as CliRelease
from autozakaz.cli import load_daily as cli_load_daily
from autozakaz.cli import load_releases as cli_load_releases
from autozakaz.cli import publish as cli_publish
from autozakaz.models import Release
from autozakaz.repository import Journal, load_daily, load_releases, publish
from autozakaz.schema import RecommendationResponse
from autozakaz.service import AutoOrder
from autozakaz.service import Journal as ServiceJournal

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "api" / "src" / "autozakaz"
ROUTES = {
    "/api/health": frozenset({"GET"}),
    "/api/stores": frozenset({"GET"}),
    "/api/recommendation": frozenset({"GET"}),
    "/api/decisions": frozenset({"POST"}),
    "/api/log": frozenset({"GET"}),
    "/api/log/export": frozenset({"GET"}),
    "/api/review": frozenset({"GET"}),
    "/api/metrics": frozenset({"GET"}),
    "/api/metrics/export": frozenset({"GET"}),
}


def imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                yield node.module
            else:
                yield from (alias.name for alias in node.names)


def test_service_and_ml_do_not_depend_on_interface_or_cli():
    for name in ("service", "models", "features", "recovery", "evaluate"):
        imported = set(imports(PACKAGE / f"{name}.py"))
        assert not imported & {"fastapi", "uvicorn", "api", ".api", "cli", ".cli"}
        assert not any(item.lstrip(".").startswith("routers") for item in imported)


def test_sqlite_and_duckdb_adapters_are_isolated():
    for path in PACKAGE.rglob("*.py"):
        imported = set(imports(path))
        if path.name == "repository.py":
            assert "sqlite3" in imported
        else:
            assert "sqlite3" not in imported
            text = path.read_text(encoding="utf-8")
            assert "PRAGMA journal_mode=WAL" not in text
            assert "CREATE TABLE IF NOT EXISTS recommendations_log" not in text
        if path.name == "data_frn.py":
            assert "duckdb" in imported
        else:
            assert "duckdb" not in imported


def test_runtime_sql_and_journal_access_stay_behind_repository():
    paths = [PACKAGE / "api.py", PACKAGE / "service.py", *(PACKAGE / "routers").glob("*.py")]
    for path in paths:
        assert "sqlite3" not in set(imports(path))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        assert not any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"execute", "executemany", "executescript"}
            for node in ast.walk(tree)
        )
        if path != PACKAGE / "service.py":
            assert not any(
                isinstance(node, ast.Attribute) and node.attr == "journal"
                for node in ast.walk(tree)
            )


def test_http_handlers_do_not_read_metric_reports():
    for path in (PACKAGE / "routers").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        assert not any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"read_text", "read_bytes"}
            for node in ast.walk(tree)
        )


def api_route_counts(app):
    return Counter(
        (route.path, method)
        for route in app.routes
        if route.path.startswith("/api")
        for method in route.methods
    )


def test_public_routes_openapi_and_static_mount_order():
    app = api.create_app()
    expected = Counter({(path, method): 1 for path, methods in ROUTES.items() for method in methods})
    assert api_route_counts(app) == expected
    assert app.openapi()["paths"].keys() == ROUTES.keys()
    assert app.routes[-1].name == "web"


def test_route_guard_detects_duplicate_registration():
    app = api.create_app()
    expected = api_route_counts(app)
    health = next(route for route in app.routes if route.path == "/api/health")
    app.routes.append(health)
    assert api_route_counts(app) != expected
    assert api_route_counts(app)[("/api/health", "GET")] == 2


def test_legacy_imports_and_autozakaz_facades_remain_compatible():
    assert CliRelease is Release
    assert ServiceJournal is Journal
    assert cli_load_daily is load_daily
    assert cli_load_releases is load_releases
    assert cli_publish is publish
    assert api.RecommendationResponse is RecommendationResponse
    for name in ("recommendation", "recommend", "decide", "history", "export_log", "review", "metrics"):
        assert callable(getattr(AutoOrder, name))
