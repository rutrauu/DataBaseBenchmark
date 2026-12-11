"""Idempotent ACID transfer endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import JSONResponse

from app.schemas import TransferCreateRequest, TransferResponse
from app.security import get_current_user
from app.services.ledger_service import LedgerService

router = APIRouter(prefix="/api/v1/transfers", tags=["Transfers"])


@router.post("", response_model=TransferResponse, status_code=status.HTTP_201_CREATED)
def create_transfer(
    payload: TransferCreateRequest,
    request: Request,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    ledger: LedgerService = request.app.state.ledger
    body, status_code, replayed = ledger.execute_transfer(
        user_id=current_user["user_id"],
        role=current_user["role"],
        idempotency_key=idempotency_key,
        payload=payload,
    )
    return JSONResponse(
        status_code=status_code,
        content=body,
        headers={"X-Idempotent-Replayed": "true" if replayed else "false"},
    )
