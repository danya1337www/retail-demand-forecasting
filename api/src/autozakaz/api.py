import asyncio
import csv
import io
import json
import logging
import mimetypes
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from lightgbm.basic import LightGBMError

from .config import (
    FRONTEND,
    HIGH_CONFIDENCE_DAYS,
    HIGH_CONFIDENCE_RATIO,
    LEAD_DAYS,
    LT_REPO,
    REPORTS,
    TIME_ZONE,
    Settings,
)
from .features import history_end, local_as_of, order_cutoff
from .files import replay_csv_path
from .models import Release
from .repository import (
    SQLITE_MAX_INT,
    DBError,
    Journal,
    load_daily,
    load_releases,
    read_metrics,
    recommendation_row,
    report_needs_refresh,
)
from .routers import journal, orders, quality, system
from .routers.journal import csv_response
from .schema import Decisions, RecommendationResponse
from .service import AutoOrder
from .units import PieceScale, piece_scale, recommendation_in_pieces

__all__ = ["REPORTS", "RecommendationResponse", "app", "create_app", "csv_response", "nightly"]

_DEFAULT_REPORTS = REPORTS
logger = logging.getLogger(__name__)

mimetypes.add_type("font/woff2", ".woff2")
PIECES_HEADER = "x-autozakaz-units"


def wants_pieces(request):
    return request.headers.get(PIECES_HEADER) == "pieces"


def previous_sale_stockouts(source, delivery, as_of):
    previous = delivery - timedelta(days=7)
    if previous > history_end(delivery, as_of):
        return {}
    rows = source.loc[source.date.eq(pd.Timestamp(previous)) & source.stockout_hours.gt(0)]
    return {int(row.sku): float(row.stockout_hours) for row in rows.itertuples()}


def order_explanation(features, scale):
    sales_fields = ("lag_7", "lag_14", "lag_28", "mean_7", "mean_14")
    return {key: scale.to_pieces(features[key]) for key in sales_fields if features.get(key) is not None}


def confidence_context(item, features):
    age = features.get("age")
    ratio = item["p80"] / item["p50"] if item["p50"] > 0 else None
    return {
        "history_days": int(age) if age is not None else None,
        "required_history_days": HIGH_CONFIDENCE_DAYS,
        "upper_gap_pct": round((ratio - 1) * 100, 1) if ratio is not None else None,
        "max_upper_gap_pct": round((HIGH_CONFIDENCE_RATIO - 1) * 100),
        "within_upper_gap": ratio is not None and ratio <= HIGH_CONFIDENCE_RATIO,
    }


def saved_in_pieces(item, scale, recommendation=None):
    quantity = scale.to_pieces(item["final_qty"])
    if recommendation is not None:
        delta = quantity - recommendation
        action = "принято" if delta == 0 else "изменено"
        return {
            **item, "final_qty": quantity, "delta_qty": delta, "action": action,
            "delta_pct": 100 * delta / recommendation if recommendation else None,
        }
    delta = item["delta_qty"]
    return {**item, "final_qty": quantity, "delta_qty": (-1 if delta < 0 else 1) * scale.to_pieces(abs(delta))}


def backup_recommendation(service, storage, store, delivery, as_of):
    try:
        service.check_delivery(delivery)
        cutoff = order_cutoff(delivery)
        asked = as_of if as_of is not None else min(service.clock(), cutoff.date())
        service.check_as_of(asked, service.clock())
        requested = local_as_of(asked)
        source = service.stores[store]
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except KeyError as error:
        raise HTTPException(404, "Точка отсутствует") from error
    through = history_end(delivery, requested)
    known = source.loc[source.date.le(pd.Timestamp(through))]
    items = service.assortment_history(known, through).drop_duplicates("sku", keep="last")
    week = known.loc[known.date.eq(pd.Timestamp(delivery - timedelta(days=7)))].set_index("sku").sold
    rows = []
    for row in items.itertuples():
        reference = float(week.get(row.sku, 0)) * 1.10
        rows.append({
            "cutoff": cutoff.isoformat(), "sku": int(row.sku), "category_group": int(row.category_group),
            "recommended_qty": reference, "p50": reference, "p80": reference, "reference_qty": reference,
            "confidence": "низкая", "fallback_used": True, "fallback_reason": "модель недоступна",
            "reasons": json.dumps([]), "features_json": json.dumps({}), "autopilot_eligible": False,
        })
    version = next((release.version for release in reversed(service.releases)
                    if release.available_from <= min(requested, cutoff)), "last-week")
    try:
        stored = storage.record(store, delivery.isoformat(), requested.isoformat(), f"{version}-fallback", rows)
        active = set(items.sku)
        stored = [row for row in stored if row["sku"] in active]
        latest = storage.latest(store, delivery.isoformat())
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error
    return RecommendationResponse(
        items=[recommendation_row(row) for row in stored], weather_enabled=False,
        latest_decisions={sku: row["decision"] for sku, row in latest.items() if row["decision"] is not None},
    )


