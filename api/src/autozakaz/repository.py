import csv
import io
import json
import os
import pickle
import sqlite3
from contextlib import contextmanager
from dataclasses import fields
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from .config import ARTIFACTS, DATA, TIME_ZONE
from .evaluate import divide, replay
from .files import replay_csv_path
from .models import Release
from .schema import DAILY_COLUMNS

ACCEPT = "принято"
EDIT = "изменено"
REJECT = "отклонено"
AUTO = "принято автоматически"
TABLES = ("recommendations_log", "decisions_log", "outcomes_log")
DBError = sqlite3.Error
SQLITE_MAX_INT = 2**63 - 1
METADATA_KEYS = ("source_ranges", "eval_after_train", "stores", "rows", "cost_share")
CSV_INJECTION_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

DDL = """
CREATE TABLE IF NOT EXISTS recommendations_log (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    store INTEGER NOT NULL,
    delivery_date TEXT NOT NULL,
    as_of TEXT NOT NULL,
    cutoff TEXT NOT NULL,
    sku INTEGER NOT NULL,
    category_group INTEGER NOT NULL,
    model_version TEXT NOT NULL,
    recommended_qty REAL NOT NULL,
    p50 REAL NOT NULL,
    p80 REAL NOT NULL,
    reference_qty REAL NOT NULL,
    confidence TEXT NOT NULL,
    fallback_used INTEGER NOT NULL,
    fallback_reason TEXT,
    reasons TEXT NOT NULL CHECK (json_valid(reasons)),
    features_json TEXT NOT NULL CHECK (json_valid(features_json)),
    autopilot_eligible INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions_log (
    id INTEGER PRIMARY KEY,
    recommendation_id INTEGER NOT NULL REFERENCES recommendations_log(id),
    created_at TEXT NOT NULL,
    user TEXT NOT NULL CHECK (user IN ('менеджер', 'авто')),
    final_qty REAL NOT NULL CHECK (final_qty >= 0),
    action TEXT NOT NULL CHECK (action IN ('принято', 'изменено', 'отклонено', 'принято автоматически')),
    delta_qty REAL NOT NULL,
    delta_pct REAL,
    comment TEXT
);
CREATE TABLE IF NOT EXISTS outcomes_log (
    id INTEGER PRIMARY KEY,
    recommendation_id INTEGER NOT NULL REFERENCES recommendations_log(id),
    decision_id INTEGER REFERENCES decisions_log(id),
    created_at TEXT NOT NULL,
    actual_sales REAL NOT NULL,
    stockout_hours REAL,
    recovered_demand REAL NOT NULL,
    forecast_error REAL NOT NULL,
    recommended_sold REAL NOT NULL,
    recommended_waste REAL NOT NULL,
    recommended_short REAL NOT NULL,
    manager_sold REAL,
    manager_waste REAL,
    manager_short REAL
);
CREATE INDEX IF NOT EXISTS recommendation_lookup
    ON recommendations_log (store, delivery_date, sku, as_of, model_version);
CREATE INDEX IF NOT EXISTS recommendation_night ON recommendations_log (delivery_date);
CREATE INDEX IF NOT EXISTS decision_lookup ON decisions_log (recommendation_id, id);
CREATE INDEX IF NOT EXISTS outcome_lookup ON outcomes_log (recommendation_id, id);
"""


def timestamp():
    return datetime.now(TIME_ZONE).isoformat(timespec="microseconds")


def recommendation_row(row, include_features=False):
    item = dict(row)
    item["reasons"] = json.loads(item["reasons"])
    if include_features:
        item["features"] = json.loads(item.pop("features_json"))
    else:
        item.pop("features_json")
    return item


