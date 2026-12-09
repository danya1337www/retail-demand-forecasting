from datetime import timedelta

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..config import LEAD_DAYS
from ..repository import DBError

router = APIRouter()


@router.get("/api/health")
def health(request: Request):
    service = request.app.state.service
    try:
        return service.health()
    except DBError as error:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": f"Журнал недоступен: {error}"},
        )


@router.get("/api/stores")
def stores(request: Request):
    service = request.app.state.service
    return {
        "stores": list(service.stores), "as_of": service.clock(), "demo": service.demo,
        "delivery_date": min(service.last_delivery, service.clock() + timedelta(days=LEAD_DAYS)),
        "first_delivery": service.first_delivery, "last_delivery": service.last_delivery, "lead_days": LEAD_DAYS,
    }
