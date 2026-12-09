import csv
import io
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query, Request

from ..repository import SQLITE_MAX_INT, DBError
from ..schema import Decisions, RecommendationResponse

router = APIRouter()


@router.get("/api/recommendation", response_model=RecommendationResponse)
def recommendation(
    request: Request, store: int = Query(..., gt=0, le=SQLITE_MAX_INT),
    delivery_date: date = Query(...), as_of: date | datetime | None = None,
):
    try:
        return request.app.state.service.recommendation(store, delivery_date, as_of)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error


@router.post("/api/decisions")
def decision(request: Request, payload: Decisions):
    try:
        saved = request.app.state.service.decide(payload.items)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["Номенклатура", "Количество"])
    writer.writerows([row["sku"], row["final_qty"]] for row in saved)
    return {"items": saved, "csv": stream.getvalue()}
