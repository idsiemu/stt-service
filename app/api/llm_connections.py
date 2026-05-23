from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.auth import CurrentUser
from app.api.errors import ApiError
from app.security.crypto import decrypt_secret, encrypt_secret
from app.settings import get_settings
from app.storage.db import session_scope
from app.storage.orm import LlmConnection, OAuthDeviceFlow

router = APIRouter(prefix="/llm-connections", tags=["llm-connections"])

CODEX_AUTH_ISSUER = "https://auth.openai.com"
CODEX_DEVICE_VERIFICATION_URI = f"{CODEX_AUTH_ISSUER}/codex/device"
CODEX_OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CODEX_OAUTH_TOKEN_URL = f"{CODEX_AUTH_ISSUER}/oauth/token"
CODEX_DEVICE_CALLBACK_URI = f"{CODEX_AUTH_ISSUER}/deviceauth/callback"
CODEX_DEVICE_EXPIRES_SECONDS = 15 * 60


class CodexBindRequest(BaseModel):
    account_email: str | None = Field(default=None, max_length=255)
    model: str = Field(default="gpt-5-codex", max_length=128)
    access_token: str = Field(min_length=1, max_length=20000)
    refresh_token: str | None = Field(default=None, max_length=20000)
    scopes: list[str] = Field(default_factory=list)


class CodexDeviceStartRequest(BaseModel):
    model: str = Field(default="gpt-5-codex", max_length=128)


class OpenAiApiKeyBindRequest(BaseModel):
    account_email: str | None = Field(default=None, max_length=255)
    model: str = Field(default="gpt-4.1-mini", max_length=128)
    api_key: str = Field(min_length=1, max_length=20000)
    scopes: list[str] = Field(default_factory=list)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _public_connection(conn: LlmConnection) -> dict[str, Any]:
    return {
        "connection_id": conn.id,
        "provider": conn.provider,
        "account_email": conn.account_email,
        "model": conn.model,
        "status": conn.status,
        "scopes": conn.scopes or [],
        "created_at": conn.created_at.isoformat() if conn.created_at else None,
        "updated_at": conn.updated_at.isoformat() if conn.updated_at else None,
    }


def _codex_device_error(status_code: int, error_code: str, message: str, details: dict[str, Any] | None = None) -> ApiError:
    return ApiError(status_code=status_code, error_code=error_code, message=message, details=details or {})


def _request_codex_device_code() -> dict[str, Any]:
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            resp = client.post(
                f"{CODEX_AUTH_ISSUER}/api/accounts/deviceauth/usercode",
                json={"client_id": CODEX_OAUTH_CLIENT_ID},
                headers={"Content-Type": "application/json"},
            )
    except Exception as exc:
        raise _codex_device_error(
            502,
            "CODEX_DEVICE_CODE_REQUEST_FAILED",
            "failed to request Codex device code",
            {"reason": str(exc)},
        ) from exc

    if resp.status_code != 200:
        raise _codex_device_error(
            502,
            "CODEX_DEVICE_CODE_REQUEST_FAILED",
            "Codex device code request failed",
            {"status_code": resp.status_code},
        )

    payload = resp.json()
    user_code = str(payload.get("user_code") or "").strip()
    device_auth_id = str(payload.get("device_auth_id") or "").strip()
    if not user_code or not device_auth_id:
        raise _codex_device_error(
            502,
            "CODEX_DEVICE_CODE_INCOMPLETE",
            "Codex device code response was incomplete",
        )
    return payload


def _poll_codex_authorization(device_auth_id: str, user_code: str) -> dict[str, Any] | None:
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            resp = client.post(
                f"{CODEX_AUTH_ISSUER}/api/accounts/deviceauth/token",
                json={"device_auth_id": device_auth_id, "user_code": user_code},
                headers={"Content-Type": "application/json"},
            )
    except Exception as exc:
        raise _codex_device_error(
            502,
            "CODEX_DEVICE_POLL_FAILED",
            "failed to poll Codex device authorization",
            {"reason": str(exc)},
        ) from exc

    if resp.status_code in {403, 404}:
        return None
    if resp.status_code != 200:
        raise _codex_device_error(
            502,
            "CODEX_DEVICE_POLL_FAILED",
            "Codex device authorization polling failed",
            {"status_code": resp.status_code},
        )

    payload = resp.json()
    authorization_code = str(payload.get("authorization_code") or "").strip()
    code_verifier = str(payload.get("code_verifier") or "").strip()
    if not authorization_code or not code_verifier:
        raise _codex_device_error(
            502,
            "CODEX_DEVICE_AUTHORIZATION_INCOMPLETE",
            "Codex device authorization response was incomplete",
        )
    return payload