def load_releases(directory=ARTIFACTS):
    versions = []
    for path in sorted(directory.glob("model-*.pkl")):
        try:
            with path.open("rb") as file:
                release = pickle.load(file)
        except Exception as error:
            raise RuntimeError(f"{path}: не удалось прочитать артефакт модели: {error}") from error
        missing = [field.name for field in fields(Release) if not hasattr(release, field.name)]
        if missing:
            raise RuntimeError(f"{path}: в артефакте модели нет полей: {', '.join(missing)}")
        if not isinstance(release.available_from, datetime):
            raise RuntimeError(f"{path}: поле available_from должно быть datetime")
        if not isinstance(release.version, str) or not release.version.strip():
            raise RuntimeError(f"{path}: поле version должно быть непустой строкой")
        try:
            date.fromisoformat(release.demo_date)
        except (TypeError, ValueError) as error:
            raise RuntimeError(f"{path}: поле demo_date должно быть датой ISO") from error
        versions.append(release)
    return sorted(versions, key=lambda version: (version.available_from, version.version))


def publish(release, directory=ARTIFACTS):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"model-{release.version}.pkl"
    temp = None
    try:
        with NamedTemporaryFile(dir=directory, delete=False) as file:
            temp = Path(file.name)
            pickle.dump(release, file)
            file.flush()
            os.fsync(file.fileno())
        temp.replace(target)
    except BaseException:
        if temp is not None:
            temp.unlink(missing_ok=True)
        raise


def load_daily(directory=DATA):
    daily_path = directory / "daily.parquet"
    metadata_path = directory / "metadata.json"
    try:
        frame = pd.read_parquet(daily_path)
    except Exception as error:
        raise RuntimeError(f"{daily_path}: не удалось прочитать данные: {error}") from error
    missing_columns = [name for name in DAILY_COLUMNS if name not in frame.columns]
    if missing_columns:
        raise RuntimeError(f"{daily_path}: отсутствуют обязательные колонки: {', '.join(missing_columns)}")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception as error:
        raise RuntimeError(f"{metadata_path}: не удалось прочитать metadata: {error}") from error
    if not isinstance(metadata, dict):
        raise RuntimeError(f"{metadata_path}: metadata должен быть JSON-объектом")
    missing_keys = [key for key in METADATA_KEYS if key not in metadata]
    if missing_keys:
        raise RuntimeError(f"{metadata_path}: отсутствуют обязательные ключи: {', '.join(missing_keys)}")

    metadata.setdefault("source", "demo")
    return frame, metadata


def read_metrics(path):
    if not path.exists():
        return {}
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:
        raise RuntimeError(f"{path}: не удалось прочитать отчёт metrics.json: {error}") from error
    if not isinstance(result, dict):
        raise RuntimeError(f"{path}: metrics.json должен быть JSON-объектом")
    return result


def report_source_files(data_dir: Path):
    versions = {}
    for name in ("daily.parquet", "metadata.json"):
        try:
            state = (data_dir / name).stat()
        except FileNotFoundError:
            return {}
        versions[name] = [state.st_mtime_ns, state.st_size]
    return versions


def report_needs_refresh(data_dir: Path, reports_dir: Path):
    source_files = report_source_files(data_dir)
    if not source_files:
        return False
    path = reports_dir / "metrics.json"
    try:
        report_time = path.stat().st_mtime_ns
        report = read_metrics(path)
    except (FileNotFoundError, RuntimeError):
        return True
    if month := report.get("monthly"):
        replay = replay_csv_path(reports_dir, month)
        if replay is None or not replay.is_file():
            return True
    if "source_files" in report:
        return report["source_files"] != source_files
    return any(state[0] > report_time for state in source_files.values())


