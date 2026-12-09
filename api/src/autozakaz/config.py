import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
ARTIFACTS = ROOT / "artifacts"
REPORTS = ROOT / "reports"

FRONTEND = ROOT / "frontend" / "dist"


@dataclass(frozen=True)
class Settings:
    data_dir: Path = DATA
    artifacts_dir: Path = ARTIFACTS
    reports_dir: Path = REPORTS
    host: str = "127.0.0.1"
    port: int = 8000

    @classmethod
    def from_env(cls):
        def path(name, default):
            value = os.getenv(name)
            if value is None:
                return default
            if not value.strip():
                raise ValueError(f"{name} не должен быть пустым")
            return Path(value)

        host = os.getenv("AUTOZAKAZ_HOST", cls.host)
        if not host.strip():
            raise ValueError("AUTOZAKAZ_HOST не должен быть пустым")
        raw_port = os.getenv("AUTOZAKAZ_PORT")
        if raw_port is None:
            port = cls.port
        else:
            try:
                port = int(raw_port)
            except ValueError as error:
                raise ValueError("AUTOZAKAZ_PORT должен быть целым числом от 1 до 65535") from error
            if not 1 <= port <= 65535:
                raise ValueError("AUTOZAKAZ_PORT должен быть в диапазоне 1..65535")
        return cls(
            data_dir=path("DATA_DIR", DATA),
            artifacts_dir=path("ARTIFACTS_DIR", ARTIFACTS),
            reports_dir=path("REPORTS_DIR", REPORTS),
            host=host,
            port=port,
        )


LT_REPO = "Dingdong-Inc/FreshRetailNet-LT"
LT_REVISION = "dcf7246"
LT_HISTORY_DAYS = 365
LEAD_DAYS = 3
HIGH_CONFIDENCE_DAYS = 28
HIGH_CONFIDENCE_RATIO = 1.3
TEST_DAYS = 14
COST_SHARE = 0.30
TYPICAL_DAILY_PIECES = 4
DEFAULT_UNIT_PRICE_RUB = 250
SEED = 42
TIME_ZONE = ZoneInfo("Asia/Vladivostok")
KEY = ["store", "sku"]
CATEGORICAL = ["store", "sku", "city", "category_group", "first_category", "second_category", "third_category"]
PROMO = ["holiday_flag", "activity_flag", "discount"]
WEATHER = ["precpt", "avg_temperature", "avg_humidity", "avg_wind_level"]
STOCKOUT = ["stockout_lag_7", "stockout_rate_14", "stockout_hours_14"]
FEATURES = [
    *CATEGORICAL, "weekday", "month", *PROMO, *WEATHER,
    "lag_7", "lag_14", "lag_28", "mean_7", "mean_14", *STOCKOUT, "age",
]
ALPHAS = (0.5, 0.6, 0.7, 0.8, 0.9)
