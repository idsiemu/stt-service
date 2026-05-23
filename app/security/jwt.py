from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode("ascii"))


def create_jwt(*, subject: str, secret: str, expires_in_seconds: int) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": subject, "iat": now, "exp": now + expires_in_seconds}
    signing_input = ".".join(
        [
            _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8")),
            _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8")),
        ]
    )
    signature = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(signature)}"


def decode_jwt(token: str, *, secret: str) -> dict[str, Any]:
    try:
        header_raw, payload_raw, signature_raw = token.split(".", 2)
        signing_input = f"{header_raw}.{payload_raw}"
        expected = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
        supplied = _b64url_decode(signature_raw)
        if not hmac.compare_digest(expected, supplied):
            raise ValueError("invalid jwt signature")
        header = json.loads(_b64url_decode(header_raw))
        if header.get("alg") != "HS256":
            raise ValueError("unsupported jwt alg")
        payload = json.loads(_b64url_decode(payload_raw))
        exp = int(payload.get("exp", 0))
        if exp < int(time.time()):
            raise ValueError("jwt expired")
        return payload
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("invalid jwt") from e
