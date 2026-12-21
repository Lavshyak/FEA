from __future__ import annotations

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


class RateLimiter:
    def __init__(self, default_per_minute: int = 60):
        self.default_per_minute = default_per_minute
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, per_minute: int | None = None) -> bool:
        limit = per_minute or self.default_per_minute
        if limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            cutoff = now - 60.0
            while hits and hits[0] < cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def get_app_state(request: Request) -> AppState:
    return request.app.state.fea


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

    if not state.limiter.allow(f"token:{token_id}"):
        raise FEAError(
            429,
            "RATE_LIMITED",
            "Rate limit exceeded",
            headers={"Retry-After": "60"},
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
