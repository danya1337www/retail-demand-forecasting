import json
import pickle
import sqlite3
import sys
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from autozakaz import cli
from autozakaz.features import local_as_of, order_cutoff
from autozakaz.files import write_json_atomic
from autozakaz.models import Quantiles, Release
from autozakaz.repository import Journal, load_daily, load_releases, publish
from autozakaz.schema import DAILY_COLUMNS, DecisionItem

pytest_plugins = ("test_logging",)

METADATA = {
    "source_ranges": {"train": ["2024-01-01", "2024-01-01"]},
    "eval_after_train": False,
    "stores": 1,
    "rows": 1,
    "cost_share": 0.30,
}
ROW = {
    **dict.fromkeys(["store", "sku", "city", "category_group", "first_category", "second_category"], 1),
    "third_category": "1", "date": pd.Timestamp("2024-01-01"), "sold": 1.0,
    "sold_before_21": 1.0, "sold_after_21": 0.0, "stockout_hours": 0.0,
    "stockout_flag": False, "holiday_flag": 0, "activity_flag": 0, "discount": 1.0,
    "precpt": 0.0, "avg_temperature": 10.0, "avg_humidity": 60.0, "avg_wind_level": 2.0,
}


def write_dataset(directory, columns=DAILY_COLUMNS, metadata=METADATA):
    directory.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([ROW])[list(columns)].to_parquet(directory / "daily.parquet", index=False)
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")


def test_load_daily_validates_required_columns_and_names_the_file(tmp_path):
    write_dataset(tmp_path, columns=[name for name in DAILY_COLUMNS if name != "sold"])
    with pytest.raises(RuntimeError) as error:
        load_daily(tmp_path)
    assert str(tmp_path / "daily.parquet") in str(error.value)
    assert "sold" in str(error.value)


def test_load_daily_validates_metadata_keys_and_names_the_file(tmp_path):
    metadata = {key: value for key, value in METADATA.items() if key != "cost_share"}
    write_dataset(tmp_path, metadata=metadata)
    with pytest.raises(RuntimeError) as error:
        load_daily(tmp_path)
    assert str(tmp_path / "metadata.json") in str(error.value)
    assert "cost_share" in str(error.value)


def test_load_daily_normalizes_missing_source_to_demo(tmp_path):
    write_dataset(tmp_path)
    _, metadata = load_daily(tmp_path)
    assert metadata["source"] == "demo"


def test_load_releases_names_broken_pickle(tmp_path):
    path = tmp_path / "model-broken.pkl"
    path.write_bytes(b"not a pickle")
    with pytest.raises(RuntimeError) as error:
        load_releases(tmp_path)
    assert str(path) in str(error.value)


def test_load_releases_names_missing_release_fields(tmp_path):
    path = tmp_path / "model-partial.pkl"
    path.write_bytes(pickle.dumps(SimpleNamespace(
        version="partial", available_from=local_as_of(date(2024, 1, 1)),
    )))
    with pytest.raises(RuntimeError) as error:
        load_releases(tmp_path)
    assert str(path) in str(error.value)
    assert "demo_date" in str(error.value)


def release(version, available, marker, demo_date="2024-01-01"):
    return Release(
        version, local_as_of(available), marker, None, 0.7, False, 0.3, None, "", demo_date,
    )


def test_load_releases_validates_demo_date(tmp_path):
    path = tmp_path / "model-bad-date.pkl"
    path.write_bytes(pickle.dumps(release("bad-date", date(2024, 1, 1), None, demo_date="not-a-date")))
    with pytest.raises(RuntimeError) as error:
        load_releases(tmp_path)
    assert str(path) in str(error.value)
    assert "demo_date" in str(error.value)


def test_publish_names_sorts_and_atomically_replaces_models(tmp_path):
    publish(release("b", date(2024, 2, 1), "first-b"), tmp_path)
    publish(release("a", date(2024, 1, 1), "a"), tmp_path)
    publish(release("b", date(2024, 2, 1), "second-b"), tmp_path)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["model-a.pkl", "model-b.pkl"]
    loaded = load_releases(tmp_path)
    assert [item.version for item in loaded] == ["a", "b"]
    assert loaded[1].model == "second-b"


