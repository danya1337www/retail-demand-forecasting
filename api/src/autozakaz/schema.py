from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from .config import CATEGORICAL, PROMO, WEATHER

DAILY_COLUMNS = [
    *CATEGORICAL, "date", "sold", "sold_before_21", "sold_after_21", "stockout_hours",
    "stockout_flag", *PROMO, *WEATHER,
]
KNOWN_AT_ORDER = {
    column: column in {*CATEGORICAL, "date", *PROMO}
    for column in [*DAILY_COLUMNS, "hours_sale", "hours_stock_status", "recovered"]
}


class Recommendation(BaseModel):
    id: int
    created_at: datetime
    store: int
    delivery_date: date
    as_of: datetime
    cutoff: datetime
    sku: int
    category_group: int
    model_version: str
    reference_qty: float
    recommended_qty: float
    p50: float
    p80: float
    confidence: Literal["высокая", "средняя", "низкая"]
    reasons: list[str]
    fallback_used: bool
    fallback_reason: str | None
    autopilot_eligible: bool


class DecisionItem(BaseModel):
    recommendation_id: int = Field(gt=0)
    final_qty: float = Field(ge=0, allow_inf_nan=False)
    action: Literal["принято", "изменено", "отклонено", "принято автоматически"]
    comment: str | None = Field(default=None, max_length=2000)


class Decisions(BaseModel):
    items: list[DecisionItem] = Field(min_length=1, max_length=500)


class RecommendationResponse(BaseModel):
    items: list[Recommendation]
    latest_decisions: dict[int, dict]
    weather_enabled: bool
