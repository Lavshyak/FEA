from __future__ import annotations

import hmac
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import Request

from .claims import Claims, parse_claims
from .crypto import hash_secret, parse_token
from .db import parse_iso
from .errors import FEAError, permission_denied, unauthenticated
from .jwt_auth import (
    SESSION_COOKIE_NAME,
    csrf_token_for_payload,
    decode_access_token,
)


@dataclass
class AppState:
    settings: Any
    db: Any
    api: Any
    web: Any
    limiter: "RateLimiter"


@dataclass
class TokenContext:
    token_id: int
    kind: str
    name: str
    owner: str
    forgejo_user_id: int | None
    token_prefix: str
    claims: Claims
    row: dict


@dataclass
class FEAUserContext:
    user: dict[str, Any]
    via: str  # cookie | jwt | control_token
    csrf_token: str | None = None
    expires_at: int | None = None
    request_token_id: int | None = None
    jti: str | None = None


class RateLimiter:
    def __init__(self, default_per_minute: int = 60):
        self.default_per_minute = default_per_minute
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, per_minute: int | None = None) -> bool:
        allowed, _retry_after = self.consume([(key, per_minute)])
        return allowed

    def consume(
        self, buckets: list[tuple[str, int | None]]
    ) -> tuple[bool, int]:
        """Check and record a hit in all buckets atomically.

        Returns (allowed, retry_after_seconds). If any bucket is exhausted no
        bucket is incremented.
        """
        now = time.monotonic()
        cutoff = now - 60.0
        normalized: list[tuple[str, int]] = []
        seen: set[str] = set()
        for key, per_minute in buckets:
            limit = self.default_per_minute if per_minute is None else per_minute
            if limit <= 0 or key in seen:
                continue
            seen.add(key)
            normalized.append((key, limit))
        with self._lock:
            retry_after = 0
            states: list[deque[float]] = []
            for key, limit in normalized:
                hits = self._hits.setdefault(key, deque())
                while hits and hits[0] < cutoff:
                    hits.popleft()
                if len(hits) >= limit:
                    wait = max(1, int(60.0 - (now - hits[0])) + 1)
                    retry_after = max(retry_after, wait)
                states.append(hits)
            if retry_after:
                return False, min(60, retry_after)
            for hits in states:
                hits.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def get_app_state(request: Request) -> AppState:
    return request.app.state.fea


def client_ip(request: Request) -> str:
    """Client IP from the ASGI server.

    X-Forwarded-For is deliberately ignored: there is no trusted-proxy
    configuration, so a client-supplied header must not bypass rate limits.
    """
    return request.client.host if request.client else "unknown"


def _rate_limited(retry_after: int) -> FEAError:
    return FEAError(
        429,
        "RATE_LIMITED",
        "Rate limit exceeded",
        headers={"Retry-After": str(max(1, retry_after))},
    )


def _consume_or_429(
    state: AppState, buckets: list[tuple[str, int | None]]
) -> None:
    allowed, retry_after = state.limiter.consume(buckets)
    if not allowed:
        raise _rate_limited(retry_after)


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header:
        raise unauthenticated("Missing Authorization header")
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise unauthenticated("Authorization header must be: Bearer <token>")
    return parts[1].strip()


def authenticate_action(request: Request) -> TokenContext:
    state = get_app_state(request)
    token = _bearer_token(request)
    kind, token_id, secret = parse_token(token)
    if kind != "action":
        raise permission_denied("Control token cannot be used for action API")

    row = state.db.get_token(token_id)
    if row is None or row["kind"] != "action":
        raise unauthenticated("Invalid FEA token")

    import hmac

    if not row["token_hash"] or not hmac.compare_digest(
        row["token_hash"], hash_secret(secret)
    ):
        raise unauthenticated("Invalid FEA token")

    if row["revoked_at"]:
        raise unauthenticated("Token has been revoked")
    expires_at = parse_iso(row["expires_at"])
    now = datetime.now(timezone.utc)
    if expires_at is None or expires_at <= now:
        raise unauthenticated("Token has expired")

    try:
        claims = parse_claims(
            row["claims_yaml"],
            default_forgejo_version=state.settings.forgejo_version,
            now=now,
            require_future=True,
        )
    except FEAError as exc:
        raise unauthenticated("Token has expired or has invalid claims") from exc

    if claims.expires_at <= now:
        raise unauthenticated("Token has expired")

    _consume_or_429(
        state,
        [
            (f"token:{token_id}", state.settings.default_rate_limit),
            (f"action-ip:{client_ip(request)}", state.settings.default_rate_limit),
        ],
    )

    state.db.touch_token_last_used(token_id)
    request.state.token_id = token_id
    request.state.actor_id = row["owner"]

    return TokenContext(
        token_id=token_id,
        kind="action",
        name=row["name"],
        owner=row["owner"],
        forgejo_user_id=row["forgejo_user_id"],
        token_prefix=row["token_prefix"],
        claims=claims,
        row=row,
    )


# ---- FEA user (web/control) authentication ------------------------------


def _active_fea_user(state: AppState, user_id: int) -> dict[str, Any]:
    user = state.db.get_fea_user(user_id)
    if user is None or user["status"] != "active":
        raise unauthenticated("FEA user is not active")
    return user


