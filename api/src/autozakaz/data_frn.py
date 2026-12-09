import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .config import COST_SHARE, DATA, KEY, LT_REPO, LT_REVISION, SEED, WEATHER
from .files import write_json_atomic

REPO = "Dingdong-Inc/FreshRetailNet-50K"
IDS = {
    "store_id": "store", "product_id": "sku", "city_id": "city", "management_group_id": "category_group",
    "first_category_id": "first_category", "second_category_id": "second_category",
    "third_category_id": "third_category",
}
SOURCE = {
    *IDS, "dt", "sale_amount", "hours_sale", "stock_hour6_22_cnt", "hours_stock_status",
    "discount", "holiday_flag", "activity_flag", *WEATHER,
}


def sample_stores(stores, count):
    if not count or count >= len(stores):
        return stores.store_id.tolist()
    groups = stores.groupby("city_id", sort=True)
    quotas = groups.size() * count / len(stores)
    seats = quotas.astype(int)
    extra = (quotas - seats).sort_values(ascending=False, kind="stable").index[:count - seats.sum()]
    seats.loc[extra] += 1
    rng = np.random.default_rng(SEED)
    return [
        int(store)
        for city, group in groups
        for store in rng.choice(sorted(group.store_id), seats.loc[city], replace=False)
    ]


def prepare(stores=150, *, dataset="50k", data_dir: Path = DATA):
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import hf_hub_download

    def download(split):
        if dataset == "lt":
            return hf_hub_download(
                LT_REPO, f"data/{split}.parquet", repo_type="dataset", revision=LT_REVISION,
            )
        return hf_hub_download(REPO, f"data/{split}.parquet", repo_type="dataset", local_dir=data_dir / "raw")

    splits = ("train", "eval")
    with ThreadPoolExecutor(2) as pool:
        paths = list(pool.map(download, splits))
    for path in paths:
        columns = set(pq.read_schema(path).names)
        if columns != SOURCE:
            raise ValueError(f"{path}: отсутствуют {SOURCE - columns}, лишние {columns - SOURCE}")

    with duckdb.connect() as db:
        ranges = {
            split: list(db.execute("SELECT min(dt), max(dt) FROM read_parquet(?)", [path]).fetchone())
            for split, path in zip(splits, paths, strict=True)
        }
        available = db.execute(
            "SELECT DISTINCT city_id, store_id FROM read_parquet(?) ORDER BY city_id, store_id", [paths]
        ).df()
        selected = sample_stores(available, stores)
        daily = db.execute(
            """
            SELECT *,
                list_sum(list_slice(hours_sale, 1, 21)) AS sold_before_21,
                list_sum(list_slice(hours_sale, 22, 24)) AS sold_after_21
            FROM read_parquet(?) WHERE store_id IN (SELECT unnest(?))
            """,
            [paths, selected],
        ).df()
    daily = daily.rename(columns={
        **IDS, "dt": "date", "sale_amount": "sold", "stock_hour6_22_cnt": "stockout_hours",
    })
    daily["date"] = pd.to_datetime(daily.date)
    daily["stockout_flag"] = daily.stockout_hours.gt(0)
    daily = daily.sort_values([*KEY, "date"], ignore_index=True)
    if daily.duplicated([*KEY, "date"]).any():
        raise ValueError("Повтор (store, sku, date) в FreshRetailNet")
    daily.to_parquet(data_dir / "daily.parquet", index=False)
    metadata = {
        "source_ranges": ranges,
        "eval_after_train": ranges["eval"][0] > ranges["train"][1],
        "stores": len(selected),
        "rows": len(daily),
        "cost_share": COST_SHARE,
    }
    if dataset == "lt":
        metadata.update(dataset=LT_REPO, dataset_revision=LT_REVISION)
    write_json_atomic(data_dir / "metadata.json", metadata, ensure_ascii=False)
    return metadata
