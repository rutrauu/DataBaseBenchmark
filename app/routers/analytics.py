"""Partition-pruned analytics & benchmark summary endpoints."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request, Response

from app.schemas import MonthlyAnalyticsResponse
from app.services.ledger_service import LedgerService

router = APIRouter(prefix="/api/v1", tags=["Analytics & Benchmarks"])

BENCHMARKS_FILE = Path(__file__).resolve().parent.parent.parent / "benchmarks" / "results.json"


@router.get("/analytics/monthly-summary", response_model=MonthlyAnalyticsResponse)
def get_monthly_summary(
    request: Request,
    response: Response,
    month: str = Query(default="2026-06", pattern=r"^\d{4}-\d{2}$"),
) -> dict[str, Any]:
    ledger: LedgerService = request.app.state.ledger
    data, cache_status = ledger.get_monthly_summary(month)
    response.headers["X-Cache"] = cache_status
    return data


@router.get("/benchmarks/summary")
def get_benchmark_summary() -> dict[str, Any]:
    if not BENCHMARKS_FILE.exists():
        return {
            "status": "not_generated",
            "message": (
                "No benchmark results found yet. Run `python scripts/seed_1m.py` "
                "followed by `python scripts/run_benchmarks.py`."
            ),
        }
    return json.loads(BENCHMARKS_FILE.read_text(encoding="utf-8"))
