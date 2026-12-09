from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from ..repository import SQLITE_MAX_INT, DBError

router = APIRouter()


def csv_response(filename, content):
    return Response(
        "\ufeff" + content, media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/log")
def log(request: Request, store: int = Query(..., gt=0, le=SQLITE_MAX_INT), date: date = Query(...)):
    try:
        return request.app.state.service.history(store, date)
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error


@router.get("/api/log/export")
def export(request: Request):
    try:
        return csv_response("autozakaz-log.csv", request.app.state.service.export_log())
    except DBError as error:
        raise HTTPException(503, f"Журнал недоступен: {error}") from error
