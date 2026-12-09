import pytest
from fastapi.testclient import TestClient

from autozakaz import api as api_module
from autozakaz.config import Settings


def test_api_can_be_created_without_built_frontend(monkeypatch, tmp_path):
    monkeypatch.setattr(api_module, "FRONTEND", tmp_path / "dist")
    app = api_module.create_app()
    assert app.routes[-1].name == "web"


def test_missing_models_is_fatal_at_startup(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        artifacts_dir=tmp_path / "artifacts",
        reports_dir=tmp_path / "reports",
    )
    app = api_module.create_app(settings=settings)
    with pytest.raises(RuntimeError, match="Сначала запустите"):
        with TestClient(app):
            pass