def _require_active_session(state: AppState, payload: dict[str, Any]) -> str:
    jti = str(payload["jti"])
    session = state.db.get_fea_session(jti)
    if session is None:
        raise unauthenticated("FEA session is not recognized")
    if session.get("revoked_at"):
        raise unauthenticated("FEA session has been revoked")
    if int(session["user_id"]) != int(payload["sub"]):
        raise unauthenticated("FEA session is invalid")
    expires_at = parse_iso(session.get("expires_at"))
    if expires_at is None or expires_at <= datetime.now(timezone.utc):
        raise unauthenticated("FEA session has expired")
    return jti


def _enforce_user_rate_limit(
    request: Request, state: AppState, user: dict[str, Any]
) -> None:
    limit = state.settings.default_rate_limit
    _consume_or_429(
        state,
        [
            (f"control-ip:{client_ip(request)}", limit),
            (f"fea-session:{int(user['id'])}", limit),
        ],
    )


def _from_session_cookie(request: Request, state: AppState) -> FEAUserContext:
    raw = request.cookies.get(SESSION_COOKIE_NAME, "")
    payload = decode_access_token(state.settings, raw)
    if payload is None:
        raise unauthenticated("FEA session is missing or expired")
    user = _active_fea_user(state, int(payload["sub"]))
    if (
        payload.get("role") != user["role"]
        or payload.get("username") != user["username"]
    ):
        raise unauthenticated("FEA session is stale; sign in again")
    jti = _require_active_session(state, payload)
    _enforce_user_rate_limit(request, state, user)
    csrf = csrf_token_for_payload(state.settings, payload)
    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        provided = request.headers.get("x-fea-csrf", "")
        if not provided or not hmac.compare_digest(provided, csrf):
            raise FEAError(
                403, "PERMISSION_DENIED", "Invalid or missing CSRF token"
            )
    request.state.actor_id = f"fea_user:{user['id']}"
    return FEAUserContext(
        user=user,
        via="cookie",
        csrf_token=csrf,
        expires_at=int(payload["exp"]),
        jti=jti,
    )


def _control_token_context(
    request: Request, state: AppState, raw_token: str
) -> FEAUserContext:
    kind, token_id, secret = parse_token(raw_token)
    if kind != "control":
        raise permission_denied("Action token cannot be used for control API")
    row = state.db.get_token(token_id)
    if row is None or row["kind"] != "control":
        raise unauthenticated("Invalid FEA control token")
    if not row["token_hash"] or not hmac.compare_digest(
        row["token_hash"], hash_secret(secret)
    ):
        raise unauthenticated("Invalid FEA control token")
    if row["revoked_at"]:
        raise unauthenticated("Control token has been revoked")
    expires_at = parse_iso(row["expires_at"])
    now = datetime.now(timezone.utc)
    if expires_at is None or expires_at <= now:
        raise unauthenticated("Control token has expired")
    try:
        parse_claims(
            row["claims_yaml"],
            default_forgejo_version=state.settings.forgejo_version,
            now=now,
            require_future=True,
        )
    except FEAError as exc:
        raise unauthenticated("Control token has invalid claims") from exc
    _consume_or_429(
        state,
        [
            (f"control-token:{token_id}", state.settings.default_rate_limit),
            (f"control-ip:{client_ip(request)}", state.settings.default_rate_limit),
        ],
    )
    if row["owner_user_id"] is None:
        raise permission_denied("Control token is not linked to a FEA user")
    user = _active_fea_user(state, int(row["owner_user_id"]))
    state.db.touch_token_last_used(token_id)
    request.state.token_id = token_id
    request.state.actor_id = f"fea_user:{user['id']}"
    return FEAUserContext(
        user=user,
        via="control_token",
        expires_at=int(expires_at.timestamp()),
        request_token_id=token_id,
    )


def authenticate_control(request: Request) -> FEAUserContext:
    """Authenticate a FEA user via cookie session, JWT bearer or control token."""
    state = get_app_state(request)
    header = request.headers.get("authorization", "")
    if not header:
        return _from_session_cookie(request, state)
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise unauthenticated("Authorization header must be: Bearer <token>")
    credential = parts[1].strip()
    if credential.startswith(("fea_act_", "fea_ctl_")):
        return _control_token_context(request, state, credential)
    payload = decode_access_token(state.settings, credential)
    if payload is None:
        raise unauthenticated("Invalid FEA access token")
    user = _active_fea_user(state, int(payload["sub"]))
    if (
        payload.get("role") != user["role"]
        or payload.get("username") != user["username"]
    ):
        raise unauthenticated("FEA access token is stale; sign in again")
    jti = _require_active_session(state, payload)
    _enforce_user_rate_limit(request, state, user)
    request.state.actor_id = f"fea_user:{user['id']}"
    return FEAUserContext(
        user=user,
        via="jwt",
        csrf_token=csrf_token_for_payload(state.settings, payload),
        expires_at=int(payload["exp"]),
        jti=jti,
    )


def authenticate_control_ready(request: Request) -> FEAUserContext:
    ctx = authenticate_control(request)
    if ctx.user.get("must_change_password"):
        raise FEAError(
            403,
            "PASSWORD_CHANGE_REQUIRED",
            "Password change is required before using the control API",
        )
    return ctx