class Journal:
    def __init__(self, path=DATA / "app.db"):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(DDL)
            for table in TABLES:
                for operation in ("UPDATE", "DELETE"):
                    db.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()}
                        BEFORE {operation} ON {table}
                        BEGIN SELECT RAISE(ABORT, 'append-only log'); END
                    """)
                db.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS {table}_no_replace
                    BEFORE INSERT ON {table}
                    WHEN EXISTS (SELECT 1 FROM {table} WHERE id = NEW.id)
                    BEGIN SELECT RAISE(ABORT, 'append-only log'); END
                """)

    @contextmanager
    def connect(self, write=False, snapshot=False):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA recursive_triggers=ON")
            if write or snapshot:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db
        finally:
            db.close()

    def ping(self):

        with self.connect() as db:
            db.execute("SELECT 1 FROM recommendations_log LIMIT 1").fetchone()

    def find(self, store, delivery, as_of, version, db):
        return db.execute("""
            SELECT * FROM recommendations_log WHERE store=? AND delivery_date=? AND as_of=?
              AND model_version=? ORDER BY category_group, sku
        """, (store, delivery, as_of, version)).fetchall()

    def record(self, store, delivery, as_of, version, rows):
        with self.connect(write=True) as db:
            saved = self.find(store, delivery, as_of, version, db)
            if not saved:
                now = timestamp()
                db.executemany("""
                    INSERT INTO recommendations_log (
                        created_at, store, delivery_date, as_of, cutoff, sku, category_group, model_version,
                        recommended_qty, p50, p80, reference_qty, confidence, fallback_used, fallback_reason,
                        reasons, features_json, autopilot_eligible
                    ) VALUES (:created_at, :store, :delivery_date, :as_of, :cutoff, :sku, :category_group,
                        :model_version, :recommended_qty, :p50, :p80,
                        :reference_qty, :confidence, :fallback_used, :fallback_reason, :reasons,
                        :features_json, :autopilot_eligible)
                """, [
                    {
                        **item, "created_at": now, "store": store, "delivery_date": delivery,
                        "as_of": as_of, "model_version": version,
                    }
                    for item in rows
                ])
                saved = self.find(store, delivery, as_of, version, db)
        return saved

    def decide(self, items):
        now = timestamp()
        records = []
        with self.connect(write=True) as db:
            batch_keys = set()
            for item in items:
                row = db.execute(
                    "SELECT * FROM recommendations_log WHERE id=?", (item.recommendation_id,),
                ).fetchone()
                if row is None:
                    raise LookupError(f"Рекомендация {item.recommendation_id} отсутствует")
                key = (row["store"], row["delivery_date"], row["sku"])
                if key in batch_keys:
                    raise ValueError("В заявке с одной поставкой разрешена одна запись на товар")
                batch_keys.add(key)
                quantity = item.final_qty
                recommendation = row["recommended_qty"]
                delta = quantity - recommendation
                equal = abs(delta) < 1e-8
                if item.action in {ACCEPT, AUTO} and not equal:
                    raise ValueError("При принятии количество должно совпадать с рекомендацией")
                if item.action == EDIT and equal:
                    raise ValueError("При изменении количество должно отличаться от рекомендации")
                if item.action == REJECT and quantity != 0:
                    raise ValueError("При отклонении количество должно быть равно нулю")
                if item.action == AUTO and not row["autopilot_eligible"]:
                    raise ValueError("Строка требует ручного подтверждения")
                delta = 0.0 if equal else round(delta, 8)
                cursor = db.execute("""
                    INSERT INTO decisions_log
                        (recommendation_id, created_at, user, final_qty, action, delta_qty, delta_pct, comment)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    row["id"], now, "авто" if item.action == AUTO else "менеджер",
                    quantity, item.action, delta, 100 * delta / recommendation if recommendation else None,
                    item.comment,
                ))
                saved = db.execute("SELECT * FROM decisions_log WHERE id=?", (cursor.lastrowid,)).fetchone()
                records.append({**dict(saved), "sku": row["sku"]})
        return records

    def history(self, store, day):
        with self.connect(snapshot=True) as db:
            args = (store, day)
            recommendations = db.execute("""
                SELECT * FROM recommendations_log WHERE store=? AND delivery_date=? ORDER BY id
            """, args).fetchall()
            children = {}
            for table in TABLES[1:]:
                children[table] = [dict(row) for row in db.execute(f"""
                    SELECT child.* FROM {table} child JOIN recommendations_log r ON r.id=child.recommendation_id
                    WHERE r.store=? AND r.delivery_date=? ORDER BY child.id
                """, args)]
        return {
            "recommendations_log": [recommendation_row(row, include_features=True) for row in recommendations],
            **children,
        }

    def latest(self, store, day):
        history = self.history(store, day)
        recommendations = {row["id"]: row for row in history["recommendations_log"]}
        latest = {row["sku"]: {"recommendation": row, "decision": None, "outcome": None}
                  for row in recommendations.values()}
        for decision in history["decisions_log"]:
            latest[recommendations[decision["recommendation_id"]]["sku"]]["decision"] = decision
        for outcome in history["outcomes_log"]:
            row = latest[recommendations[outcome["recommendation_id"]]["sku"]]
            if outcome["recommendation_id"] == row["recommendation"]["id"]:
                row["outcome"] = outcome
        return latest

    def close_days(self, before, actual):
        with self.connect(write=True) as db:
            pending = db.execute("""
                WITH recent_decisions AS (
                    SELECT r.store, r.delivery_date, r.sku, max(d.id) AS decision_id
                    FROM decisions_log d JOIN recommendations_log r ON r.id=d.recommendation_id
                    WHERE r.delivery_date < ? GROUP BY r.store, r.delivery_date, r.sku
                )
                SELECT r.id, r.store, r.delivery_date, r.sku, r.recommended_qty, r.p50, r.model_version,
                    d.id AS decision_id, d.final_qty
                FROM recommendations_log r
                LEFT JOIN recent_decisions q USING (store, delivery_date, sku)
                LEFT JOIN decisions_log d ON d.id=q.decision_id
                WHERE r.delivery_date < ? AND NOT EXISTS (
                    SELECT 1 FROM outcomes_log o
                    WHERE o.recommendation_id=r.id AND o.decision_id IS d.id
                ) ORDER BY r.id
            """, (before, before)).fetchall()
            records = []
            now = timestamp()
            for row in pending:
                fact = actual(row["store"], row["delivery_date"], row["sku"])
                if fact is None:
                    continue
                sold, stockout_hours, demand = fact
                rec_values = replay(row["recommended_qty"], demand)
                manager_values = replay(row["final_qty"], demand) if row["decision_id"] else (None,) * 3
                records.append((
                    row["id"], row["decision_id"], now, sold, stockout_hours, demand, row["p50"] - demand,
                    *rec_values, *manager_values,
                ))
            db.executemany("""
                INSERT INTO outcomes_log (
                    recommendation_id, decision_id, created_at, actual_sales, stockout_hours, recovered_demand,
                    forecast_error, recommended_sold, recommended_waste, recommended_short,
                    manager_sold, manager_waste, manager_short
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, records)
        return len(records)

    def decisions_for_period(self, start: date, end: date):
        with self.connect(snapshot=True) as db:
            rows = db.execute("""
                WITH latest AS (
                    SELECT r.store, r.sku, r.delivery_date, max(d.id) AS decision_id
                    FROM decisions_log d JOIN recommendations_log r ON r.id=d.recommendation_id
                    WHERE r.delivery_date BETWEEN ? AND ?
                    GROUP BY r.store, r.sku, r.delivery_date
                )
                SELECT l.store, l.sku, l.delivery_date AS date, d.final_qty
                FROM latest l JOIN decisions_log d ON d.id=l.decision_id
            """, (start.isoformat(), end.isoformat())).fetchall()
        return [dict(row) for row in rows]

    def quality(self, before, benchmarks, default_test_wape=None):
        start = (before - timedelta(days=14)).isoformat()
        with self.connect(snapshot=True) as db:
            decisions = db.execute("""
                SELECT d.action, d.delta_qty FROM decisions_log d
                JOIN recommendations_log r ON r.id=d.recommendation_id
                WHERE r.delivery_date >= ? AND r.delivery_date < ?
                  AND d.id IN (
                    SELECT max(d2.id) FROM decisions_log d2 JOIN recommendations_log r2
                    ON r2.id=d2.recommendation_id
                    WHERE r2.delivery_date >= ? AND r2.delivery_date < ?
                    GROUP BY r2.store, r2.delivery_date, r2.sku
                )
            """, (start, before.isoformat(), start, before.isoformat())).fetchall()
            facts = db.execute("""
                WITH latest AS (
                    SELECT max(r.id) AS recommendation_id FROM recommendations_log r
                    WHERE r.delivery_date >= ? AND r.delivery_date < ?
                    GROUP BY r.store, r.delivery_date, r.sku
                )
                SELECT r.model_version AS version, count(*) AS rows,
                    sum(abs(o.forecast_error)) AS absolute_error, sum(o.recovered_demand) AS demand
                FROM outcomes_log o JOIN latest l ON l.recommendation_id=o.recommendation_id
                JOIN recommendations_log r ON r.id=l.recommendation_id
                WHERE o.id=(SELECT max(o2.id) FROM outcomes_log o2 WHERE o2.recommendation_id=l.recommendation_id)
                GROUP BY r.model_version
            """, (start, before.isoformat())).fetchall()
        edits = [row["delta_qty"] for row in decisions if row["action"] == EDIT]
        count = len(decisions)
        demand = sum(row["demand"] for row in facts)
        wape = divide(sum(row["absolute_error"] for row in facts), demand)
        weighted = [
            (benchmarks.get(row["version"]), row["demand"]) for row in facts if row["demand"] > 0
        ]
        if weighted:
            test_wape = divide(sum(value * weight for value, weight in weighted), demand) if all(
                value is not None for value, _ in weighted
            ) else None
        else:
            test_wape = default_test_wape
        return {
            "decisions": count,
            "acceptance_rate": divide(sum(row["action"] in {ACCEPT, AUTO} for row in decisions), count),
            "average_edit": divide(sum(map(abs, edits)), len(edits)),
            "up_rate": divide(sum(delta > 0 for delta in edits), len(edits)),
            "down_rate": divide(sum(delta < 0 for delta in edits), len(edits)),
            "forecast_rows": sum(row["rows"] for row in facts),
            "wape_14d": wape,
            "test_wape": test_wape,
            "date_from": start,
            "date_to_exclusive": before.isoformat(),
            "warning": wape is not None and test_wape is not None and wape > test_wape * 1.20,
        }

    def decision_pairs(self):
        with self.connect() as db:
            return db.execute("""
                SELECT d.final_qty, r.reference_qty, r.recommended_qty, r.fallback_reason
                FROM decisions_log d JOIN recommendations_log r ON r.id = d.recommendation_id
                ORDER BY d.id
            """).fetchall()

    def export(self, start: date | None = None, end: date | None = None):
        with self.connect(snapshot=True) as db:
            if start is None or end is None:
                tables = [db.execute(f"SELECT * FROM {table} ORDER BY id") for table in TABLES]
            else:
                dates = (start.isoformat(), end.isoformat())
                tables = [db.execute(
                    "SELECT * FROM recommendations_log WHERE delivery_date BETWEEN ? AND ? ORDER BY id", dates,
                )]
                tables.extend(db.execute(f"""
                    SELECT child.* FROM {table} child JOIN recommendations_log r ON r.id=child.recommendation_id
                    WHERE r.delivery_date BETWEEN ? AND ? ORDER BY child.id
                """, dates) for table in TABLES[1:])
            columns = list(dict.fromkeys(column[0] for cursor in tables for column in cursor.description))
            stream = io.StringIO(newline="")
            writer = csv.DictWriter(stream, fieldnames=["table", *columns])
            writer.writeheader()
            for table, rows in zip(TABLES, tables, strict=True):
                writer.writerows(
                    {"table": csv_safe(table), **{key: csv_safe(value) for key, value in dict(row).items()}}
                    for row in rows
                )
        return stream.getvalue()


def csv_safe(value):

    if isinstance(value, str) and value.startswith(CSV_INJECTION_PREFIXES):
        return "'" + value
    return value
