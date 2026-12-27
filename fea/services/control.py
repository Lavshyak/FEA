from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

import yaml

from ..auth import AppState, FEAUserContext
from ..authz import validate_name
from ..claims import parse_claims
from ..crypto import (
    build_token,
    encrypt_json,
    encrypt_pat,
    generate_secret,
    hash_secret,
)
from ..db import iso, parse_iso, utcnow
from ..errors import (
    FEAError,
    conflict,
    invalid_request,
    not_found,
    permission_denied,
    unauthenticated,
)
from ..forgejo.client import PatValidationError, verify_pat
from ..forgejo.web import (
    CookieValidationError,
    parse_cookie_header,
    verify_cookie,
)
from ..jwt_auth import issue_access_token
from ..passwords import (
    generate_temporary_password,
    hash_password,
    validate_password_policy,
    verify_password,
)
from ..schemas import (
    FeaUserCreate,
    FeaUserUpdate,
    ForgejoCredentialsIn,
    ForgejoPatIn,
    LoginRequest,
    PasswordChangeRequest,
    TokenCreate,
    TokenReissue,
    TokenUpdate,
    TokenValidateRequest,
)


def _require_admin(ctx: FEAUserContext) -> None:
    if ctx.user["role"] != "admin":
        raise permission_denied("Admin role is required")


def _epoch_iso(epoch: int | None) -> str:
    if epoch is None:
        return ""
    return iso(datetime.fromtimestamp(int(epoch), tz=timezone.utc))


# ---- bootstrap & auth ---------------------------------------------------


def ensure_primary_admin(state: AppState) -> tuple[dict[str, Any] | None, str | None]:
    """Create the first admin once, only when there are no FEA users yet."""
    if state.db.count_fea_users() > 0:
        return None, None
    username = (state.settings.primary_admin_username or "admin").strip()
    try:
        username = validate_name(username, "primary admin username")
    except FEAError:
        username = "admin"
    password = generate_temporary_password()
    try:
        user = state.db.create_fea_user(
            username=username,
            password_hash=hash_password(password),
            role="admin",
            must_change_password=True,
        )
    except sqlite3.IntegrityError:
        return None, None
    print(
        "FEA primary admin created: "
        f"username={username} temporary_password={password} "
        "(shown once; password change is required at first login)",
        flush=True,
    )
    return user, password


def _fea_user_dto(state: AppState, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "status": user["status"],
        "must_change_password": bool(user["must_change_password"]),
        "created_at": user["created_at"],
        "updated_at": user["updated_at"],
        "last_login_at": user.get("last_login_at"),
        "token_count": state.db.count_tokens_for_owner(int(user["id"])),
    }


def _session_expiry(state: AppState) -> datetime:
    ttl = max(30, int(state.settings.session_ttl_seconds))
    return utcnow() + timedelta(seconds=ttl)


def _issue_session(
    state: AppState, user: dict[str, Any]
) -> tuple[str, int, str, str]:
    session_expires = _session_expiry(state)
    token, exp, jti, csrf = issue_access_token(
        state.settings, user, expires_at=session_expires
    )
    state.db.create_fea_session(
        jti,
        int(user["id"]),
        iso(session_expires),
    )
    return token, exp, jti, csrf


def login(state: AppState, payload: LoginRequest) -> dict[str, Any]:
    username = payload.username.strip()
    user = state.db.get_fea_user_by_username(username) if username else None
    if (
        user is None
        or user["status"] != "active"
        or not verify_password(user["password_hash"], payload.password)
    ):
        raise unauthenticated("Invalid username or password")
    now = iso(utcnow())
    state.db.update_fea_user(int(user["id"]), last_login_at=now)
    user = state.db.get_fea_user(int(user["id"])) or user
    token, exp, _jti, csrf = _issue_session(state, user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": _epoch_iso(exp),
        "csrf_token": csrf,
        "fea_user": _fea_user_dto(state, user),
    }


def session_info(state: AppState, ctx: FEAUserContext) -> dict[str, Any]:
    return {
        "fea_user": _fea_user_dto(state, ctx.user),
        "csrf_token": ctx.csrf_token or "",
        "expires_at": _epoch_iso(ctx.expires_at),
        "via": ctx.via,
    }


