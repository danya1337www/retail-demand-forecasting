import sys
from pathlib import Path

import pytest
import uvicorn

from autozakaz import cli, config

ENVIRONMENT_KEYS = (
    "DATA_DIR",
    "ARTIFACTS_DIR",
    "REPORTS_DIR",
    "AUTOZAKAZ_HOST",
    "AUTOZAKAZ_PORT",
)


@pytest.fixture(autouse=True)
def clean_autozakaz_environment(monkeypatch):
    for name in ENVIRONMENT_KEYS:
        monkeypatch.delenv(name, raising=False)


def test_settings_defaults_are_rooted_in_the_project():
    settings = config.Settings.from_env()

    assert settings.data_dir == config.ROOT / "data"
    assert settings.artifacts_dir == config.ROOT / "artifacts"
    assert settings.reports_dir == config.ROOT / "reports"
    assert isinstance(settings.data_dir, Path)
    assert isinstance(settings.artifacts_dir, Path)
    assert isinstance(settings.reports_dir, Path)
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert isinstance(settings.host, str)
    assert isinstance(settings.port, int)


def test_root_points_at_repository_root_not_package_directory():
    repo_root = Path(__file__).resolve().parents[2]

    assert config.ROOT == repo_root
    assert (repo_root / "api" / "src" / "autozakaz" / "config.py").is_file()
    assert (repo_root / "frontend").is_dir()
    assert config.DATA == repo_root / "data"
    assert config.ARTIFACTS == repo_root / "artifacts"
    assert config.REPORTS == repo_root / "reports"
    assert config.FRONTEND == repo_root / "frontend" / "dist"


def test_settings_reads_all_five_environment_overrides(monkeypatch, tmp_path):
    values = {
        "DATA_DIR": tmp_path / "custom-data",
        "ARTIFACTS_DIR": tmp_path / "custom-artifacts",
        "REPORTS_DIR": tmp_path / "custom-reports",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("AUTOZAKAZ_HOST", "0.0.0.0")
    monkeypatch.setenv("AUTOZAKAZ_PORT", "18080")

    settings = config.Settings.from_env()

    assert settings.data_dir == values["DATA_DIR"]
    assert settings.artifacts_dir == values["ARTIFACTS_DIR"]
    assert settings.reports_dir == values["REPORTS_DIR"]
    assert settings.host == "0.0.0.0"
    assert settings.port == 18080


def test_settings_accepts_relative_paths_without_resolving_them(monkeypatch):
    monkeypatch.setenv("DATA_DIR", "var/data")
    monkeypatch.setenv("ARTIFACTS_DIR", "var/artifacts")
    monkeypatch.setenv("REPORTS_DIR", "var/reports")

    settings = config.Settings.from_env()

    assert settings.data_dir == Path("var/data")
    assert settings.artifacts_dir == Path("var/artifacts")
    assert settings.reports_dir == Path("var/reports")
    assert not settings.data_dir.is_absolute()
    assert not settings.artifacts_dir.is_absolute()
    assert not settings.reports_dir.is_absolute()


@pytest.mark.parametrize(
    "name",
    ["DATA_DIR", "ARTIFACTS_DIR", "REPORTS_DIR", "AUTOZAKAZ_HOST"],
)
def test_settings_empty_path_or_host_names_the_invalid_variable(monkeypatch, name):
    monkeypatch.setenv(name, "")

    with pytest.raises(ValueError, match=name):
        config.Settings.from_env()


@pytest.mark.parametrize("value", ["", "not-a-port", "0", "-1", "65536"])
def test_settings_rejects_invalid_or_out_of_range_ports(monkeypatch, value):
    monkeypatch.setenv("AUTOZAKAZ_PORT", value)

    with pytest.raises(ValueError):
        config.Settings.from_env()


@pytest.mark.parametrize("value", [1, 65535])
def test_settings_accepts_port_range_boundaries(monkeypatch, value):
    monkeypatch.setenv("AUTOZAKAZ_PORT", str(value))

    assert config.Settings.from_env().port == value


def run_serve(monkeypatch, *arguments):
    calls = []
    monkeypatch.setattr(sys, "argv", ["autozakaz", *arguments])
    monkeypatch.setattr(
        uvicorn,
        "run",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    cli.main()

    assert len(calls) == 1
    return calls[0]


def test_serve_uses_loopback_and_default_port_without_environment(monkeypatch):
    args, kwargs = run_serve(monkeypatch, "serve")

    assert args == ("autozakaz.api:app",)
    assert kwargs == {"host": "127.0.0.1", "port": 8000}


def test_serve_environment_overrides_host_and_port_defaults(monkeypatch):
    monkeypatch.setenv("AUTOZAKAZ_HOST", "0.0.0.0")
    monkeypatch.setenv("AUTOZAKAZ_PORT", "18080")

    args, kwargs = run_serve(monkeypatch, "serve")

    assert args == ("autozakaz.api:app",)
    assert kwargs == {"host": "0.0.0.0", "port": 18080}


def test_serve_explicit_port_overrides_environment(monkeypatch):
    monkeypatch.setenv("AUTOZAKAZ_HOST", "0.0.0.0")
    monkeypatch.setenv("AUTOZAKAZ_PORT", "18080")

    args, kwargs = run_serve(monkeypatch, "serve", "--port", "18081")

    assert args == ("autozakaz.api:app",)
    assert kwargs == {"host": "0.0.0.0", "port": 18081}
