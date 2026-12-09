from pathlib import Path

import numpy as np
import pandas as pd

from .config import CATEGORICAL, COST_SHARE, DATA, KEY, PROMO, WEATHER
from .files import write_json_atomic

REQUIRED = [*KEY, "date"]


def read_table(path):
    if str(path).lower().endswith(".xlsx"):
        return pd.read_excel(path)
    return pd.read_csv(path, sep=None, engine="python")


def ingest(sales, waste, requested, accepted):
    tables = {}
    for path, measure in [
        (sales, "sold"), (waste, "waste"), (requested, "requested"), (accepted, "accepted"),
    ]:
        table = read_table(path)
        fields = [*REQUIRED, measure]
        if set(fields) - set(table) or table[fields].isna().any().any():
            raise ValueError(f"{path}: отсутствует колонка или значение из {fields}")
        for column in KEY:
            ids = pd.to_numeric(table[column], errors="raise")
            if not np.isfinite(ids).all() or (ids <= 0).any() or (ids % 1 != 0).any():
                raise ValueError(f"{path}: некорректный идентификатор {column}")
            table[column] = ids.astype("int64")
        table["date"] = pd.to_datetime(table.date, errors="raise").dt.normalize()
        table[measure] = pd.to_numeric(table[measure], errors="raise")
        if table.duplicated(REQUIRED).any() or (~np.isfinite(table[measure]) | table[measure].lt(0)).any():
            raise ValueError(f"{path}: дубли, отрицательные или неконечные значения")
        tables[measure] = table if measure == "sold" else table[fields]
    daily = tables.pop("sold")
    for measure, table in tables.items():
        missing = table.merge(daily[REQUIRED], on=REQUIRED, how="left", indicator=True)
        if missing["_merge"].ne("both").any():
            raise ValueError(f"{measure}: неизвестная точка, артикул или дата в продажах")
        daily = daily.merge(table, on=REQUIRED, how="left", validate="one_to_one")
    defaults = {
        **dict.fromkeys(set(CATEGORICAL) - set(KEY), 0),
        **dict.fromkeys([*PROMO, *WEATHER, "sold_before_21", "sold_after_21", "stockout_hours"], np.nan),
    }
    for column, value in defaults.items():
        if column not in daily:
            daily[column] = 1.0 if column == "discount" else value
    daily["stockout_flag"] = daily.stockout_hours.gt(0)
    return daily.sort_values(REQUIRED, ignore_index=True)


def prepare_ingest(paths, *, data_dir: Path = DATA):
    daily = ingest(*paths)
    if daily.empty:
        raise ValueError("Выгрузка продаж пуста")
    metadata = {
        "source_ranges": {"1С": [str(daily.date.min().date()), str(daily.date.max().date())]},
        "eval_after_train": False, "stores": int(daily.store.nunique()), "rows": len(daily),
        "cost_share": COST_SHARE, "source": "1С",
    }
    data_dir.mkdir(parents=True, exist_ok=True)
    daily.to_parquet(data_dir / "daily.parquet", index=False)
    write_json_atomic(data_dir / "metadata.json", metadata, ensure_ascii=False)
    return metadata
