import os

import pytest

ENVIRONMENT_KEYS = (
    "DATA_DIR",
    "ARTIFACTS_DIR",
    "REPORTS_DIR",
    "AUTOZAKAZ_HOST",
    "AUTOZAKAZ_PORT",
)


for _name in ENVIRONMENT_KEYS:
    os.environ.pop(_name, None)


@pytest.fixture(autouse=True)
def clean_autozakaz_environment(monkeypatch):
    for name in ENVIRONMENT_KEYS:
        monkeypatch.delenv(name, raising=False)