def test_publish_removes_temporary_file_after_failure(tmp_path):
    class Broken:
        def __reduce__(self):
            raise RuntimeError("cannot pickle")

    with pytest.raises(RuntimeError, match="cannot pickle"):
        publish(SimpleNamespace(version="broken", model=Broken()), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_journal_sqlite_invariants(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "app.db")
    real_connect = sqlite3.connect
    calls, statements = [], []

    def recording_connect(*args, **kwargs):
        calls.append(kwargs)
        connection = real_connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr("autozakaz.repository.sqlite3.connect", recording_connect)
    with journal.connect(write=True) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1

    assert calls[-1]["timeout"] == 15
    assert any("BEGIN IMMEDIATE" in statement.upper() for statement in statements)


def test_quality_counts_only_decisions_inside_displayed_window(scenario):
    service, _, day = scenario
    inside = service.recommend(1, day, order_cutoff(day))[1][0]
    outside_day = date(2024, 2, 15)
    outside = service.recommend(1, outside_day, order_cutoff(outside_day))[1][0]
    for row in (inside, outside):
        service.decide([DecisionItem(
            recommendation_id=row["id"], final_qty=row["recommended_qty"], action="принято",
        )])

    quality = service.journal.quality(day.replace(day=15), {"20240201": 0.05})
    assert quality["date_from"] == "2024-02-01"
    assert quality["date_to_exclusive"] == "2024-02-15"
    assert quality["decisions"] == 1


def test_atomic_json_write_keeps_previous_file_on_replace_failure(tmp_path, monkeypatch):
    target = tmp_path / "metrics.json"
    target.write_text('{"old": true}', encoding="utf-8")

    def broken_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr("autozakaz.files.os.replace", broken_replace)
    with pytest.raises(OSError, match="replace failed"):
        write_json_atomic(target, {"new": True})
    assert target.read_text(encoding="utf-8") == '{"old": true}'
    assert list(tmp_path.iterdir()) == [target]


def test_cli_rejects_zero_stores(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["autozakaz", "data", "--stores", "0"])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    assert "--stores" in capsys.readouterr().err


def test_retrain_appends_report_instead_of_overwriting(monkeypatch, tmp_path):
    daily = pd.DataFrame({
        "date": pd.to_datetime(["2024-01-01", "2024-01-02"]),
        "sold": [2.0, 3.0],
    })
    demand = daily.sold.to_numpy()
    monkeypatch.setattr(cli, "load_daily", lambda directory: (daily, {"cost_share": 0.30}))
    monkeypatch.setattr(cli, "load_releases", lambda directory: [])
    monkeypatch.setattr(cli, "rows_available_at", lambda frame, available: frame)
    monkeypatch.setattr(cli, "feature_frame", lambda frame: frame.copy())
    class FakeModel:
        def feature_name(self):
            return []

    monkeypatch.setattr(cli, "model_suite", lambda *args, **kwargs: (
        FakeModel(), Quantiles(np.zeros(4), np.ones(5), {}, {}), 0.7,
        pd.Timestamp("2024-01-01"), demand, None, {}, {}, {},
    ))
    monkeypatch.setattr(cli, "predict", lambda model, frame: np.ones(len(frame)))
    monkeypatch.setattr(cli, "policy_quantiles", lambda raw, frame, quantiles: {0.5: raw})
    published = []
    monkeypatch.setattr(cli, "publish", lambda item, directory: published.append(item))

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "retrain.jsonl").write_text('{"old": true}\n', encoding="utf-8")
    cli.retrain(date(2024, 1, 10), data_dir=tmp_path / "data", artifacts_dir=artifacts)
    cli.retrain(date(2024, 1, 11), data_dir=tmp_path / "data", artifacts_dir=artifacts)

    lines = (artifacts / "retrain.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0]) == {"old": True}
    assert [json.loads(line)["decision"] for line in lines[1:]] == ["заменить", "заменить"]
    assert len(published) == 2


@pytest.mark.skipif(sys.platform != "linux", reason="режим файла и ACL актуальны для POSIX-томов")
def test_atomic_json_write_preserves_posix_mode(tmp_path):
    path = tmp_path / "metadata.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o640)
    write_json_atomic(path, {"source": "1С"}, ensure_ascii=False)
    assert path.stat().st_mode & 0o777 == 0o640
    assert json.loads(path.read_text(encoding="utf-8")) == {"source": "1С"}
