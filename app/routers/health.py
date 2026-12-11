"""Service health check endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.schemas import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
def health_check(request: Request) -> JSONResponse:
    db = request.app.state.db
    redis_svc = request.app.state.redis

    pg_status = {"healthy": False}
    redis_status = {"healthy": False}

    try:
        pg_latency = db.ping()
        pg_status = {"healthy": True, "latency_ms": pg_latency}
    except Exception as exc:  # noqa: BLE001
        pg_status = {"healthy": False, "error": str(exc)}

    try:
        redis_latency = redis_svc.ping()
        redis_status = {"healthy": True, "latency_ms": redis_latency}
    except Exception as exc:  # noqa: BLE001
        redis_status = {"healthy": False, "error": str(exc)}

    overall_healthy = pg_status["healthy"] and redis_status["healthy"]
    payload = {
        "status": "healthy" if overall_healthy else "degraded",
        "postgres": pg_status,
        "redis": redis_status,
    }
    return JSONResponse(status_code=200 if overall_healthy else 503, content=payload)