def refresh_session(state: AppState, ctx: FEAUserContext) -> dict[str, Any]:
    if ctx.via == "control_token" or not ctx.jti:
        raise permission_denied("Control token cannot be exchanged for a session")
    user = state.db.get_fea_user(int(ctx.user["id"]))
    if user is None or user["status"] != "active":
        raise unauthenticated("FEA user is not active")
    session_expires = _session_expiry(state)
    if not state.db.extend_fea_session(ctx.jti, iso(session_expires)):
        raise unauthenticated("FEA session has been revoked")
    token, exp, _jti, csrf = issue_access_token(
        state.settings, user, jti=ctx.jti, expires_at=session_expires
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": _epoch_iso(exp),
        "csrf_token": csrf,
        "fea_user": _fea_user_dto(state, user),
    }


def logout_session(state: AppState, ctx: FEAUserContext) -> dict[str, Any]:
    if ctx.jti:
        state.db.revoke_fea_session(ctx.jti)
    return {"ok": True}


def change_password(
    state: AppState, ctx: FEAUserContext, payload: PasswordChangeRequest
) -> dict[str, Any]:
    user = state.db.get_fea_user(int(ctx.user["id"]))
    if user is None:
        raise unauthenticated("FEA user is not active")
    if not verify_password(user["password_hash"], payload.current_password):
        raise invalid_request("Current password is incorrect")
    validate_password_policy(payload.new_password, what="new password")
    if payload.new_password == payload.current_password:
        raise invalid_request("New password must differ from the current password")
    new_hash = hash_password(payload.new_password)
    updated = state.db.update_fea_user(
        int(user["id"]),
        password_hash=new_hash,
        must_change_password=False,
    )
    return {"ok": True, "fea_user": _fea_user_dto(state, updated or user)}


# ---- FEA users ----------------------------------------------------------


def list_fea_users(state: AppState, ctx: FEAUserContext) -> dict[str, Any]:
    _require_admin(ctx)
    return {
        "items": [
            _fea_user_dto(state, user) for user in state.db.list_fea_users()
        ]
    }


def create_fea_user(
    state: AppState, ctx: FEAUserContext, payload: FeaUserCreate
) -> dict[str, Any]:
    _require_admin(ctx)
    username = payload.username.strip()
    if state.db.get_fea_user_by_username(username) is not None:
        raise conflict("FEA user with this username already exists")
    if payload.password is not None:
        validate_password_policy(payload.password, what="password")
        password = payload.password
    else:
        password = generate_temporary_password()
    try:
        user = state.db.create_fea_user(
            username=username,
            password_hash=hash_password(password),
            role=payload.role,
            must_change_password=True,
        )
    except sqlite3.IntegrityError as exc:
        raise conflict("FEA user with this username already exists") from exc
    return {**_fea_user_dto(state, user), "temporary_password": password}


def update_fea_user(
    state: AppState,
    ctx: FEAUserContext,
    user_id: int,
    payload: FeaUserUpdate,
) -> dict[str, Any]:
    _require_admin(ctx)
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise invalid_request("No fields to update")
    outcome, updated = state.db.update_fea_user_protecting_admins(
        user_id,
        role=fields.get("role"),
        status=fields.get("status"),
    )
    if outcome == "not_found":
        raise not_found("FEA user not found")
    if outcome == "conflict":
        raise conflict("At least one active admin is required")
    assert updated is not None
    return _fea_user_dto(state, updated)


def reset_fea_user_password(
    state: AppState, ctx: FEAUserContext, user_id: int
) -> dict[str, Any]:
    _require_admin(ctx)
    target = state.db.get_fea_user(user_id)
    if target is None:
        raise not_found("FEA user not found")
    password = generate_temporary_password()
    state.db.update_fea_user(
        user_id,
        password_hash=hash_password(password),
        must_change_password=True,
    )
    return {
        "fea_user_id": user_id,
        "temporary_password": password,
        "must_change_password": True,
    }


# ---- Forgejo users ------------------------------------------------------


