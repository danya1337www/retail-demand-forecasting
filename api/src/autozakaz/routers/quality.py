from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request

from ..repository import SQLITE_MAX_INT, DBError

router = APIRouter()


@router.get("/api/review")
def review(
    request: Request,
    store: int = Query(..., gt=0, le=SQLITE_MAX_INT),
    date: date = Query(...),
    as_of: date | None = None,
):
    try:
        return request.app.state.service.review(store, date, as_of)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error


@router.get("/api/metrics")
def metrics(request: Request, as_of: date | None = None):
    service = request.app.state.service
    try:
        return service.metrics(as_of, request.app.state.reports_dir())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error