def backup_release(daily, metadata, reports_dir):
    latest = daily.date.max().date()
    first = daily.date.min().date()
    try:
        report = read_metrics(reports_dir / "metrics.json")
    except RuntimeError:
        logger.exception("Отчёт недоступен при запуске запасного правила")
        report = {}
    train_end = report.get("units", {}).get("train_before", metadata["source_ranges"]["train"][1])
    return Release(
        version="last-week", available_from=local_as_of(first), model=None, quantiles=None,
        alpha=0.5, weather=False, cost=metadata["cost_share"], test_wape=None, outcome_profile_before=train_end,
        demo_date=max(first, latest - timedelta(days=LEAD_DAYS)).isoformat(),
    )


def decision_deltas(pairs, scale):
    deltas = []
    for final_qty, reference_qty, recommended_qty, fallback_reason in pairs:
        reference = (
            scale.to_pieces(float(reference_qty) / 1.10)
            if "истори" in (fallback_reason or "") else scale.to_pieces(float(recommended_qty))
        )
        deltas.append(scale.to_pieces(float(final_qty)) - reference)
    return deltas


def decisions_summary(deltas):
    edits = [abs(delta) for delta in deltas if delta != 0]
    return {
        "decisions": len(deltas),
        "acceptance_rate": deltas.count(0) / len(deltas) if deltas else None,
        "average_edit": PieceScale(1).to_pieces(sum(edits) / len(edits)) if edits else None,
    }


def decisions_in_pieces(log, scale):
    recommendations = {}
    deltas = []
    for row in csv.DictReader(io.StringIO(log)):
        if row["table"] == "recommendations_log":
            recommendations[row["id"]] = (
                scale.to_pieces(float(row["reference_qty"]) / 1.10)
                if "истори" in row["fallback_reason"] else scale.to_pieces(float(row["recommended_qty"]))
            )
        elif row["table"] == "decisions_log":
            deltas.append(scale.to_pieces(float(row["final_qty"])) - recommendations[row["recommendation_id"]])
    return decisions_summary(deltas)


def journal_csv_in_pieces(log, scale):
    reader = csv.DictReader(io.StringIO(log))
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=reader.fieldnames)
    writer.writeheader()
    for row in reader:
        if row["table"] == "recommendations_log":
            fields = ("reference_qty", "recommended_qty", "p50", "p80")
            converted = recommendation_in_pieces({
                **row,
                **{key: float(row[key]) for key in fields},
                "fallback_used": row["fallback_used"] == "1",
            }, scale)
            row.update({key: converted[key] for key in fields})
        else:
            for key in (*OUTCOME_QUANTITIES, "final_qty", "delta_qty", "forecast_error"):
                if row.get(key):
                    value = float(row[key])
                    row[key] = (-1 if value < 0 else 1) * scale.to_pieces(abs(value))
        writer.writerow(row)
    return stream.getvalue()


