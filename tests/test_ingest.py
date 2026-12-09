from pathlib import Path

import pytest

from autozakaz.ingest import ingest


def test_ingest_validates_references_and_retains_accepted_quantity(tmp_path):
    sales = Path(__file__).parent / "fixtures" / "1c_sales.csv"
    paths = []
    for field in ("waste", "requested", "accepted"):
        path = tmp_path / f"{field}.csv"
        path.write_text(f"store;sku;date;{field}\n1;101;2024-01-10;2\n")
        paths.append(path)
    daily = ingest(sales, *paths)
    assert daily.loc[0, "accepted"] == 2
    assert daily.loc[0, "stockout_flag"]
    paths[-1].write_text("store;sku;date;accepted\n1;999;2024-01-10;2\n")
    with pytest.raises(ValueError, match="артикул"):
        ingest(sales, *paths)


def test_ingest_rejects_zero_identifiers(tmp_path):
    sales = tmp_path / "sales.csv"
    sales.write_text("store;sku;date;sold\n0;101;2024-01-10;2\n")
    paths = []
    for field in ("waste", "requested", "accepted"):
        path = tmp_path / f"{field}.csv"
        path.write_text(f"store;sku;date;{field}\n0;101;2024-01-10;0\n")
        paths.append(path)
    with pytest.raises(ValueError, match="идентификатор"):
        ingest(sales, *paths)
