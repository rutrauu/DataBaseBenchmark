"""Offline unit tests for core security, cursor encoding, hashing, and Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.config import Settings
from app.schemas import (
    AccountCreateRequest,
    TransferCreateRequest,
    UserRegisterRequest,
    compute_request_hash,
    decode_cursor,
    encode_cursor,
)
from app.security import (
    create_access_token,
    create_refresh_token,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)


def test_argon2_password_hash_and_verify() -> None:
    hashed = hash_password("CorrectHorseBatteryStaple!")
    assert hashed.startswith("$argon2")
    assert verify_password("CorrectHorseBatteryStaple!", hashed) is True
    assert verify_password("WrongPassword!", hashed) is False


def test_jwt_access_and_refresh_lifecycle() -> None:
    settings = Settings(jwt_secret_key="unit-test-secret-key-32-chars-minimum")
    uid = str(uuid.uuid4())
    access = create_access_token(uid, "user", settings)
    refresh = create_refresh_token(uid, "user", settings)

    decoded_access = decode_token(access, settings, expected_type="access")
    assert decoded_access["sub"] == uid
    assert decoded_access["role"] == "user"

    # Refresh token rejected when access token is expected
    with pytest.raises(HTTPException) as exc_info:
        decode_token(refresh, settings, expected_type="access")
    assert exc_info.value.status_code == 401

    # Expired token rejected
    expired = create_token(uid, "user", "access", settings, timedelta(seconds=-5))
    with pytest.raises(HTTPException) as exc_exp:
        decode_token(expired, settings, expected_type="access")
    assert exc_exp.value.status_code == 401


def test_cursor_encode_decode_roundtrip() -> None:
    now = datetime(2026, 6, 15, 12, 30, 45, 123456, tzinfo=UTC)
    entry_id = uuid.uuid4()
    token = encode_cursor(now, entry_id)
    decoded_ts, decoded_id = decode_cursor(token)
    assert decoded_ts == now
    assert decoded_id == entry_id

    with pytest.raises(ValueError):
        decode_cursor("not-a-valid-base64-cursor!!!")


def test_canonical_request_hash_is_order_independent() -> None:
    h1 = compute_request_hash({"b": 2, "a": 1, "nested": {"y": 10, "x": 20}})
    h2 = compute_request_hash({"nested": {"x": 20, "y": 10}, "a": 1, "b": 2})
    assert len(h1) == 64
    assert h1 == h2


def test_pydantic_schema_validations() -> None:
    acc_a = uuid.uuid4()
    acc_b = uuid.uuid4()

    # Valid transfer normalizes currency
    tx = TransferCreateRequest(
        source_account_id=acc_a,
        destination_account_id=acc_b,
        amount_cents=5000,
        currency="usd",
    )
    assert tx.currency == "USD"

    # Reject zero/negative amount
    with pytest.raises(ValidationError):
        TransferCreateRequest(
            source_account_id=acc_a,
            destination_account_id=acc_b,
            amount_cents=0,
            currency="USD",
        )

    # Reject identical source & destination
    with pytest.raises(ValidationError):
        TransferCreateRequest(
            source_account_id=acc_a,
            destination_account_id=acc_a,
            amount_cents=100,
            currency="USD",
        )

    # Reject invalid currency & negative opening balance
    with pytest.raises(ValidationError):
        AccountCreateRequest(currency="US1", initial_balance_cents=0)
    with pytest.raises(ValidationError):
        AccountCreateRequest(currency="USD", initial_balance_cents=-1)

    # Reject invalid email
    with pytest.raises(ValidationError):
        UserRegisterRequest(email="invalid-email", full_name="Alice", password="Password123!")