def _exchange_codex_tokens(authorization_code: str, code_verifier: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            resp = client.post(
                CODEX_OAUTH_TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": authorization_code,
                    "redirect_uri": CODEX_DEVICE_CALLBACK_URI,
                    "client_id": CODEX_OAUTH_CLIENT_ID,
                    "code_verifier": code_verifier,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except Exception as exc:
        raise _codex_device_error(
            502,
            "CODEX_TOKEN_EXCHANGE_FAILED",
            "failed to exchange Codex device authorization for tokens",
            {"reason": str(exc)},
        ) from exc

    if resp.status_code != 200:
        raise _codex_device_error(
            502,
            "CODEX_TOKEN_EXCHANGE_FAILED",
            "Codex token exchange failed",
            {"status_code": resp.status_code},
        )

    payload = resp.json()
    if not str(payload.get("access_token") or "").strip():
        raise _codex_device_error(
            502,
            "CODEX_TOKEN_EXCHANGE_INCOMPLETE",
            "Codex token exchange response did not include an access token",
        )
    return payload


@router.post("/codex", status_code=status.HTTP_201_CREATED)
def bind_codex(payload: CodexBindRequest, current_user: CurrentUser) -> dict[str, Any]:
    settings = get_settings()
    with session_scope() as session:
        conn = LlmConnection(
            id=_new_id("llmconn"),
            user_id=current_user.id,
            provider="codex",
            account_email=payload.account_email,
            model=payload.model,
            status="connected",
            encrypted_access_token=encrypt_secret(payload.access_token, settings.llm_token_encryption_key),
            encrypted_refresh_token=(
                encrypt_secret(payload.refresh_token, settings.llm_token_encryption_key)
                if payload.refresh_token
                else None
            ),
            scopes=payload.scopes,
        )
        session.add(conn)
        session.flush()
        return _public_connection(conn)


@router.post("/codex/device/start", status_code=status.HTTP_201_CREATED)
def start_codex_device_flow(payload: CodexDeviceStartRequest, current_user: CurrentUser) -> dict[str, Any]:
    settings = get_settings()
    device_data = _request_codex_device_code()
    user_code = str(device_data["user_code"]).strip()
    device_auth_id = str(device_data["device_auth_id"]).strip()
    interval = max(3, int(device_data.get("interval") or 5))
    expires_in = int(device_data.get("expires_in") or CODEX_DEVICE_EXPIRES_SECONDS)
    expires_at = datetime.now(UTC) + timedelta(seconds=max(60, expires_in))
    device_session_id = _new_id("devsess")

    with session_scope() as session:
        flow = OAuthDeviceFlow(
            id=device_session_id,
            user_id=current_user.id,
            provider="codex",
            encrypted_device_auth_id=encrypt_secret(device_auth_id, settings.llm_token_encryption_key),
            user_code=user_code,
            verification_uri=CODEX_DEVICE_VERIFICATION_URI,
            status="pending",
            model=payload.model,
            interval_sec=interval,
            expires_at=expires_at.replace(tzinfo=None),
        )
        session.add(flow)
        session.flush()
        return {
            "deviceSessionId": flow.id,
            "verificationUri": flow.verification_uri,
            "userCode": flow.user_code,
            "expiresIn": expires_in,
            "interval": flow.interval_sec,
            "status": flow.status,
        }


@router.get("/codex/device/status/{device_session_id}")
def get_codex_device_flow_status(device_session_id: str, current_user: CurrentUser) -> dict[str, Any]:
    settings = get_settings()
    now = datetime.now(UTC).replace(tzinfo=None)

    with session_scope() as session:
        flow = session.scalar(
            select(OAuthDeviceFlow).where(
                OAuthDeviceFlow.id == device_session_id,
                OAuthDeviceFlow.user_id == current_user.id,
                OAuthDeviceFlow.provider == "codex",
            )
        )
        if flow is None:
            raise ApiError(
                status_code=404,
                error_code="OAUTH_DEVICE_FLOW_NOT_FOUND",
                message="OAuth device flow does not exist",
                details={"device_session_id": device_session_id},
            )

        if flow.status == "connected" and flow.llm_connection_id:
            conn = session.get(LlmConnection, flow.llm_connection_id)
            return {
                "status": "connected",
                "connectionId": flow.llm_connection_id,
                "provider": "codex",
                "accountEmail": conn.account_email if conn else None,
                "model": conn.model if conn else flow.model,
            }

        if flow.status == "expired" or flow.expires_at <= now:
            flow.status = "expired"
            return {"status": "expired"}

        device_auth_id = decrypt_secret(flow.encrypted_device_auth_id, settings.llm_token_encryption_key)
        authorization = _poll_codex_authorization(device_auth_id, flow.user_code)
        if authorization is None:
            return {"status": "pending"}

        tokens = _exchange_codex_tokens(
            str(authorization["authorization_code"]),
            str(authorization["code_verifier"]),
        )
        expires_in = tokens.get("expires_in")
        token_expires_at = None
        if expires_in is not None:
            token_expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_in))
            token_expires_at = token_expires_at.replace(tzinfo=None)

        conn = LlmConnection(
            id=_new_id("llmconn"),
            user_id=current_user.id,
            provider="codex",
            account_email=None,
            model=flow.model,
            status="connected",
            encrypted_access_token=encrypt_secret(str(tokens["access_token"]), settings.llm_token_encryption_key),
            encrypted_refresh_token=(
                encrypt_secret(str(tokens["refresh_token"]), settings.llm_token_encryption_key)
                if tokens.get("refresh_token")
                else None
            ),
            token_expires_at=token_expires_at,
            scopes=["codex", "chatgpt"],
        )
        session.add(conn)
        session.flush()
        flow.status = "connected"
        flow.completed_at = datetime.now(UTC).replace(tzinfo=None)
        flow.llm_connection_id = conn.id
        return {
            "status": "connected",
            "connectionId": conn.id,
            "provider": conn.provider,
            "accountEmail": conn.account_email,
            "model": conn.model,
        }


