"""Authentication endpoints: registration, login, token refresh, and profile."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg.errors import UniqueViolation

from app.db import Database
from app.schemas import (
    RefreshTokenRequest,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
)
from app.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_app_settings,
    get_current_user,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


def _get_db(request: Request) -> Database:
    return request.app.state.db


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegisterRequest, request: Request) -> dict[str, Any]:
    db = _get_db(request)
    pw_hash = hash_password(payload.password)
    try:
        with db.transaction() as conn:
            row = conn.execute(
                """
                INSERT INTO users (email, full_name, password_hash, role)
                VALUES (%s, %s, %s, %s)
                RETURNING id, email, full_name, role, created_at
                """,
                (payload.email, payload.full_name.strip(), pw_hash, payload.role),
            ).fetchone()
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc
    assert row is not None
    return dict(row)


@router.post("/login", response_model=TokenResponse)
def login(payload: UserLoginRequest, request: Request) -> TokenResponse:
    db = _get_db(request)
    settings = get_app_settings(request)

    with db.connection() as conn:
        user = conn.execute(
            "SELECT id, email, password_hash, role FROM users WHERE email = %s",
            (payload.email,),
        ).fetchone()

    if user is None or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    user_id = str(user["id"])
    role = str(user["role"])
    return TokenResponse(
        access_token=create_access_token(user_id, role, settings),
        refresh_token=create_refresh_token(user_id, role, settings),
        expires_in_seconds=settings.jwt_access_expire_minutes * 60,
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(payload: RefreshTokenRequest, request: Request) -> TokenResponse:
    db = _get_db(request)
    settings = get_app_settings(request)
    decoded = decode_token(payload.refresh_token, settings, expected_type="refresh")
    user_id = decoded["sub"]

    with db.connection() as conn:
        user = conn.execute(
            "SELECT id, role FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer exists",
        )

    role = str(user["role"])
    return TokenResponse(
        access_token=create_access_token(str(user["id"]), role, settings),
        refresh_token=create_refresh_token(str(user["id"]), role, settings),
        expires_in_seconds=settings.jwt_access_expire_minutes * 60,
    )


@router.get("/me", response_model=UserResponse)
def me(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = _get_db(request)
    with db.connection() as conn:
        row = conn.execute(
            "SELECT id, email, full_name, role, created_at FROM users WHERE id = %s",
            (current_user["user_id"],),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return dict(row)
