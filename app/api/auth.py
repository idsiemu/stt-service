from __future__ import annotations

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.api.errors import ApiError
from app.security.jwt import create_jwt, decode_jwt
from app.security.passwords import hash_password, verify_password
from app.settings import get_settings
from app.storage.db import session_scope
from app.storage.orm import LlmConnection, UserAccount

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    password_confirm: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = _normalize_email(value)
        if "@" not in value or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("valid email is required")
        return value


class LoginRequest(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = _normalize_email(value)
        if "@" not in value or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("valid email is required")
        return value


class AuthResponse(BaseModel):
    user_id: str
    email: str
    access_token: str
    token_type: str = "bearer"
    display_name: str | None = None
    has_llm_connection: bool = False
    active_llm_connection: dict | None = None


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _issue_token(user_id: str) -> str:
    settings = get_settings()
    return create_jwt(
        subject=user_id,
        secret=settings.jwt_secret_key,
        expires_in_seconds=settings.jwt_expires_minutes * 60,
    )


def _public_connection(conn: LlmConnection) -> dict:
    return {
        "connectionId": conn.id,
        "provider": conn.provider,
        "accountEmail": conn.account_email,
        "model": conn.model,
        "status": conn.status,
    }


def _active_llm_connection_for_user(user_id: str) -> dict | None:
    with session_scope() as session:
        conn = session.scalar(
            select(LlmConnection)
            .where(LlmConnection.user_id == user_id)
            .where(LlmConnection.revoked_at.is_(None))
            .where(LlmConnection.status == "connected")
            .order_by(LlmConnection.created_at.desc())
        )
        return _public_connection(conn) if conn is not None else None


def _auth_response(user: UserAccount, token: str) -> AuthResponse:
    active = _active_llm_connection_for_user(user.id)
    return AuthResponse(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        access_token=token,
        has_llm_connection=active is not None,
        active_llm_connection=active,
    )


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=AuthResponse)
def register(payload: RegisterRequest) -> AuthResponse:
    if payload.password != payload.password_confirm:
        raise ApiError(
            status_code=422,
            error_code="PASSWORD_MISMATCH",
            message="password and password_confirm do not match",
            details={},
        )
    email = _normalize_email(payload.email)
    with session_scope() as session:
        existing = session.scalar(select(UserAccount).where(UserAccount.email == email))
        if existing is not None:
            raise ApiError(
                status_code=409,
                error_code="EMAIL_ALREADY_REGISTERED",
                message="email is already registered",
                details={"email": email},
            )
        user = UserAccount(
            id=_new_id("usr"),
            email=email,
            password_hash=hash_password(payload.password),
            display_name=payload.display_name,
        )
        session.add(user)
        session.flush()
        token = _issue_token(user.id)
        return _auth_response(user, token)


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest) -> AuthResponse:
    email = _normalize_email(payload.email)
    with session_scope() as session:
        user = session.scalar(select(UserAccount).where(UserAccount.email == email))
        if user is None or user.disabled_at is not None or not verify_password(payload.password, user.password_hash):
            raise ApiError(
                status_code=403,
                error_code="INVALID_CREDENTIALS",
                message="email or password is invalid",
                details={},
            )
        token = _issue_token(user.id)
        return _auth_response(user, token)


def get_current_user(authorization: Annotated[str | None, Header()] = None) -> UserAccount:
    if not authorization:
        raise ApiError(
            status_code=401,
            error_code="AUTH_REQUIRED",
            message="Authorization header with Bearer JWT is required",
            details={},
        )
    match = re.match(r"^Bearer\s+(.+)$", authorization)
    if not match:
        raise ApiError(
            status_code=401,
            error_code="AUTH_REQUIRED",
            message="Authorization header with Bearer JWT is required",
            details={},
        )
    token = match.group(1)
    try:
        payload = decode_jwt(token, secret=get_settings().jwt_secret_key)
        user_id = str(payload["sub"])
    except Exception as e:
        raise ApiError(
            status_code=403,
            error_code="AUTH_INVALID",
            message="JWT is invalid or expired",
            details={},
        ) from e
    with session_scope() as session:
        user = session.get(UserAccount, user_id)
        if user is None or user.disabled_at is not None:
            raise ApiError(
                status_code=403,
                error_code="AUTH_INVALID",
                message="JWT is invalid or expired",
                details={},
            )
        session.expunge(user)
        return user


CurrentUser = Annotated[UserAccount, Depends(get_current_user)]


@router.get("/me")
def me(current_user: CurrentUser) -> dict:
    active = _active_llm_connection_for_user(current_user.id)
    return {
        "user": {
            "id": current_user.id,
            "email": current_user.email,
            "displayName": current_user.display_name,
        },
        "isAuthenticated": True,
        "hasLlmConnection": active is not None,
        "activeLlmConnection": active,
    }


def register_api_token_auth(app):  # Backward-compatible no-op for older imports.
    return None


def _auth_error(*, status_code: int, error_code: str, message: str, request_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"error_code": error_code, "message": message, "details": {}, "request_id": request_id}},
    )
