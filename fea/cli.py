from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import stat
import sys
from datetime import timedelta
from pathlib import Path

from .auth import RateLimiter
from .claims import ClaimsValidationError, parse_claims
from .config import Settings, load_settings
from .crypto import build_token, encrypt_json, generate_secret, hash_secret
from .db import Database, iso, parse_iso, utcnow
from .errors import FEAError
from .passwords import (
    generate_temporary_password,
    hash_password,
    validate_password_policy,
)
from .forgejo.web import (
    CookieValidationError,
    WebSessionManager,
    parse_cookie_header,
    verify_cookie,
)


def _read_cookie(args: argparse.Namespace) -> str:
    if args.cookie_file:
        return Path(args.cookie_file).read_text(encoding="utf-8").strip()
    if args.cookie:
        return args.cookie
    data = sys.stdin.read().strip()
    if not data:
        raise SystemExit("Cookie header is required (--cookie, --cookie-file or stdin)")
    return data


def _cmd_keygen(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if path.exists() and not args.force:
        print(f"Key file already exists: {path}", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)  # 64 hex chars = 32 bytes
    path.write_text(key + "\n", encoding="utf-8")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    print(f"Generated encryption key: {path}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .app import create_app

    level_name = str(args.log_level or "info").upper()
    level = getattr(logging, level_name, logging.INFO)
    fea_logger = logging.getLogger("fea")
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(levelname)s:     %(name)s - %(message)s")
    )
    previous_handlers = list(fea_logger.handlers)
    previous_level = fea_logger.level
    previous_propagate = fea_logger.propagate
    fea_logger.handlers = [handler]
    fea_logger.setLevel(level)
    fea_logger.propagate = False
    try:
        settings = load_settings(args.config)
        app = create_app(settings)
        host = args.host or settings.listen_host
        port = args.port or settings.listen_port
        # Never trust client-supplied X-Forwarded-For: there is no trusted-proxy
        # configuration, so uvicorn must keep request.client.host from the socket.
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level=args.log_level,
            proxy_headers=False,
            forwarded_allow_ips=None,
        )
    finally:
        fea_logger.handlers = previous_handlers
        fea_logger.setLevel(previous_level)
        fea_logger.propagate = previous_propagate
    return 0


