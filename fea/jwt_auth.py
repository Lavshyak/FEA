from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from .config import Settings

SESSION_COOKIE_NAME = "fea_session"
JWT_ALGORITHM = "HS256"


def jwt_signing_key(settings: Settings) -> bytes:
    if settings.jwt_secret:
        return settings.jwt_secret.encode("utf-8")
    return hmac.new(
        settings.cookie_key_bytes(), b"fea-jwt-access-v1", hashlib.sha256
    ).digest()


def csrf_for_jti(signing_key: bytes, jti: str) -> str:
    return hmac.new(
        signing_key, b"fea-csrf-v1:" + jti.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def issue_access_token(
    settings: Settings,
    user: dict[str, Any],
    *,
    jti: str | None = None,
    expires_at: datetime | None = None,
) -> tuple[str, int, str, str]:
    """Return (jwt, expires_at_epoch, jti, csrf_token)."""
    key = jwt_signing_key(settings)
    now = datetime.now(timezone.utc)
    ttl = max(30, int(settings.session_ttl_seconds))
    expires = expires_at or (now + timedelta(seconds=ttl))
    resolved_jti = jti or secrets.token_hex(16)
    payload = {
        "sub": str(user["id"]),
        "username": user["username"],
        "role": user["role"],
        "typ": "fea_access",
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": resolved_jti,
        "rnd": secrets.token_hex(8),
    }
    token = jwt.encode(payload, key, algorithm=JWT_ALGORITHM)
    return token, int(expires.timestamp()), resolved_jti, csrf_for_jti(key, resolved_jti)


def decode_access_token(settings: Settings, token: str) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        payload = jwt.decode(
            token,
            jwt_signing_key(settings),
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub", "jti", "typ"]},
        )
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "fea_access":
        return None
    if not isinstance(payload.get("sub"), str) or not isinstance(payload.get("jti"), str):
        return None
    return payload


def csrf_token_for_payload(settings: Settings, payload: dict[str, Any]) -> str:
    return csrf_for_jti(jwt_signing_key(settings), str(payload["jti"]))
