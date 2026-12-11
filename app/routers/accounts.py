"""Account management & keyset-paginated statement endpoints."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.schemas import AccountCreateRequest, AccountResponse, StatementResponse
from app.security import get_current_user
from app.services.ledger_service import LedgerService

router = APIRouter(prefix="/api/v1/accounts", tags=["Accounts & Statements"])


def _get_ledger(request: Request) -> LedgerService:
    return request.app.state.ledger


@router.post("", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
def create_account(
    payload: AccountCreateRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ledger = _get_ledger(request)
    return ledger.create_account(
        user_id=current_user["user_id"],
        currency=payload.currency,
        initial_balance_cents=payload.initial_balance_cents,
    )


@router.get("", response_model=list[AccountResponse])
def list_accounts(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    ledger = _get_ledger(request)
    return ledger.list_accounts(current_user["user_id"])


@router.get("/{account_id}", response_model=AccountResponse)
def get_account(
    account_id: UUID,
    request: Request,
    response: Response,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ledger = _get_ledger(request)
    account, cache_status = ledger.get_account(
        account_id=account_id,
        user_id=current_user["user_id"],
        role=current_user["role"],
    )
    response.headers["X-Cache"] = cache_status
    return account


@router.get("/{account_id}/statement", response_model=StatementResponse)
def get_account_statement(
    account_id: UUID,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ledger = _get_ledger(request)
    return ledger.get_account_statement(
        account_id=account_id,
        user_id=current_user["user_id"],
        role=current_user["role"],
        limit=limit,
        cursor=cursor,
    )
