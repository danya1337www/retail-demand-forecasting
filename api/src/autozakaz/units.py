from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import TYPICAL_DAILY_PIECES

DATA_NOTE = "Демо на открытых данных. Выручка и прибыль рассчитаны по условной цене и себестоимости."


@dataclass(frozen=True)
class PieceScale:
    factor: float

    def to_pieces(self, value):
        scaled = np.asarray(value, dtype=float) * self.factor
        rounded = np.floor(np.maximum(scaled, 0) + 0.5).astype(np.int64)
        return int(rounded) if rounded.ndim == 0 else rounded

    def from_pieces(self, value: int) -> float:
        return value / self.factor


def positive_training_sales(daily, train_end):
    return daily.loc[daily.date.lt(pd.Timestamp(train_end)) & daily.sold.gt(0)]


def piece_scale(daily, train_end, *, demo=True):
    if not demo:
        return PieceScale(1.0)
    sales = positive_training_sales(daily, train_end)
    median = sales.groupby(["store", "sku"]).sold.median().median()
    return PieceScale(TYPICAL_DAILY_PIECES / float(median)) if pd.notna(median) else PieceScale(1.0)


def recommendation_in_pieces(item, scale):
    reference = scale.to_pieces(item["reference_qty"] / 1.10)
    short_history = item["fallback_used"] and "истори" in (item["fallback_reason"] or "").lower()
    recommended = reference if short_history else scale.to_pieces(item["recommended_qty"])
    return {
        **item,
        "reference_qty": reference,
        "recommended_qty": recommended,
        "p50": min(scale.to_pieces(item["p50"]), recommended),
        "p80": max(scale.to_pieces(item["p80"]), recommended),
        "confidence": "низкая" if short_history else item["confidence"],
        "name": item.get("name") or f"Товар {item['sku']}",
        "group": item.get("group") or f"Категория {item['category_group']}",
    }