@router.post("/openai-api-key", status_code=status.HTTP_201_CREATED)
def bind_openai_api_key(payload: OpenAiApiKeyBindRequest, current_user: CurrentUser) -> dict[str, Any]:
    settings = get_settings()
    with session_scope() as session:
        conn = LlmConnection(
            id=_new_id("llmconn"),
            user_id=current_user.id,
            provider="openai_api_key",
            account_email=payload.account_email,
            model=payload.model,
            status="connected",
            encrypted_api_key=encrypt_secret(payload.api_key, settings.llm_token_encryption_key),
            scopes=payload.scopes,
        )
        session.add(conn)
        session.flush()
        return _public_connection(conn)


@router.get("")
def list_connections(current_user: CurrentUser) -> dict[str, Any]:
    with session_scope() as session:
        conns = session.scalars(
            select(LlmConnection)
            .where(LlmConnection.user_id == current_user.id)
            .where(LlmConnection.revoked_at.is_(None))
            .where(LlmConnection.status == "connected")
            .order_by(LlmConnection.created_at.desc())
        ).all()
        return {"connections": [_public_connection(c) for c in conns]}


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(connection_id: str, current_user: CurrentUser) -> Response:
    with session_scope() as session:
        conn = session.scalar(
            select(LlmConnection).where(
                LlmConnection.id == connection_id,
                LlmConnection.user_id == current_user.id,
                LlmConnection.revoked_at.is_(None),
            )
        )
        if conn is None:
            raise ApiError(
                status_code=404,
                error_code="LLM_CONNECTION_NOT_FOUND",
                message="LLM connection does not exist",
                details={"connection_id": connection_id},
            )
        conn.status = "revoked"
        conn.revoked_at = datetime.now(UTC)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
