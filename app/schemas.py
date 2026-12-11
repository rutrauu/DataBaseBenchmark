"""Pydantic v2 schemas, keyset cursor codec, and deterministic request hashing."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


def encode_cursor(created_at: datetime, entry_id: UUID | str) -> str:
    """Encode (created_at, id) keyset position into a URL-safe base64 token."""
    raw = json.dumps(
        {"created_at": created_at.isoformat(), "id": str(entry_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    """Decode a URL-safe base64 keyset cursor into (created_at, id)."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        created_at = datetime.fromisoformat(data["created_at"])
        entry_id = UUID(data["id"])
        return created_at, entry_id
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Malformed pagination cursor") from exc


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hex digest of a request body for idempotency checks."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- Auth Schemas ---


class UserRegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="user", pattern="^(user|merchant)$")

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if "@" not in normalized or "." not in normalized.split("@")[-1]:
            raise ValueError("Invalid email address format")
        return normalized


class UserLoginRequest(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_seconds: int


class UserResponse(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: str
    created_at: datetime


# --- Account Schemas ---


class AccountCreateRequest(BaseModel):
    currency: str = Field(default="USD", min_length=3, max_length=3)
    initial_balance_cents: int = Field(default=0, ge=0, le=1_000_000_000_00)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        code = value.strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise ValueError("Currency must be a 3-letter ISO code (e.g. USD)")
        return code


class AccountResponse(BaseModel):
    id: UUID
    user_id: UUID
    currency: str
    balance_cents: int
    status: str
    version: int
    created_at: datetime
    updated_at: datetime


# --- Transfer & Statement Schemas ---


class TransferCreateRequest(BaseModel):
    source_account_id: UUID
    destination_account_id: UUID
    amount_cents: int = Field(..., gt=0, le=100_000_000_00)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    category: str = Field(default="transfer", min_length=1, max_length=40)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        code = value.strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise ValueError("Currency must be a 3-letter ISO code (e.g. USD)")
        return code

    @model_validator(mode="after")
    def ensure_distinct_accounts(self) -> TransferCreateRequest:
        if self.source_account_id == self.destination_account_id:
            raise ValueError("source_account_id and destination_account_id must be distinct")
        return self


class TransferResponse(BaseModel):
    transaction_id: UUID
    source_account_id: UUID
    destination_account_id: UUID
    amount_cents: int
    currency: str
    status: str
    category: str
    created_at: datetime


class LedgerEntryItem(BaseModel):
    id: UUID
    transaction_id: UUID
    account_id: UUID
    entry_type: str
    amount_cents: int
    currency: str
    category: str
    created_at: datetime


class StatementResponse(BaseModel):
    account_id: UUID
    items: list[LedgerEntryItem]
    next_cursor: str | None = None
    has_more: bool


# --- Analytics & Health Schemas ---


class MonthlyCategoryBreakdown(BaseModel):
    category: str
    entry_type: str
    entry_count: int
    total_volume_cents: int


class MonthlyAnalyticsResponse(BaseModel):
    month: str
    breakdown: list[MonthlyCategoryBreakdown]


class HealthResponse(BaseModel):
    status: str
    postgres: dict[str, Any]
    redis: dict[str, Any]