def register_piece_routes(app):
    @app.get("/api/recommendation", response_model=RecommendationResponse)
    def recommendation(
        request: Request, store: int = Query(..., gt=0, le=SQLITE_MAX_INT),
        delivery_date: date = Query(...), as_of: date | datetime | None = None,
    ):
        service = app.state.service
        if app.state.backup_only:
            if not wants_pieces(request):
                raise HTTPException(503, "Модель недоступна")
            result = backup_recommendation(service, app.state.order_storage, store, delivery_date, as_of)
        else:
            try:
                result = orders.recommendation(request, store, delivery_date, as_of)
            except LightGBMError:
                if not wants_pieces(request):
                    raise
                logger.exception("Не удалось получить прогноз модели")
                result = backup_recommendation(service, app.state.order_storage, store, delivery_date, as_of)
        if not wants_pieces(request):
            return result
        scale = app.state.piece_scale
        data = result.model_dump(mode="json")
        stockouts = {}
        features = {}
        if result.items:
            stockouts = previous_sale_stockouts(service.stores[store], delivery_date, result.items[0].as_of)
            try:
                history = service.history(store, delivery_date)
            except DBError as error:
                raise HTTPException(503, f"Журнал недоступен: {error}") from error
            features = {row["id"]: row["features"] for row in history["recommendations_log"]}
        quantiles = {
            release.version: release.alpha
            for release in service.releases if getattr(release, "order_calibration", None) is None
        }
        explained = []
        for row in data["items"]:
            item_features = features.get(row["id"], {})
            explained.append({
                **recommendation_in_pieces(row, scale),
                "reference_stockout_hours": stockouts.get(row["sku"]),
                "sales_context": order_explanation(item_features, scale),
                "confidence_context": confidence_context(row, item_features),
                "order_quantile": None if row["fallback_used"] else quantiles.get(row["model_version"]),
            })
        data["items"] = explained
        current = {row["id"]: row["recommended_qty"] for row in data["items"]}
        data["latest_decisions"] = {
            sku: saved_in_pieces(row, scale, current.get(row["recommendation_id"]))
            for sku, row in data["latest_decisions"].items()
        }
        return JSONResponse(data, headers={"Vary": PIECES_HEADER})

    @app.post("/api/decisions")
    def decisions(
        request: Request, payload: Decisions, store: int | None = Query(None, gt=0, le=SQLITE_MAX_INT),
        delivery_date: date | None = None,
    ):
        if not wants_pieces(request):
            return orders.decision(request, payload)
        if store is None or delivery_date is None:
            raise HTTPException(422, "Выберите точку и дату поставки")
        try:
            history = app.state.service.history(store, delivery_date)
        except DBError as error:
            raise HTTPException(503, f"Журнал недоступен: {error}") from error
        scale = app.state.piece_scale
        by_id = {row["id"]: row for row in history["recommendations_log"]}
        expected = {}
        converted = []
        for item in payload.items:
            source = by_id.get(item.recommendation_id)
            if source is None:
                raise HTTPException(404, "Рекомендация отсутствует для выбранной поставки")
            if not item.final_qty.is_integer() or item.final_qty > 2**53 - 1:
                raise HTTPException(422, "Укажите целое количество штук")
            proposed = recommendation_in_pieces(source, scale)["recommended_qty"]
            baseline = source["recommended_qty"]
            quantity = baseline if item.final_qty == scale.to_pieces(baseline) else scale.from_pieces(item.final_qty)
            action = "принято" if abs(quantity - baseline) < 1e-8 else "изменено"
            converted.append(item.model_copy(update={"final_qty": quantity, "action": action}))
            expected[item.recommendation_id] = proposed
        result = orders.decision(request, payload.model_copy(update={"items": converted}))
        saved = [saved_in_pieces(row, scale, expected[row["recommendation_id"]]) for row in result["items"]]
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(["Номенклатура", "Количество"])
        writer.writerows((row["sku"], row["final_qty"]) for row in saved)
        return {"items": saved, "csv": stream.getvalue()}

    @app.get("/api/review")
    def review(
        request: Request, store: int = Query(..., gt=0, le=SQLITE_MAX_INT),
        date: date = Query(...), as_of: date | None = None,
    ):
        result = quality.review(request, store, date, as_of)
        if not wants_pieces(request):
            return result
        scale = app.state.piece_scale
        for row in result["items"]:
            row["recommendation"] = recommendation_in_pieces(row["recommendation"], scale)
            if row["decision"] is not None:
                row["decision"] = saved_in_pieces(row["decision"], scale, row["recommendation"]["recommended_qty"])
            if row["outcome"] is not None:
                for key, value in row["outcome"].items():
                    if value is not None and key in OUTCOME_QUANTITIES:
                        row["outcome"][key] = scale.to_pieces(value)
        for row in result["totals"].values():
            for key in ("sold", "waste", "short"):
                row[key] = scale.to_pieces(row[key])
        return result

    @app.get("/api/metrics")
    def metrics(request: Request, as_of: date | None = None):
        result = quality.metrics(request, as_of)
        if wants_pieces(request) and as_of is None:
            try:
                pairs = app.state.service.decision_pairs()
            except DBError as error:
                raise HTTPException(503, f"Журнал недоступен: {error}") from error
            result["journal"].update(decisions_summary(decision_deltas(pairs, app.state.piece_scale)))
            if app.state.report_refreshing:
                result["report_refreshing"] = True
        return result

    @app.get("/api/metrics/export")
    def export_results():
        directory = app.state.reports_dir()
        month = read_metrics(directory / "metrics.json").get("monthly") or {}
        path = replay_csv_path(directory, month)
        if path is None or not path.is_file():
            raise HTTPException(404, "Выгрузка расчёта пока недоступна")
        return FileResponse(
            path, media_type="text/csv; charset=utf-8",
            filename=f"autozakaz-results-{month['start']}_{month['end']}.csv",
        )

    @app.get("/api/log/export")
    def export(request: Request, units: str | None = None, start: date | None = None, end: date | None = None):
        if (start is None) != (end is None) or (start is not None and end is not None and start > end):
            raise HTTPException(422, "Укажите начало и конец периода в порядке дат")
        if units != "pieces" and start is None:
            return journal.export(request)
        try:
            log = app.state.service.export_log(start, end)
        except DBError as error:
            raise HTTPException(503, f"Журнал недоступен: {error}") from error
        filename = f"autozakaz-log-{start}_{end}.csv" if start is not None else "autozakaz-log.csv"
        return csv_response(filename, journal_csv_in_pieces(log, app.state.piece_scale) if units == "pieces" else log)

    @app.get("/api/log")
    def log(request: Request, store: int = Query(..., gt=0, le=SQLITE_MAX_INT), date: date = Query(...)):
        return journal.log(request, store, date)