def _forgejo_user_dto(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "base_url": row["base_url"],
        "username": row["username"],
        "status": row["status"],
        "expires_at": row.get("expires_at"),
        "has_pat": bool(row.get("pat_ciphertext")),
        "pat_checked_at": row.get("pat_checked_at"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _validated_pat(state: AppState, pat: str, expected_username: str) -> str:
    """Validate a PAT against Forgejo and return its encrypted form."""
    value = (pat or "").strip()
    if not value:
        raise invalid_request("PAT is required")
    try:
        login = verify_pat(
            state.settings.forgejo_base_url,
            value,
            timeout=state.settings.request_timeout,
            max_response_bytes=state.settings.max_response_bytes,
        )
    except PatValidationError as exc:
        raise invalid_request(f"PAT validation failed: {exc}") from exc
    if login.lower() != expected_username.lower():
        raise invalid_request("PAT belongs to a different Forgejo user")
    try:
        ciphertext = encrypt_pat(state.settings.cookie_key_bytes(), value)
    except Exception as exc:
        raise invalid_request("Failed to store PAT") from exc
    return ciphertext


def _validated_cookie(
    state: AppState, payload: ForgejoCredentialsIn
) -> tuple[str, dict[str, str]]:
    if state.settings.forgejo_mode == "api":
        raise invalid_request(
            "Cookie operations are disabled (forgejo_mode=api)"
        )
    try:
        cookies = parse_cookie_header(payload.cookie)
        login, updated = verify_cookie(
            state.settings.forgejo_base_url,
            cookies,
            timeout=state.settings.request_timeout,
            max_response_bytes=state.settings.max_response_bytes,
        )
    except CookieValidationError as exc:
        raise invalid_request(f"Cookie validation failed: {exc}") from exc
    return login, updated


def list_forgejo_users(
    state: AppState, ctx: FEAUserContext
) -> dict[str, Any]:
    return {
        "items": [
            _forgejo_user_dto(row) for row in state.db.list_forgejo_users()
        ]
    }


def get_forgejo_user(
    state: AppState, ctx: FEAUserContext, user_id: int
) -> dict[str, Any]:
    row = state.db.get_forgejo_user(user_id)
    if row is None:
        raise not_found("Forgejo user not found")
    return _forgejo_user_dto(row)


def add_forgejo_user(
    state: AppState, ctx: FEAUserContext, payload: ForgejoCredentialsIn
) -> dict[str, Any]:
    login, updated = _validated_cookie(state, payload)
    ciphertext = encrypt_json(state.settings.cookie_key_bytes(), updated)
    try:
        row = state.db.create_forgejo_user(
            base_url=state.settings.forgejo_base_url,
            username=login,
            session_ciphertext=ciphertext,
            status="active",
        )
    except sqlite3.Error as exc:
        raise invalid_request("Failed to store Forgejo user") from exc
    return _forgejo_user_dto(row)


def update_forgejo_user_cookie(
    state: AppState,
    ctx: FEAUserContext,
    user_id: int,
    payload: ForgejoCredentialsIn,
) -> dict[str, Any]:
    target = state.db.get_forgejo_user(user_id)
    if target is None:
        raise not_found("Forgejo user not found")
    login, updated = _validated_cookie(state, payload)
    ciphertext = encrypt_json(state.settings.cookie_key_bytes(), updated)
    state.db.update_forgejo_credentials(user_id, login, ciphertext)
    return _forgejo_user_dto(state.db.get_forgejo_user(user_id) or target)


def set_forgejo_user_pat(
    state: AppState,
    ctx: FEAUserContext,
    user_id: int,
    payload: ForgejoPatIn,
) -> dict[str, Any]:
    target = state.db.get_forgejo_user(user_id)
    if target is None:
        raise not_found("Forgejo user not found")
    ciphertext = _validated_pat(state, payload.pat, str(target["username"]))
    state.db.update_forgejo_pat(user_id, ciphertext, iso(utcnow()))
    return _forgejo_user_dto(state.db.get_forgejo_user(user_id) or target)


def clear_forgejo_user_pat(
    state: AppState, ctx: FEAUserContext, user_id: int
) -> dict[str, Any]:
    target = state.db.get_forgejo_user(user_id)
    if target is None:
        raise not_found("Forgejo user not found")
    state.db.clear_forgejo_pat(user_id)
    return _forgejo_user_dto(state.db.get_forgejo_user(user_id) or target)


def check_forgejo_user(
    state: AppState, ctx: FEAUserContext, user_id: int
) -> dict[str, Any]:
    if state.settings.forgejo_mode == "api":
        raise invalid_request(
            "Cookie operations are disabled (forgejo_mode=api)"
        )
    target = state.db.get_forgejo_user(user_id)
    if target is None:
        raise not_found("Forgejo user not found")
    state.web.check_session(user_id)
    return _forgejo_user_dto(state.db.get_forgejo_user(user_id) or target)


# ---- tokens -------------------------------------------------------------


def _token_dto(state: AppState, row: dict[str, Any]) -> dict[str, Any]:
    now = utcnow()
    try:
        claims = parse_claims(
            row["claims_yaml"],
            default_forgejo_version=state.settings.forgejo_version,
            require_future=False,
        )
        claims_dict = claims.canonical_dict()
        claims_yaml = claims.canonical_yaml()
    except FEAError:
        claims_dict = {}
        claims_yaml = row["claims_yaml"] or ""
    exp = parse_iso(row["expires_at"])
    remaining = max(0, int((exp - now).total_seconds())) if exp else 0
    if row.get("revoked_at"):
        status = "revoked"
    elif remaining <= 0:
        status = "expired"
    else:
        status = "active"
    owner_user = (
        state.db.get_fea_user(int(row["owner_user_id"]))
        if row.get("owner_user_id") is not None
        else None
    )
    forgejo_user = (
        state.db.get_forgejo_user(int(row["forgejo_user_id"]))
        if row.get("forgejo_user_id") is not None
        else None
    )
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "description": row.get("description") or "",
        "owner_user_id": row.get("owner_user_id"),
        "owner_username": owner_user["username"] if owner_user else None,
        "forgejo_user_id": row.get("forgejo_user_id"),
        "forgejo_username": forgejo_user["username"] if forgejo_user else None,
        "token_prefix": row.get("token_prefix") or "",
        "claims": claims_dict,
        "claims_yaml": claims_yaml,
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
        "revoked_at": row.get("revoked_at"),
        "last_used_at": row.get("last_used_at"),
        "status": status,
        "remaining_seconds": remaining,
    }


def _claims_text(claims_yaml: str | None, claims: dict[str, Any] | None) -> str:
    if claims_yaml is not None:
        return claims_yaml
    if claims is not None:
        try:
            return yaml.safe_dump(
                claims,
                sort_keys=False,
                allow_unicode=True,
                default_flow_style=False,
            )
        except yaml.YAMLError as exc:
            raise invalid_request("Claims cannot be serialized as YAML") from exc
    raise invalid_request("Claims are required")


def _visible_token(
    state: AppState, ctx: FEAUserContext, token_id: int
) -> dict[str, Any]:
    row = state.db.get_token(token_id)
    if row is None:
        raise not_found("Token not found")
    if ctx.user["role"] != "admin" and row.get("owner_user_id") != ctx.user["id"]:
        # Hide foreign tokens from non-admin users.
        raise not_found("Token not found")
    return row


def list_tokens(
    state: AppState,
    ctx: FEAUserContext,
    *,
    kind: str | None = None,
    forgejo_user_id: int | None = None,
) -> dict[str, Any]:
    if kind is not None and kind not in {"action", "control"}:
        raise invalid_request("kind must be action or control")
    owner_filter = (
        None if ctx.user["role"] == "admin" else int(ctx.user["id"])
    )
    rows = state.db.list_tokens(
        owner_user_id=owner_filter,
        kind=kind,
        forgejo_user_id=forgejo_user_id,
    )
    return {"items": [_token_dto(state, row) for row in rows]}


def get_token(
    state: AppState, ctx: FEAUserContext, token_id: int
) -> dict[str, Any]:
    return _token_dto(state, _visible_token(state, ctx, token_id))


def _require_active_forgejo_user(state: AppState, forgejo_user_id: int) -> None:
    row = state.db.get_forgejo_user(forgejo_user_id)
    if row is None:
        raise not_found("Forgejo user not found")
    if row["status"] != "active":
        raise invalid_request("Forgejo user session is not active")


def create_token(
    state: AppState, ctx: FEAUserContext, payload: TokenCreate
) -> dict[str, Any]:
    if payload.kind == "control" and ctx.user["role"] != "admin":
        raise permission_denied("Only admin can create control tokens")
    name = payload.name.strip()
    if not name:
        raise invalid_request("name is required")
    claims_text = _claims_text(payload.claims_yaml, payload.claims)
    claims = parse_claims(
        claims_text,
        default_forgejo_version=state.settings.forgejo_version,
        require_future=True,
    )
    if payload.kind == "action":
        if payload.forgejo_user_id is None:
            raise invalid_request("forgejo_user_id is required for action token")
        _require_active_forgejo_user(state, payload.forgejo_user_id)
        forgejo_user_id: int | None = payload.forgejo_user_id
    else:
        if payload.forgejo_user_id is not None:
            raise invalid_request("forgejo_user_id is not allowed for control token")
        forgejo_user_id = None
    pat_ciphertext: str | None = None
    if payload.forgejo_pat is not None:
        if payload.kind != "action" or forgejo_user_id is None:
            raise invalid_request("forgejo_pat is not allowed for control token")
        fj_row = state.db.get_forgejo_user(forgejo_user_id)
        if fj_row is None:
            raise not_found("Forgejo user not found")
        pat_ciphertext = _validated_pat(
            state, payload.forgejo_pat, str(fj_row["username"])
        )
    row = state.db.create_token(
        kind=payload.kind,
        name=name,
        description=payload.description,
        claims_yaml=claims.canonical_yaml(),
        owner=ctx.user["username"],
        forgejo_user_id=forgejo_user_id,
        owner_user_id=int(ctx.user["id"]),
        expires_at=iso(claims.expires_at),
    )
    token_id = int(row["id"])
    secret = generate_secret()
    prefix = f"fea_{'act' if payload.kind == 'action' else 'ctl'}_{token_id}_"
    state.db.set_token_secret(token_id, prefix, hash_secret(secret))
    if pat_ciphertext is not None and forgejo_user_id is not None:
        state.db.update_forgejo_pat(
            forgejo_user_id, pat_ciphertext, iso(utcnow())
        )
    token = build_token(payload.kind, token_id, secret)
    fresh = state.db.get_token(token_id) or row
    return {**_token_dto(state, fresh), "token": token}


def update_token(
    state: AppState,
    ctx: FEAUserContext,
    token_id: int,
    payload: TokenUpdate,
) -> dict[str, Any]:
    row = _visible_token(state, ctx, token_id)
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise invalid_request("No fields to update")
    claims_provided = "claims_yaml" in fields or "claims" in fields
    forgejo_provided = "forgejo_user_id" in fields
    if ctx.user["role"] != "admin" and (claims_provided or forgejo_provided):
        raise permission_denied(
            "Only admin can change token permissions or Forgejo user"
        )
    name = fields.get("name")
    if name is not None:
        name = str(name).strip()
        if not name:
            raise invalid_request("name cannot be empty")
    description = fields.get("description")
    update_forgejo_user = False
    forgejo_user_id: int | None = None
    if forgejo_provided:
        forgejo_user_id = fields.get("forgejo_user_id")
        if row["kind"] == "action":
            if forgejo_user_id is None:
                raise invalid_request("forgejo_user_id is required for action token")
            _require_active_forgejo_user(state, forgejo_user_id)
            update_forgejo_user = True
        elif forgejo_user_id is not None:
            raise invalid_request("forgejo_user_id is not allowed for control token")
    pat_ciphertext: str | None = None
    pat_target_id = (
        forgejo_user_id if update_forgejo_user else row.get("forgejo_user_id")
    )
    if "forgejo_pat" in fields and fields.get("forgejo_pat") is not None:
        if row["kind"] != "action" or pat_target_id is None:
            raise invalid_request("forgejo_pat is not allowed for control token")
        pat_target = state.db.get_forgejo_user(int(pat_target_id))
        if pat_target is None:
            raise not_found("Forgejo user not found")
        pat_ciphertext = _validated_pat(
            state, str(fields["forgejo_pat"]), str(pat_target["username"])
        )
    if claims_provided:
        claims_text = _claims_text(
            fields.get("claims_yaml"), fields.get("claims")
        )
        claims = parse_claims(
            claims_text,
            default_forgejo_version=state.settings.forgejo_version,
            require_future=True,
        )
        state.db.update_token_claims(
            token_id,
            claims_yaml=claims.canonical_yaml(),
            expires_at=iso(claims.expires_at),
        )
    state.db.update_token_meta(
        token_id,
        name=name,
        description=description,
        forgejo_user_id=forgejo_user_id,
        update_forgejo_user=update_forgejo_user,
    )
    if pat_ciphertext is not None and pat_target_id is not None:
        state.db.update_forgejo_pat(
            int(pat_target_id), pat_ciphertext, iso(utcnow())
        )
    return _token_dto(state, state.db.get_token(token_id) or row)


def validate_token_claims(
    state: AppState, ctx: FEAUserContext, payload: TokenValidateRequest
) -> dict[str, Any]:
    claims = parse_claims(
        payload.claims_yaml,
        default_forgejo_version=state.settings.forgejo_version,
        require_future=True,
    )
    return {
        "claims": claims.canonical_dict(),
        "claims_yaml": claims.canonical_yaml(),
    }


def reissue_token(
    state: AppState,
    ctx: FEAUserContext,
    token_id: int,
    payload: TokenReissue | None = None,
) -> dict[str, Any]:
    row = _visible_token(state, ctx, token_id)
    ttl_minutes = payload.ttl_minutes if payload is not None else None
    secret = generate_secret()
    prefix = f"fea_{'act' if row['kind'] == 'action' else 'ctl'}_{token_id}_"
    if ttl_minutes is not None:
        now = utcnow()
        expires_at = now + timedelta(minutes=ttl_minutes)
        claims = parse_claims(
            row["claims_yaml"],
            default_forgejo_version=state.settings.forgejo_version,
            now=now,
            require_future=False,
        )
        claims.expires_at = expires_at
        state.db.update_token_secret_and_claims(
            token_id,
            claims_yaml=claims.canonical_yaml(),
            expires_at=iso(expires_at),
            token_prefix=prefix,
            token_hash=hash_secret(secret),
        )
        expires_iso = iso(expires_at)
    else:
        exp = parse_iso(row["expires_at"])
        if exp is None or exp <= utcnow():
            raise conflict(
                "Expired token cannot be reissued without a new TTL"
            )
        # Revoked tokens may be reissued; this rotates the secret and clears
        # revoked_at atomically in the database.
        state.db.reissue_token_secret(token_id, prefix, hash_secret(secret))
        expires_iso = row["expires_at"]
    token = build_token(row["kind"], token_id, secret)
    return {
        "token_id": token_id,
        "token": token,
        "token_prefix": prefix,
        "expires_at": expires_iso,
    }


def revoke_token(
    state: AppState, ctx: FEAUserContext, token_id: int
) -> dict[str, Any]:
    _visible_token(state, ctx, token_id)
    revoked = state.db.revoke_token(token_id)
    return {"id": token_id, "revoked": revoked}


def delete_token(
    state: AppState, ctx: FEAUserContext, token_id: int
) -> dict[str, Any]:
    _visible_token(state, ctx, token_id)
    deleted = state.db.delete_token(token_id)
    return {"id": token_id, "deleted": deleted}


def list_audit(
    state: AppState, ctx: FEAUserContext, *, limit: int = 100
) -> dict[str, Any]:
    _require_admin(ctx)
    if limit < 1 or limit > 500:
        raise invalid_request("limit must be between 1 and 500")
    return {"items": state.db.list_audit(limit=limit)}