def _cmd_fj_user_add(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    if settings.forgejo_mode == "api":
        print(
            "Cookie operations are disabled (forgejo_mode=api)",
            file=sys.stderr,
        )
        return 1
    raw_cookie = _read_cookie(args)
    try:
        cookies = parse_cookie_header(raw_cookie)
        login, updated = verify_cookie(
            settings.forgejo_base_url,
            cookies,
            timeout=settings.request_timeout,
            max_response_bytes=settings.max_response_bytes,
        )
    except CookieValidationError as exc:
        print(f"Cookie validation failed: {exc}", file=sys.stderr)
        return 1
    ciphertext = encrypt_json(settings.cookie_key_bytes(), updated)
    user = db.create_forgejo_user(
        base_url=settings.forgejo_base_url,
        username=login,
        session_ciphertext=ciphertext,
    )
    print(
        json.dumps(
            {
                "id": user["id"],
                "username": user["username"],
                "status": user["status"],
                "base_url": user["base_url"],
            },
            ensure_ascii=False,
        )
    )
    return 0


def _cmd_fj_user_list(settings: Settings, db: Database) -> int:
    for user in db.list_forgejo_users():
        print(
            f"{user['id']}\t{user['username']}\t{user['status']}\t{user['base_url']}\t{user['updated_at']}"
        )
    return 0


def _cmd_fj_user_check(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    if settings.forgejo_mode == "api":
        print(
            "Cookie operations are disabled (forgejo_mode=api)",
            file=sys.stderr,
        )
        return 1
    manager = WebSessionManager(settings, db)
    try:
        login = manager.check_session(args.id)
    except FEAError as exc:
        print(f"Session check failed: {exc.code}: {exc.message}", file=sys.stderr)
        return 1
    print(f"Session is active: {login}")
    return 0


def _cmd_fea_user_list(settings: Settings, db: Database) -> int:
    for user in db.list_fea_users():
        print(
            f"{user['id']}\t{user['username']}\t{user['role']}\t"
            f"{user['status']}\tmust_change_password={bool(user['must_change_password'])}\t"
            f"created_at={user['created_at']}"
        )
    return 0


def _cmd_fea_user_create(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    username = args.username.strip()
    if db.get_fea_user_by_username(username) is not None:
        print(f"FEA user '{username}' already exists", file=sys.stderr)
        return 1
    password = args.password or generate_temporary_password()
    if args.password:
        try:
            validate_password_policy(password, what="password")
        except FEAError as exc:
            print(f"Invalid password: {exc.message}", file=sys.stderr)
            return 1
    user = db.create_fea_user(
        username=username,
        password_hash=hash_password(password),
        role=args.role,
        must_change_password=True,
    )
    print(
        json.dumps(
            {
                "id": user["id"],
                "username": user["username"],
                "role": user["role"],
                "status": user["status"],
                "must_change_password": True,
                "temporary_password": password,
                "temporary_password_shown_once": True,
            },
            ensure_ascii=False,
        )
    )
    return 0


def _cmd_fea_user_reset_password(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    target = db.get_fea_user(args.id)
    if target is None:
        print(f"FEA user {args.id} not found", file=sys.stderr)
        return 1
    password = generate_temporary_password()
    db.update_fea_user(
        args.id,
        password_hash=hash_password(password),
        must_change_password=True,
    )
    print(
        json.dumps(
            {
                "fea_user_id": args.id,
                "username": target["username"],
                "temporary_password": password,
                "must_change_password": True,
                "temporary_password_shown_once": True,
            },
            ensure_ascii=False,
        )
    )
    return 0


def _cmd_token_create(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    if args.claims_file:
        claims_text = Path(args.claims_file).read_text(encoding="utf-8")
    elif args.claims_stdin:
        claims_text = sys.stdin.read()
    else:
        print("Specify --claims-file <path> or --claims-stdin", file=sys.stderr)
        return 1
    try:
        claims = parse_claims(
            claims_text,
            default_forgejo_version=settings.forgejo_version,
            require_future=True,
        )
    except ClaimsValidationError as exc:
        print(f"Invalid claims: {exc.message}", file=sys.stderr)
        return 1

    if args.kind == "action":
        if args.fea_user is not None:
            print("--fea-user is only allowed for control tokens", file=sys.stderr)
            return 1
        if args.forgejo_user is None:
            print("Action token requires --forgejo-user <id>", file=sys.stderr)
            return 1
        fj_user = db.get_forgejo_user(args.forgejo_user)
        if fj_user is None:
            print(f"Forgejo user {args.forgejo_user} not found", file=sys.stderr)
            return 1
        forgejo_user_id = args.forgejo_user
        owner = args.owner
        owner_user_id = None
    else:
        if args.fea_user is None:
            print("Control token requires --fea-user <id>", file=sys.stderr)
            return 1
        fea_user = db.get_fea_user(args.fea_user)
        if fea_user is None:
            print(f"FEA user {args.fea_user} not found", file=sys.stderr)
            return 1
        if fea_user["status"] != "active":
            print(f"FEA user {args.fea_user} is not active", file=sys.stderr)
            return 1
        forgejo_user_id = None
        owner = fea_user["username"]
        owner_user_id = int(fea_user["id"])

    row = db.create_token(
        kind=args.kind,
        name=args.name,
        description=args.description or "",
        claims_yaml=claims.canonical_yaml(),
        owner=owner,
        forgejo_user_id=forgejo_user_id,
        owner_user_id=owner_user_id,
        expires_at=iso(claims.expires_at),
    )
    token_id = int(row["id"])
    secret = generate_secret()
    prefix = f"fea_{'act' if args.kind == 'action' else 'ctl'}_{token_id}_"
    token = build_token(args.kind, token_id, secret)
    db.set_token_secret(token_id, prefix, hash_secret(secret))
    print(f"token_id: {token_id}")
    print(f"name: {args.name}")
    print(f"kind: {args.kind}")
    print(f"expiresAt: {claims.canonical_dict()['expiresAt']}")
    print("token (shown once, store it securely):")
    print(token)
    return 0


def _cmd_token_list(db: Database) -> int:
    for row in db.list_tokens():
        status = "revoked" if row["revoked_at"] else "active"
        print(
            f"{row['id']}\t{row['kind']}\t{row['name']}\t{row['owner']}\t"
            f"{row['token_prefix']}\t{row['expires_at']}\t{status}\t"
            f"fj_user={row['forgejo_user_id']}\towner_user_id={row.get('owner_user_id')}"
        )
    return 0


def _cmd_token_revoke(args: argparse.Namespace, db: Database) -> int:
    if not db.revoke_token(args.id):
        print(f"Token {args.id} not found or already revoked", file=sys.stderr)
        return 1
    print(f"Token {args.id} revoked")
    return 0


def _cmd_token_reissue(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    row = db.get_token(args.id)
    if row is None:
        print(f"Token {args.id} not found", file=sys.stderr)
        return 1
    minutes = getattr(args, "minutes", None)
    secret = generate_secret()
    prefix = f"fea_{'act' if row['kind'] == 'action' else 'ctl'}_{args.id}_"
    if minutes is not None:
        if minutes < 1 or minutes > 5256000:
            print("--minutes must be between 1 and 5256000", file=sys.stderr)
            return 1
        now = utcnow()
        claims = parse_claims(
            row["claims_yaml"],
            default_forgejo_version=settings.forgejo_version,
            now=now,
            require_future=False,
        )
        claims.expires_at = now + timedelta(minutes=minutes)
        db.update_token_secret_and_claims(
            args.id,
            claims_yaml=claims.canonical_yaml(),
            expires_at=iso(claims.expires_at),
            token_prefix=prefix,
            token_hash=hash_secret(secret),
        )
        print(f"New expiresAt: {iso(claims.expires_at)}")
    else:
        claims = parse_claims(
            row["claims_yaml"],
            default_forgejo_version=settings.forgejo_version,
            require_future=True,
        )
        if claims.expires_at <= utcnow():
            print(
                "Token is expired; use --minutes <N> or create a new token",
                file=sys.stderr,
            )
            return 1
        db.reissue_token_secret(args.id, prefix, hash_secret(secret))
    token = build_token(row["kind"], args.id, secret)
    print("Old secret is invalidated immediately.")
    print("token (shown once, store it securely):")
    print(token)
    return 0


def _cmd_token_delete(args: argparse.Namespace, db: Database) -> int:
    if db.get_token(args.id) is None:
        print(f"Token {args.id} not found", file=sys.stderr)
        return 1
    db.delete_token(args.id)
    print(f"Token {args.id} deleted permanently")
    return 0


def _cmd_openapi(args: argparse.Namespace, settings: Settings) -> int:
    from .openapi import write_openapi

    output = write_openapi(args.output, settings)
    print(f"OpenAPI written: {output}")
    return 0


def _cmd_audit_list(args: argparse.Namespace, db: Database) -> int:
    for row in db.list_audit(limit=args.limit):
        print(
            f"{row['ts']}\ttoken={row['token_id']}\t{row['outcome']}\t"
            f"{row['status']}\t{row['method']} {row['path']}\t"
            f"{row['error_code'] or '-'}\t{row['latency_ms']}ms\t{row['ip'] or '-'}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fea", description="Forgejo Extended API CLI")
    parser.add_argument("--config", help="Path to YAML config (or FEA_CONFIG)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_keygen = sub.add_parser("keygen", help="Generate a 32-byte cookie encryption key")
    p_keygen.add_argument("--path", required=True)
    p_keygen.add_argument("--force", action="store_true")
    p_keygen.set_defaults(func=lambda a, s, d: _cmd_keygen(a))

    p_serve = sub.add_parser("serve", help="Run the FEA HTTP service")
    p_serve.add_argument("--host")
    p_serve.add_argument("--port", type=int)
    p_serve.add_argument("--log-level", default="info")
    p_serve.set_defaults(func=lambda a, s, d: _cmd_serve(a))

    p_openapi = sub.add_parser(
        "openapi", help="Generate the OpenAPI schema and store it in the repository"
    )
    p_openapi.add_argument(
        "--output",
        default="docs/openapi.json",
        help="Output file path (default: docs/openapi.json)",
    )
    p_openapi.set_defaults(func=lambda a, s, d: _cmd_openapi(a, s))

    p_fj = sub.add_parser("fj-user", help="Manage Forgejo users (sessions)")
    fj_sub = p_fj.add_subparsers(dest="fj_command", required=True)

    p_fj_add = fj_sub.add_parser("add", help="Add a Forgejo user by session cookie")
    p_fj_add.add_argument("--cookie", help="Raw Cookie header value")
    p_fj_add.add_argument("--cookie-file", help="File containing Cookie header value")
    p_fj_add.set_defaults(func=lambda a, s, d: _cmd_fj_user_add(a, s, d))

    p_fj_list = fj_sub.add_parser("list", help="List Forgejo users")
    p_fj_list.set_defaults(func=lambda a, s, d: _cmd_fj_user_list(s, d))

    p_fj_check = fj_sub.add_parser("check", help="Check/refresh a Forgejo session")
    p_fj_check.add_argument("id", type=int)
    p_fj_check.set_defaults(func=lambda a, s, d: _cmd_fj_user_check(a, s, d))

    p_fea = sub.add_parser("fea-user", help="Manage FEA users (web-UI accounts)")
    fea_sub = p_fea.add_subparsers(dest="fea_command", required=True)

    p_fea_list = fea_sub.add_parser("list", help="List FEA users")
    p_fea_list.set_defaults(func=lambda a, s, d: _cmd_fea_user_list(s, d))

    p_fea_create = fea_sub.add_parser("create", help="Create a FEA user")
    p_fea_create.add_argument("--username", required=True)
    p_fea_create.add_argument("--role", choices=["admin", "user"], default="user")
    p_fea_create.add_argument("--password")
    p_fea_create.set_defaults(func=lambda a, s, d: _cmd_fea_user_create(a, s, d))

    p_fea_reset = fea_sub.add_parser("reset-password", help="Reset a FEA user password")
    p_fea_reset.add_argument("id", type=int)
    p_fea_reset.set_defaults(func=lambda a, s, d: _cmd_fea_user_reset_password(a, s, d))

    p_tok = sub.add_parser("token", help="Manage FEA tokens")
    tok_sub = p_tok.add_subparsers(dest="token_command", required=True)

    p_tok_create = tok_sub.add_parser("create", help="Create a token")
    p_tok_create.add_argument("--kind", choices=["action", "control"], default="action")
    p_tok_create.add_argument("--name", required=True)
    p_tok_create.add_argument("--description", default="")
    p_tok_create.add_argument("--owner", default="cli")
    p_tok_create.add_argument("--forgejo-user", type=int)
    p_tok_create.add_argument("--fea-user", type=int, help="FEA user id (required for control tokens)")
    p_tok_create.add_argument("--claims-file")
    p_tok_create.add_argument("--claims-stdin", action="store_true")
    p_tok_create.set_defaults(func=lambda a, s, d: _cmd_token_create(a, s, d))

    p_tok_list = tok_sub.add_parser("list", help="List tokens")
    p_tok_list.set_defaults(func=lambda a, s, d: _cmd_token_list(d))

    p_tok_revoke = tok_sub.add_parser("revoke", help="Revoke a token")
    p_tok_revoke.add_argument("id", type=int)
    p_tok_revoke.set_defaults(func=lambda a, s, d: _cmd_token_revoke(a, d))

    p_tok_reissue = tok_sub.add_parser("reissue", help="Reissue a token secret")
    p_tok_reissue.add_argument("id", type=int)
    p_tok_reissue.add_argument(
        "--minutes",
        type=int,
        help="Set expiresAt = now + N minutes (also revives revoked/expired tokens)",
    )
    p_tok_reissue.set_defaults(func=lambda a, s, d: _cmd_token_reissue(a, s, d))

    p_tok_delete = tok_sub.add_parser("delete", help="Delete a token permanently")
    p_tok_delete.add_argument("id", type=int)
    p_tok_delete.set_defaults(func=lambda a, s, d: _cmd_token_delete(a, d))

    p_audit = sub.add_parser("audit", help="Inspect audit log")
    audit_sub = p_audit.add_subparsers(dest="audit_command", required=True)
    p_audit_list = audit_sub.add_parser("list", help="List recent audit entries")
    p_audit_list.add_argument("--limit", type=int, default=100)
    p_audit_list.set_defaults(func=lambda a, s, d: _cmd_audit_list(a, d))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = load_settings(args.config)
    try:
        if args.command == "openapi":
            return int(args.func(args, settings, None) or 0)
        db = Database(settings.db_path)
        return int(args.func(args, settings, db) or 0)
    except FEAError as exc:
        print(f"Error: {exc.code}: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