OUTCOME_QUANTITIES = {
    "actual_sales", "recovered_demand", "recommended_sold", "recommended_waste", "recommended_short",
    "manager_sold", "manager_waste", "manager_short",
}
mimetypes.add_type("font/woff", ".woff")


async def nightly(service):
    while True:
        now = datetime.now(TIME_ZONE)
        midnight = datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=TIME_ZONE)
        await asyncio.sleep((midnight - now).total_seconds())
        try:
            await asyncio.to_thread(service.close_days)
        except Exception:
            logger.exception("Не удалось записать ночные факты")


async def refresh_reports(app, settings, *, check_interval=30):
    from .cli import evaluate

    while True:
        try:
            reports_dir = app.state.reports_dir()
            if report_needs_refresh(settings.data_dir, reports_dir):
                app.state.report_refreshing = True
                await asyncio.to_thread(
                    evaluate, publish_model=False, data_dir=settings.data_dir,
                    artifacts_dir=settings.artifacts_dir, reports_dir=reports_dir,
                )
        except Exception:
            logger.exception("Не удалось обновить отчёт по данным")
        finally:
            app.state.report_refreshing = False
        await asyncio.sleep(check_interval)


def create_app(service_instance=None, settings: Settings | None = None):
    provided_settings = settings is not None
    settings = Settings.from_env() if settings is None else settings

    @asynccontextmanager
    async def lifespan(app):
        service = service_instance
        app.state.backup_only = False
        app.state.report_refreshing = False
        if service is None:
            try:
                releases = load_releases(settings.artifacts_dir)
            except RuntimeError:
                if not (settings.data_dir / "daily.parquet").is_file():
                    raise
                logger.exception("Не удалось загрузить модель, используем прошлую неделю")
                releases = []
            if not releases and not (settings.data_dir / "daily.parquet").is_file():
                raise RuntimeError("Сначала запустите uv run python -m autozakaz all")
            daily, metadata = load_daily(settings.data_dir)
            if not releases:
                releases = [backup_release(daily, metadata, reports_dir())]
                app.state.backup_only = True
            storage = Journal(settings.data_dir / "app.db")
            service = AutoOrder(
                daily, releases, storage, demo=metadata["source"] != "1С",
                data_dir=settings.data_dir, recent_catalog=metadata.get("dataset") == LT_REPO,
            )
            app.state.order_storage = storage
        else:
            daily = None
        app.state.service = service
        if daily is not None:
            app.state.piece_scale = piece_scale(daily, service.releases[0].outcome_profile_before, demo=service.demo)
        else:
            app.state.piece_scale = PieceScale(1.0)
        await asyncio.to_thread(service.close_days)
        tasks = [asyncio.create_task(nightly(service))]
        if service_instance is None:
            tasks.append(asyncio.create_task(refresh_reports(app, settings)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="Автозаказ", lifespan=lifespan)

    def reports_dir():

        if provided_settings:
            return settings.reports_dir
        return REPORTS if REPORTS != _DEFAULT_REPORTS else settings.reports_dir

    app.state.reports_dir = reports_dir

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "font-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        if path.startswith("/api/"):

            headers.setdefault("Cache-Control", "no-store")
        elif path.startswith(("/assets/", "/fonts/")):

            headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        elif path == "/" or path.endswith(".html"):

            headers.setdefault("Cache-Control", "no-cache")
        return response

    app.include_router(system.router)
    included = app.router.routes[-1]

    if hasattr(included, "original_router"):
        app.router.routes[-1:] = system.router.routes
    register_piece_routes(app)
    if not FRONTEND.is_dir():
        logger.warning(
            "Собранный интерфейс не найден: %s. API доступен, но UI не отдаётся. "
            "Соберите фронтенд: npm --prefix frontend run build",
            FRONTEND,
        )

    app.mount("/", StaticFiles(directory=FRONTEND, html=True, check_dir=False), name="web")
    return app


app = create_app()
