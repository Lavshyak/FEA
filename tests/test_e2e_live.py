"""E2E-тесты против живого стенда FEA + Forgejo 17.0.4.

Запускаются только при наличии FEA_BASE_URL (или FEA_E2E_ENV_FILE). Без env
весь модуль пропускается (skip), поэтому обычный `unittest discover` остаётся
юнит/mock-прогоном. Секреты берутся из env/файлов стенда и не печатаются.

См. README.md (раздел «Статус», подраздел «Live E2E-тесты»).
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_env_file() -> None:
    path = os.environ.get("FEA_E2E_ENV_FILE")
    if not path:
        return
    env_path = Path(path)
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


_load_env_file()

LIVE = bool(os.environ.get("FEA_BASE_URL"))
ISOLATED_ENABLED = (
    LIVE
    and os.environ.get("FEA_E2E_ISOLATED", "1") != "0"
    and bool(os.environ.get("FEA_CONFIG"))
    and Path(os.environ.get("FEA_CONFIG", "")).exists()
    and bool(os.environ.get("FEA_TOKENS_FILE"))
    and Path(os.environ.get("FEA_TOKENS_FILE", "")).exists()
)

SKIP_LIVE_REASON = (
    "live E2E requires FEA_BASE_URL or FEA_E2E_ENV_FILE "
    "(see README.md, section 'Live E2E-тесты')"
)
SKIP_ISOLATED_REASON = (
    "isolated E2E requires live env with FEA_CONFIG/FEA_TOKENS_FILE "
    "and FEA_E2E_ISOLATED!=0"
)


def _future_iso(seconds: int = 86400 * 365) -> str:
    dt = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_claims(
    *,
    repos: list[str] | None = None,
    projects: list[str] | None = None,
    actions: dict[str, str] | None = None,
    expires_at: str | None = None,
) -> str:
    lines = [
        f"expiresAt: {expires_at or _future_iso()}",
        'forgejoAPIVersion: "17.0.4"',
    ]
    if repos is not None:
        lines.append(f"repos: {json.dumps(repos)}")
    if projects is not None:
        lines.append(f"projects: {json.dumps(projects)}")
    for key, value in (actions or {}).items():
        lines.append(f"{key}: {value}")
    return "\n".join(lines) + "\n"


def _session_cookie_from_jar(path: Path) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        cleaned = line[10:] if line.startswith("#HttpOnly_") else line
        if cleaned.startswith("#"):
            continue
        parts = cleaned.split("\t")
        if len(parts) >= 7 and parts[-2] == "session" and parts[-1].strip():
            return parts[-1].strip()
    return None


def _live_max_body_bytes() -> int:
    config_path = os.environ.get("FEA_CONFIG")
    if config_path and Path(config_path).exists():
        try:
            loaded = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
            value = loaded.get("max_body_bytes")
            if value is not None:
                return int(value)
        except Exception:
            pass
    return 1048576


class _RawResponse:
    def __init__(self, status: int, headers: dict[str, str], body: bytes):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


def raw_http(
    base_url: str,
    method: str,
    raw_path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    timeout: float = 8.0,
) -> _RawResponse:
    """Send a raw HTTP/1.1 request without client-side path normalization."""
    parsed = urlsplit(base_url)
    if parsed.scheme != "http":
        raise unittest.SkipTest("raw_http helper supports only http:// stand")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    lines = [
        f"{method} {raw_path} HTTP/1.1",
        f"Host: {host}:{port}",
        "Connection: close",
    ]
    for key, value in (headers or {}).items():
        lines.append(f"{key}: {value}")
    payload = ("\r\n".join(lines) + "\r\n\r\n").encode("latin1") + body
    chunks: list[bytes] = []
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            chunks.append(chunk)
    data = b"".join(chunks)
    head, _, resp_body = data.partition(b"\r\n\r\n")
    head_lines = head.decode("latin1", errors="replace").split("\r\n")
    status = int(head_lines[0].split(" ", 2)[1]) if head_lines and " " in head_lines[0] else 0
    parsed_headers: dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            parsed_headers[key.strip().lower()] = value.strip()
    if parsed_headers.get("transfer-encoding", "").lower() == "chunked":
        resp_body = _decode_chunked(resp_body)
    return _RawResponse(status, parsed_headers, resp_body)


def _decode_chunked(data: bytes) -> bytes:
    out = bytearray()
    rest = data
    while rest:
        line, sep, rest = rest.partition(b"\r\n")
        if not sep:
            break
        size_text = line.split(b";", 1)[0].strip()
        try:
            size = int(size_text, 16)
        except ValueError:
            break
        if size == 0:
            break
        out.extend(rest[:size])
        rest = rest[size + 2 :]
    return bytes(out)


class _LiveContext:
    def __init__(self) -> None:
        self.fea_url = os.environ["FEA_BASE_URL"].rstrip("/")
        self.fj_url = os.environ["FORGEJO_BASE_URL"].rstrip("/")
        self.run_id = time.strftime("%H%M%S") + "-" + secrets.token_hex(3)
        self.fea = httpx.Client(base_url=self.fea_url, timeout=30.0)
        self.fj = httpx.Client(
            base_url=self.fj_url,
            auth=(
                os.environ["FORGEJO_ADMIN_USERNAME"],
                os.environ["FORGEJO_ADMIN_PASSWORD"],
            ),
            timeout=30.0,
        )
        self.tokens = json.loads(
            Path(os.environ["FEA_TOKENS_FILE"]).read_text(encoding="utf-8")
        )
        self.admin_username = os.environ.get("FEA_ADMIN_USERNAME", "admin")
        self.admin_password = os.environ["FEA_ADMIN_PASSWORD"]
        self.admin_cookie = httpx.Client(base_url=self.fea_url, timeout=30.0)
        response = self.admin_cookie.post(
            "/api/v1/auth/login",
            json={"username": self.admin_username, "password": self.admin_password},
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"admin login failed: HTTP {response.status_code}"
            )
        login_data = response.json()
        self.admin_jwt = login_data["access_token"]
        self.admin_csrf = login_data["csrf_token"]
        self.admin_user = login_data["fea_user"]
        self.admin_headers = {"Authorization": f"Bearer {self.admin_jwt}"}
        self.bot_cookie_file = Path(
            os.environ.get("FORGEJO_BOT_COOKIE_FILE", "")
        )
        self.bot_session = _session_cookie_from_jar(self.bot_cookie_file)

    def header(self, token_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[token_key]['token']}"}

    def bearer(self, secret: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {secret}"}

    def unique(self, label: str) -> str:
        return f"e2e-{self.run_id}-{label}"

    def create_token(
        self,
        test: unittest.TestCase,
        *,
        name: str,
        claims_yaml: str,
        kind: str = "action",
        forgejo_user_id: int | None = 1,
        extra_cleanup: bool = True,
    ) -> dict:
        payload: dict = {
            "kind": kind,
            "name": name,
            "claims_yaml": claims_yaml,
        }
        if kind == "action":
            payload["forgejo_user_id"] = forgejo_user_id
        response = self.fea.post(
            "/api/v1/tokens", headers=self.admin_headers, json=payload
        )
        test.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        if extra_cleanup:
            test.addCleanup(self.revoke_token, int(data["id"]))
        return data

    def revoke_token(self, token_id: int) -> None:
        with contextlib.suppress(Exception):
            self.fea.delete(
                f"/api/v1/tokens/{token_id}", headers=self.admin_headers
            )

    def fj_delete_issue(self, owner: str, repo: str, index: int) -> None:
        with contextlib.suppress(Exception):
            self.fj.delete(f"/api/v1/repos/{owner}/{repo}/issues/{index}")

    def close(self) -> None:
        for client in (self.admin_cookie, self.fj, self.fea):
            with contextlib.suppress(Exception):
                client.close()


_CTX: _LiveContext | None = None


def setUpModule() -> None:
    global _CTX
    if LIVE:
        _CTX = _LiveContext()


def tearDownModule() -> None:
    global _CTX
    if _CTX is not None:
        _CTX.close()
        _CTX = None


@unittest.skipUnless(LIVE, SKIP_LIVE_REASON)
class LiveE2EBase(unittest.TestCase):
    def setUp(self) -> None:
        self.assertIsNotNone(_CTX, "live context was not initialized")
        self.ctx: _LiveContext = _CTX  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Auth / sessions / FEA users
# ---------------------------------------------------------------------------


@unittest.skipUnless(LIVE, SKIP_LIVE_REASON)
class TestLiveAuthAndSessions(LiveE2EBase):
    def test_public_endpoints_and_error_envelopes(self) -> None:
        ctx = self.ctx
        r = ctx.fea.get("/api/v1/healthz")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("status"), "ok")
        self.assertIn("version", r.json())

        r = ctx.fea.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers.get("content-type", ""))
        self.assertIn("claim-kinds", r.text)
        r = ctx.fea.get("/static/app.js")
        self.assertEqual(r.status_code, 200)

        r = ctx.fea.get("/api/v1/openapi.json")
        self.assertEqual(r.status_code, 200)
        spec = r.json()
        self.assertIn("/api/v1/auth/login", spec["paths"])
        self.assertIn("/api/v1/orgs/{org}/projects/{project_id}", spec["paths"])
        self.assertIn("ActionToken", spec["components"]["securitySchemes"])

        r = ctx.fea.get("/api/v1/me")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error"]["code"], "UNAUTHENTICATED")

        r = ctx.fea.get(
            "/api/v1/me", headers={"Authorization": "Bearer not-a-token"}
        )
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error"]["code"], "UNAUTHENTICATED")

        r = ctx.fea.get(
            "/api/v1/me",
            headers={"Authorization": "Basic YWRtaW46cGFzc3dvcmQ="},
        )
        self.assertEqual(r.status_code, 401)

        r = ctx.fea.get("/api/v1/definitely-missing-route")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"]["code"], "NOT_FOUND")

        # Wrong credentials do not leak the password and use the standard envelope.
        wrong_password = "Wrong-Password-123!"
        r = ctx.fea.post(
            "/api/v1/auth/login",
            json={"username": ctx.unique("missing-user"), "password": wrong_password},
        )
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error"]["code"], "UNAUTHENTICATED")
        self.assertNotIn(wrong_password, r.text)

    def test_cookie_jwt_csrf_refresh_and_logout(self) -> None:
        ctx = self.ctx
        client = httpx.Client(base_url=ctx.fea_url, timeout=30.0)
        try:
            r = client.post(
                "/api/v1/auth/login",
                json={
                    "username": ctx.admin_username,
                    "password": ctx.admin_password,
                },
            )
            self.assertEqual(r.status_code, 200, r.text)
            login = r.json()
            jwt = login["access_token"]
            csrf = login["csrf_token"]
            self.assertEqual(login["fea_user"]["username"], ctx.admin_username)
            self.assertEqual(login["fea_user"]["role"], "admin")
            set_cookie = r.headers.get("set-cookie", "")
            self.assertIn("fea_session=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=lax", set_cookie)
            self.assertNotIn(ctx.admin_password, r.text)

            r = client.get("/api/v1/auth/session")
            self.assertEqual(r.status_code, 200, r.text)
            session = r.json()
            self.assertEqual(session["via"], "cookie")
            self.assertEqual(session["csrf_token"], csrf)
            self.assertEqual(session["fea_user"]["username"], ctx.admin_username)
            self.assertNotIn("password_hash", r.text)

            r = ctx.fea.get(
                "/api/v1/auth/session",
                headers={"Authorization": f"Bearer {jwt}"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["via"], "jwt")

            validate_payload = {"claims_yaml": make_claims(actions={"issue.read": "r"})}
            r = client.post("/api/v1/tokens/validate", json=validate_payload)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
            r = client.post(
                "/api/v1/tokens/validate",
                headers={"X-FEA-CSRF": "wrong"},
                json=validate_payload,
            )
            self.assertEqual(r.status_code, 403)
            r = client.post(
                "/api/v1/tokens/validate",
                headers={"X-FEA-CSRF": csrf},
                json=validate_payload,
            )
            self.assertEqual(r.status_code, 200, r.text)

            # Refresh rotates the session and revokes the old JWT/cookie.
            r = client.post(
                "/api/v1/auth/refresh", headers={"X-FEA-CSRF": csrf}
            )
            self.assertEqual(r.status_code, 200, r.text)
            refreshed = r.json()
            new_jwt = refreshed["access_token"]
            new_csrf = refreshed["csrf_token"]
            self.assertNotEqual(new_jwt, jwt)
            self.assertNotEqual(new_csrf, csrf)

            stale_bearer = ctx.fea.get(
                "/api/v1/auth/session",
                headers={"Authorization": f"Bearer {jwt}"},
            )
            self.assertEqual(stale_bearer.status_code, 401)
            stale_cookie = ctx.fea.get(
                "/api/v1/auth/session",
                headers={"Cookie": f"fea_session={jwt}"},
            )
            self.assertEqual(stale_cookie.status_code, 401)
            self.assertEqual(
                ctx.fea.get(
                    "/api/v1/auth/session",
                    headers={"Authorization": f"Bearer {new_jwt}"},
                ).status_code,
                200,
            )

            r = client.post(
                "/api/v1/auth/logout", headers={"X-FEA-CSRF": new_csrf}
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json(), {"ok": True})
            self.assertEqual(client.get("/api/v1/auth/session").status_code, 401)
            self.assertEqual(
                ctx.fea.get(
                    "/api/v1/auth/session",
                    headers={"Authorization": f"Bearer {new_jwt}"},
                ).status_code,
                401,
            )
        finally:
            client.close()

    def test_temp_user_password_reset_disable_and_last_admin_guard(self) -> None:
        ctx = self.ctx
        username = ctx.unique("user")
        temporary_password = "TemporaryPass123!"
        new_password = "E2e-New-Password-2026!"

        r = ctx.fea.post(
            "/api/v1/fea-users",
            headers=ctx.admin_headers,
            json={"username": username, "role": "user"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        user_id = int(created["id"])
        temp = created["temporary_password"]
        self.assertTrue(temp)
        self.assertTrue(created["must_change_password"])
        self.assertNotIn("password_hash", r.text)
        self.assertNotEqual(temporary_password, temp)

        def disable_user() -> None:
            with contextlib.suppress(Exception):
                ctx.fea.patch(
                    f"/api/v1/fea-users/{user_id}",
                    headers=ctx.admin_headers,
                    json={"status": "disabled"},
                )

        self.addCleanup(disable_user)

        user_client = httpx.Client(base_url=ctx.fea_url, timeout=30.0)
        try:
            r = user_client.post(
                "/api/v1/auth/login",
                json={"username": username, "password": temp},
            )
            self.assertEqual(r.status_code, 200, r.text)
            first = r.json()
            self.assertTrue(first["fea_user"]["must_change_password"])
            first_jwt = first["access_token"]
            first_csrf = first["csrf_token"]

            # While must_change_password is true, control API is closed.
            r = user_client.get("/api/v1/tokens")
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json()["error"]["code"], "PASSWORD_CHANGE_REQUIRED")
            self.assertEqual(
                user_client.get("/api/v1/auth/session").status_code, 200
            )

            payload = {
                "current_password": temp,
                "new_password": new_password,
            }
            r = user_client.post("/api/v1/auth/password", json=payload)
            self.assertEqual(r.status_code, 403)
            r = user_client.post(
                "/api/v1/auth/password",
                headers={"X-FEA-CSRF": "wrong"},
                json=payload,
            )
            self.assertEqual(r.status_code, 403)
            r = user_client.post(
                "/api/v1/auth/password",
                headers={"X-FEA-CSRF": first_csrf},
                json=payload,
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertFalse(r.json()["fea_user"]["must_change_password"])

            # Password change revokes all sessions of the user.
            self.assertEqual(user_client.get("/api/v1/auth/session").status_code, 401)
            self.assertEqual(
                ctx.fea.get(
                    "/api/v1/auth/session",
                    headers={"Authorization": f"Bearer {first_jwt}"},
                ).status_code,
                401,
            )

            r = ctx.fea.post(
                "/api/v1/auth/login",
                json={"username": username, "password": temp},
            )
            self.assertEqual(r.status_code, 401)

            user_client2 = httpx.Client(base_url=ctx.fea_url, timeout=30.0)
            try:
                r = user_client2.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": new_password},
                )
                self.assertEqual(r.status_code, 200, r.text)
                second_jwt = r.json()["access_token"]
                user_headers = {"Authorization": f"Bearer {second_jwt}"}

                r = ctx.fea.get("/api/v1/tokens", headers=user_headers)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["items"], [])

                for path in (
                    "/api/v1/fea-users",
                    "/api/v1/audit",
                ):
                    r = ctx.fea.get(path, headers=user_headers)
                    self.assertEqual(r.status_code, 403, (path, r.text))
                    self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
                r = ctx.fea.get("/api/v1/forgejo-users", headers=user_headers)
                self.assertEqual(r.status_code, 200, r.text)

                foreign_token_id = int(ctx.tokens["control"]["id"])
                r = ctx.fea.get(
                    f"/api/v1/tokens/{foreign_token_id}",
                    headers=user_headers,
                )
                self.assertEqual(r.status_code, 404)
                r = ctx.fea.patch(
                    f"/api/v1/tokens/{foreign_token_id}",
                    headers=user_headers,
                    json={"name": "hijack"},
                )
                self.assertEqual(r.status_code, 404)

                r = ctx.fea.post(
                    "/api/v1/tokens",
                    headers=user_headers,
                    json={
                        "kind": "control",
                        "name": "user-cannot-create",
                        "claims_yaml": make_claims(),
                    },
                )
                self.assertEqual(r.status_code, 403)
            finally:
                user_client2.close()

            r = ctx.fea.post(
                f"/api/v1/fea-users/{user_id}/reset-password",
                headers=ctx.admin_headers,
            )
            self.assertEqual(r.status_code, 200, r.text)
            temp2 = r.json()["temporary_password"]
            self.assertTrue(temp2)
            self.assertTrue(r.json()["must_change_password"])
            self.assertNotIn(temp2, r.text.replace(temp2, ""))

            # Reset revokes the old session.
            self.assertEqual(
                ctx.fea.get(
                    "/api/v1/auth/session",
                    headers={"Authorization": f"Bearer {second_jwt}"},
                ).status_code,
                401,
            )

            user_client3 = httpx.Client(base_url=ctx.fea_url, timeout=30.0)
            try:
                r = user_client3.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": temp2},
                )
                self.assertEqual(r.status_code, 200, r.text)
                third_jwt = r.json()["access_token"]
                self.assertTrue(r.json()["fea_user"]["must_change_password"])

                r = ctx.fea.patch(
                    f"/api/v1/fea-users/{user_id}",
                    headers=ctx.admin_headers,
                    json={"status": "disabled"},
                )
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["status"], "disabled")

                self.assertEqual(
                    ctx.fea.get(
                        "/api/v1/auth/session",
                        headers={"Authorization": f"Bearer {third_jwt}"},
                    ).status_code,
                    401,
                )
                r = user_client3.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": temp2},
                )
                self.assertEqual(r.status_code, 401)
            finally:
                user_client3.close()
        finally:
            user_client.close()

        # Last active admin cannot be demoted/disabled.
        admin_id = int(ctx.admin_user["id"])
        for body in ({"role": "user"}, {"status": "disabled"}):
            r = ctx.fea.patch(
                f"/api/v1/fea-users/{admin_id}",
                headers=ctx.admin_headers,
                json=body,
            )
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["error"]["code"], "CONFLICT")
        self.assertEqual(
            ctx.fea.get("/api/v1/fea-users", headers=ctx.admin_headers).status_code,
            200,
        )


# ---------------------------------------------------------------------------
# Tokens / claims / planes / permissions
# ---------------------------------------------------------------------------


@unittest.skipUnless(LIVE, SKIP_LIVE_REASON)
class TestLiveTokensAndClaims(LiveE2EBase):
    def test_planes_and_fixture_claim_scoping(self) -> None:
        ctx = self.ctx

        r = ctx.fea.get("/api/v1/me", headers=ctx.header("full"))
        self.assertEqual(r.status_code, 200, r.text)
        me = r.json()
        self.assertEqual(me["kind"], "action")
        self.assertEqual(me["token_id"], ctx.tokens["full"]["id"])
        self.assertEqual(me["claims"]["issue.read"], "r")
        self.assertEqual(me["claims"]["issue.create"], "w")
        self.assertNotIn(ctx.tokens["full"]["token"], r.text)

        # Plane separation.
        r = ctx.fea.get("/api/v1/tokens", headers=ctx.header("full"))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

        control_headers = ctx.header("control")
        r = ctx.fea.get("/api/v1/tokens", headers=control_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["items"])
        self.assertNotIn(ctx.tokens["control"]["token"], r.text)
        r = ctx.fea.get("/api/v1/me", headers=control_headers)
        self.assertEqual(r.status_code, 403)
        r = ctx.fea.post("/api/v1/auth/refresh", headers=control_headers)
        self.assertEqual(r.status_code, 403)
        r = ctx.fea.get("/api/v1/auth/session", headers=control_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["via"], "control_token")

        # emptyres: no repos and no projects -> everything is denied/empty.
        r = ctx.fea.get(
            "/api/v1/repos/Acme/app/issues", headers=ctx.header("emptyres")
        )
        self.assertEqual(r.status_code, 403)
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=ctx.header("emptyres"),
            json={"title": "must-not-be-created"},
        )
        self.assertEqual(r.status_code, 403)
        r = ctx.fea.get("/api/v1/orgs/Acme/projects", headers=ctx.header("emptyres"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["items"], [])
        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=ctx.header("emptyres"))
        self.assertEqual(r.status_code, 403)

        # otherrepo: Acme/secret allowed, Acme/app denied; project 1 allowed
        # but its Acme/app cards must be filtered out.
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/app/issues", headers=ctx.header("otherrepo")
            ).status_code,
            403,
        )
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/secret/issues", headers=ctx.header("otherrepo")
            ).status_code,
            200,
        )
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects", headers=ctx.header("otherrepo")
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("Board", [p["title"] for p in r.json()["items"]])
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/1", headers=ctx.header("otherrepo")
        )
        self.assertEqual(r.status_code, 200, r.text)
        board = r.json()
        cards = [c for col in board["columns"] for c in col["issues"]]
        self.assertTrue(all(c["repo"] != "Acme/app" for c in cards), cards)
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/1/issues", headers=ctx.header("otherrepo")
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(all(c["repo"] != "Acme/app" for c in r.json()["items"]))
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=ctx.header("otherrepo"),
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 403)

        # otherproj: only Acme/2 (SecretBoard) is visible.
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects", headers=ctx.header("otherproj")
        )
        self.assertEqual(r.status_code, 200, r.text)
        titles = [p["title"] for p in r.json()["items"]]
        self.assertIn("SecretBoard", titles)
        self.assertNotIn("Board", titles)
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/orgs/Acme/projects/1", headers=ctx.header("otherproj")
            ).status_code,
            403,
        )
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/2", headers=ctx.header("otherproj")
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "SecretBoard")
        r = ctx.fea.get(
            "/api/v1/users/feabot/projects", headers=ctx.header("otherproj")
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["items"], [])

        # read_claim_w: w on a read-only claim normalizes to no right.
        r = ctx.fea.get("/api/v1/me", headers=ctx.header("read_claim_w"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("issue.read", r.json()["claims"])
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/app/issues", headers=ctx.header("read_claim_w")
            ).status_code,
            403,
        )

        # r_issueupdate: update claim is read-only -> PATCH is denied.
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/app/issues/1",
                headers=ctx.header("r_issueupdate"),
            ).status_code,
            200,
        )
        before = ctx.fea.get(
            "/api/v1/repos/Acme/app/issues/1", headers=ctx.header("r_issueupdate")
        ).json()
        r = ctx.fea.patch(
            "/api/v1/repos/Acme/app/issues/1",
            headers=ctx.header("r_issueupdate"),
            json={"title": "must-not-change"},
        )
        self.assertEqual(r.status_code, 403)
        after = ctx.fea.get(
            "/api/v1/repos/Acme/app/issues/1", headers=ctx.header("full")
        ).json()
        self.assertEqual(after["title"], before["title"])
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=ctx.header("r_issueupdate"),
            json={"title": "must-not-be-created"},
        )
        self.assertEqual(r.status_code, 403)

        # w_issueupdate: create/update work, read/comment/delete denied.
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/app/issues", headers=ctx.header("w_issueupdate")
            ).status_code,
            403,
        )
        marker = ctx.unique("w-update")
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=ctx.header("w_issueupdate"),
            json={"title": marker, "body": "created by w_issueupdate"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        index = int(r.json()["index"])
        self.addCleanup(ctx.fj_delete_issue, "Acme", "app", index)
        r = ctx.fea.patch(
            f"/api/v1/repos/Acme/app/issues/{index}",
            headers=ctx.header("w_issueupdate"),
            json={"title": marker + "-updated", "state": "closed"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "closed")
        r = ctx.fea.post(
            f"/api/v1/repos/Acme/app/issues/{index}/comments",
            headers=ctx.header("w_issueupdate"),
            json={"body": "denied"},
        )
        self.assertEqual(r.status_code, 403)
        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}",
            headers=ctx.header("w_issueupdate"),
        )
        self.assertEqual(r.status_code, 403)

        # readonly: read works; all writes are denied by claims.
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/app/issues", headers=ctx.header("readonly")
            ).status_code,
            200,
        )
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/repos/Acme/app/labels", headers=ctx.header("readonly")
            ).status_code,
            200,
        )
        for method, path, kwargs in (
            (
                "post",
                "/api/v1/repos/Acme/app/issues",
                {"json": {"title": "denied"}},
            ),
            (
                "post",
                "/api/v1/repos/Acme/app/issues/1/comments",
                {"json": {"body": "denied"}},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/issues",
                {"json": {"repo": "app", "issue_index": 1}},
            ),
            (
                "delete",
                "/api/v1/orgs/Acme/projects/1/issues/1",
                {"params": {"repo": "app"}},
            ),
        ):
            r = getattr(ctx.fea, method)(
                path, headers=ctx.header("readonly"), **kwargs
            )
            self.assertEqual(r.status_code, 403, (method, path, r.text))
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/1", headers=ctx.header("readonly")
        )
        self.assertEqual(r.status_code, 200, r.text)

        # rw_readonly: issue.read normalized to r, issue.create to w,
        # issue.update normalizes rw to w (write-only action).
        r = ctx.fea.get("/api/v1/me", headers=ctx.header("rw_readonly"))
        self.assertEqual(r.status_code, 200, r.text)
        claims = r.json()["claims"]
        self.assertEqual(claims["issue.read"], "r")
        self.assertEqual(claims["issue.create"], "w")
        self.assertEqual(claims["issue.update"], "w")
        marker = ctx.unique("rw-readonly")
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=ctx.header("rw_readonly"),
            json={"title": marker},
        )
        self.assertEqual(r.status_code, 201, r.text)
        index = int(r.json()["index"])
        self.addCleanup(ctx.fj_delete_issue, "Acme", "app", index)
        r = ctx.fea.patch(
            f"/api/v1/repos/Acme/app/issues/{index}",
            headers=ctx.header("rw_readonly"),
            json={"body": "updated"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["body"], "updated")
        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}",
            headers=ctx.header("rw_readonly"),
        )
        self.assertEqual(r.status_code, 403)

    def test_token_validation_lifecycle_and_expiry(self) -> None:
        ctx = self.ctx
        admin_headers = ctx.admin_headers

        # /tokens/validate normalizes r/w/rw and rejects malformed claims.
        valid_yaml = make_claims(
            repos=["Acme/app"],
            projects=["Acme/1"],
            actions={
                "issue.read": "w",
                "issue.comment.read": "rw",
                "issue.create": "rw",
                "issue.delete": "r",
                "issue.update": "rw",
            },
        )
        r = ctx.fea.post(
            "/api/v1/tokens/validate",
            headers=admin_headers,
            json={"claims_yaml": valid_yaml},
        )
        self.assertEqual(r.status_code, 200, r.text)
        validated = r.json()
        self.assertNotIn("issue.read", validated["claims"])
        self.assertEqual(validated["claims"]["issue.comment.read"], "r")
        self.assertEqual(validated["claims"]["issue.create"], "w")
        self.assertNotIn("issue.delete", validated["claims"])
        self.assertEqual(validated["claims"]["issue.update"], "w")

        bad_claims = [
            "issue.read: r\n",
            "expiresAt: 2020-01-01T00:00:00Z\nissue.read: r\n",
            make_claims(actions={"no.such.claim": "r"}),
            "expiresAt: 2099-01-01T00:00:00Z\nissue.read: r\nissue.read: w\n",
            f"expiresAt: {_future_iso()}\nrepos: [\"app\"]\nissue.read: r\n",
            f"expiresAt: {_future_iso()}\nprojects: [\"Board\"]\nproject.read: r\n",
        ]
        for yaml_text in bad_claims:
            r = ctx.fea.post(
                "/api/v1/tokens/validate",
                headers=admin_headers,
                json={"claims_yaml": yaml_text},
            )
            self.assertEqual(r.status_code, 400, (yaml_text, r.text))
            self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        # Invalid create payloads.
        r = ctx.fea.post(
            "/api/v1/tokens",
            headers=admin_headers,
            json={
                "kind": "action",
                "name": ctx.unique("missing-fj"),
                "claims_yaml": make_claims(),
            },
        )
        self.assertEqual(r.status_code, 400)
        r = ctx.fea.post(
            "/api/v1/tokens",
            headers=admin_headers,
            json={
                "kind": "action",
                "name": ctx.unique("bad-fj"),
                "forgejo_user_id": 999999,
                "claims_yaml": make_claims(),
            },
        )
        self.assertEqual(r.status_code, 404)
        r = ctx.fea.post(
            "/api/v1/tokens",
            headers=admin_headers,
            json={
                "kind": "control",
                "name": ctx.unique("bad-ctl"),
                "forgejo_user_id": 1,
                "claims_yaml": make_claims(),
            },
        )
        self.assertEqual(r.status_code, 400)

        # Action token lifecycle.
        action = ctx.create_token(
            self,
            name=ctx.unique("lifecycle-action"),
            claims_yaml=make_claims(
                repos=["Acme/app"],
                projects=["Acme/1"],
                actions={"issue.read": "r", "issue.create": "w"},
            ),
        )
        action_id = int(action["id"])
        action_secret = action["token"]
        self.assertTrue(action_secret.startswith(f"fea_act_{action_id}_"))
        self.assertNotIn("token_hash", action)
        self.assertEqual(action["claims"]["issue.read"], "r")

        r = ctx.fea.get(
            f"/api/v1/tokens/{action_id}", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(action_secret, r.text)
        r = ctx.fea.get("/api/v1/tokens", headers=admin_headers)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(action_secret, r.text)
        r = ctx.fea.get("/api/v1/me", headers=ctx.bearer(action_secret))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["token_id"], action_id)
        self.assertNotIn(action_secret, r.text)

        # Wrong secret / unknown id / malformed token.
        tampered = action_secret[:-1] + ("0" if action_secret[-1] != "0" else "1")
        self.assertEqual(
            ctx.fea.get("/api/v1/me", headers=ctx.bearer(tampered)).status_code, 401
        )
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(f"fea_act_999999_{'0' * 64}")
            ).status_code,
            401,
        )

        # Rename / describe.
        r = ctx.fea.patch(
            f"/api/v1/tokens/{action_id}",
            headers=admin_headers,
            json={"name": ctx.unique("lifecycle-renamed"), "description": "e2e"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["description"], "e2e")
        self.assertNotIn(action_secret, r.text)

        # Update claims: remove create, keep read.
        r = ctx.fea.patch(
            f"/api/v1/tokens/{action_id}",
            headers=admin_headers,
            json={
                "claims_yaml": make_claims(
                    repos=["Acme/app"], actions={"issue.read": "r"}
                )
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["claims"]["issue.read"], "r")
        self.assertNotIn("issue.create", r.json()["claims"])
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=ctx.bearer(action_secret),
            json={"title": "denied-after-claims-update"},
        )
        self.assertEqual(r.status_code, 403)

        # Reissue invalidates the old secret immediately.
        r = ctx.fea.post(
            f"/api/v1/tokens/{action_id}/reissue", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        reissued_secret = r.json()["token"]
        self.assertNotEqual(reissued_secret, action_secret)
        self.assertNotIn(action_secret, r.text)
        self.assertNotIn(reissued_secret, r.text.replace(reissued_secret, ""))
        self.assertEqual(
            ctx.fea.get("/api/v1/me", headers=ctx.bearer(action_secret)).status_code,
            401,
        )
        self.assertEqual(
            ctx.fea.get("/api/v1/me", headers=ctx.bearer(reissued_secret)).status_code,
            200,
        )

        # Revoke is idempotent; revoked token can be edited and reissued.
        r = ctx.fea.delete(f"/api/v1/tokens/{action_id}", headers=admin_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["revoked"])
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(reissued_secret)
            ).status_code,
            401,
        )
        r = ctx.fea.patch(
            f"/api/v1/tokens/{action_id}",
            headers=admin_headers,
            json={"name": ctx.unique("revoked-action")},
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = ctx.fea.delete(f"/api/v1/tokens/{action_id}", headers=admin_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["revoked"])
        r = ctx.fea.post(
            f"/api/v1/tokens/{action_id}/reissue", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        revived_secret = r.json()["token"]
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(reissued_secret)
            ).status_code,
            401,
        )
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(revived_secret)
            ).status_code,
            200,
        )
        r = ctx.fea.post(
            f"/api/v1/tokens/{action_id}/reissue",
            headers=admin_headers,
            json={"ttl_minutes": 10},
        )
        self.assertEqual(r.status_code, 200, r.text)
        ttl_action_secret = r.json()["token"]
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(revived_secret)
            ).status_code,
            401,
        )
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(ttl_action_secret)
            ).status_code,
            200,
        )
        r = ctx.fea.post(
            f"/api/v1/tokens/{action_id}/delete", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/me", headers=ctx.bearer(ttl_action_secret)
            ).status_code,
            401,
        )

        # Control token lifecycle.
        control = ctx.create_token(
            self,
            name=ctx.unique("lifecycle-control"),
            claims_yaml=make_claims(actions={"issue.read": "r"}),
            kind="control",
        )
        control_id = int(control["id"])
        control_secret = control["token"]
        self.assertTrue(control_secret.startswith(f"fea_ctl_{control_id}_"))
        r = ctx.fea.get("/api/v1/tokens", headers=ctx.bearer(control_secret))
        self.assertEqual(r.status_code, 200, r.text)
        r = ctx.fea.post(
            f"/api/v1/tokens/{control_id}/reissue", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        new_control = r.json()["token"]
        self.assertNotEqual(new_control, control_secret)
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/tokens", headers=ctx.bearer(control_secret)
            ).status_code,
            401,
        )
        self.assertEqual(
            ctx.fea.get("/api/v1/tokens", headers=ctx.bearer(new_control)).status_code,
            200,
        )
        r = ctx.fea.delete(f"/api/v1/tokens/{control_id}", headers=admin_headers)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["revoked"])
        self.assertEqual(
            ctx.fea.get("/api/v1/tokens", headers=ctx.bearer(new_control)).status_code,
            401,
        )
        r = ctx.fea.post(
            f"/api/v1/tokens/{control_id}/reissue", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        revived_control = r.json()["token"]
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/tokens", headers=ctx.bearer(new_control)
            ).status_code,
            401,
        )
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/tokens", headers=ctx.bearer(revived_control)
            ).status_code,
            200,
        )
        r = ctx.fea.post(
            f"/api/v1/tokens/{control_id}/delete", headers=admin_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/tokens", headers=ctx.bearer(revived_control)
            ).status_code,
            401,
        )

        # Short-lived token expires on the real server clock.
        short = ctx.create_token(
            self,
            name=ctx.unique("short-lived"),
            claims_yaml=make_claims(
                repos=["Acme/app"],
                actions={"issue.read": "r"},
                expires_at=_future_iso(3),
            ),
        )
        short_headers = ctx.bearer(short["token"])
        self.assertEqual(
            ctx.fea.get("/api/v1/me", headers=short_headers).status_code, 200
        )
        time.sleep(3.5)
        r = ctx.fea.get("/api/v1/me", headers=short_headers)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(r.json()["error"]["code"], "UNAUTHENTICATED")


# ---------------------------------------------------------------------------
# Issues / comments / labels
# ---------------------------------------------------------------------------


@unittest.skipUnless(LIVE, SKIP_LIVE_REASON)
class TestLiveIssues(LiveE2EBase):
    def test_issue_comments_labels_crud(self) -> None:
        ctx = self.ctx
        full = ctx.header("full")

        r = ctx.fea.get("/api/v1/repos/Acme/app/labels", headers=full)
        self.assertEqual(r.status_code, 200, r.text)
        labels = r.json()["items"]
        self.assertTrue(labels)
        bug = next((label for label in labels if label["name"] == "bug"), None)
        self.assertIsNotNone(bug, labels)
        bug_id = int(bug["id"])

        marker = ctx.unique("issue")
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=full,
            json={
                "title": marker,
                "body": "e2e body",
                "labels": [bug_id],
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        index = int(created["index"])
        self.addCleanup(ctx.fj_delete_issue, "Acme", "app", index)
        self.assertEqual(created["title"], marker)
        self.assertEqual(created["body"], "e2e body")
        self.assertEqual(created["state"], "open")
        self.assertEqual([label["name"] for label in created["labels"]], ["bug"])
        for forbidden in ("repository", "assets", "original_author"):
            self.assertNotIn(forbidden, created)
        self.assertNotIn("id", created)
        self.assertEqual(created["url"], f"/Acme/app/issues/{index}")

        # Listing includes the created issue (no q search: real Forgejo 17.0.4
        # returned no matches for q in this stand).
        r = ctx.fea.get(
            "/api/v1/repos/Acme/app/issues",
            headers=full,
            params={"state": "all", "limit": 100},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(index, [item["index"] for item in r.json()["items"]])

        r = ctx.fea.get(f"/api/v1/repos/Acme/app/issues/{index}", headers=full)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], marker)

        # Comments CRUD + wrong issue binding.
        r = ctx.fea.post(
            f"/api/v1/repos/Acme/app/issues/{index}/comments",
            headers=full,
            json={"body": "hello e2e"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        comment = r.json()
        comment_id = int(comment["id"])
        self.assertEqual(comment["body"], "hello e2e")
        self.assertNotIn("original_author", comment)

        r = ctx.fea.get(
            f"/api/v1/repos/Acme/app/issues/{index}/comments", headers=full
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(comment_id, [item["id"] for item in r.json()["items"]])

        r = ctx.fea.patch(
            f"/api/v1/repos/Acme/app/issues/{index}/comments/{comment_id}",
            headers=full,
            json={"body": "edited e2e"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["body"], "edited e2e")

        other_index = 1 if index != 1 else 2
        r = ctx.fea.patch(
            f"/api/v1/repos/Acme/app/issues/{other_index}/comments/{comment_id}",
            headers=full,
            json={"body": "wrong issue"},
        )
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["error"]["code"], "NOT_FOUND")

        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}/comments/{comment_id}",
            headers=full,
        )
        self.assertEqual(r.status_code, 204)
        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}/comments/{comment_id}",
            headers=full,
        )
        self.assertEqual(r.status_code, 404)

        # Update issue: close/reopen.
        r = ctx.fea.patch(
            f"/api/v1/repos/Acme/app/issues/{index}",
            headers=full,
            json={"title": marker + "-updated", "body": "updated", "state": "closed"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        updated = r.json()
        self.assertEqual(updated["title"], marker + "-updated")
        self.assertEqual(updated["body"], "updated")
        self.assertEqual(updated["state"], "closed")
        self.assertIsNotNone(updated["closed_at"])

        r = ctx.fea.patch(
            f"/api/v1/repos/Acme/app/issues/{index}",
            headers=full,
            json={"state": "open"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "open")

        # Labels: clear, add by name, replace by id, remove.
        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}/labels/{bug_id}",
            headers=full,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["labels"], [])

        r = ctx.fea.post(
            f"/api/v1/repos/Acme/app/issues/{index}/labels",
            headers=full,
            json={"labels": ["bug"]},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([label["name"] for label in r.json()["labels"]], ["bug"])

        r = ctx.fea.put(
            f"/api/v1/repos/Acme/app/issues/{index}/labels",
            headers=full,
            json={"labels": [bug_id]},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([label["id"] for label in r.json()["labels"]], [bug_id])

        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}/labels/{bug_id}",
            headers=full,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["labels"], [])

        # Validation errors.
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=full,
            json={"title": ""},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")
        r = ctx.fea.get(
            "/api/v1/repos/Acme/app/issues",
            headers=full,
            params={"limit": 1000},
        )
        self.assertEqual(r.status_code, 400)
        r = ctx.fea.get("/api/v1/repos/Acme/app/issues/0", headers=full)
        self.assertEqual(r.status_code, 400)

        # Live Forgejo: the test bot is not admin, so DELETE via FEA is denied upstream;
        # cleanup uses the admin cookie and then the issue is gone.
        r = ctx.fea.delete(
            f"/api/v1/repos/Acme/app/issues/{index}", headers=full
        )
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
        r = ctx.fj.delete(f"/api/v1/repos/Acme/app/issues/{index}")
        self.assertEqual(r.status_code, 204, r.text)
        r = ctx.fea.get(f"/api/v1/repos/Acme/app/issues/{index}", headers=full)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"]["code"], "NOT_FOUND")


# ---------------------------------------------------------------------------
# Projects (web adapter)
# ---------------------------------------------------------------------------


@unittest.skipUnless(LIVE, SKIP_LIVE_REASON)
class TestLiveProjects(LiveE2EBase):
    def _board_cards(self, board: dict) -> list[dict]:
        return [card for column in board["columns"] for card in column["issues"]]

    def test_org_project_board_and_card_flow(self) -> None:
        ctx = self.ctx
        full = ctx.header("full")

        r = ctx.fea.get("/api/v1/orgs/Acme/projects", headers=full)
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertEqual([item["id"] for item in items], [1])
        self.assertEqual(items[0]["title"], "Board")
        self.assertTrue(all(item["title"].lower() != "edit" for item in items))
        self.assertEqual(
            ctx.fea.get("/api/v1/orgs/Acme/projects/2", headers=full).status_code,
            403,
        )

        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=full)
        self.assertEqual(r.status_code, 200, r.text)
        board = r.json()
        self.assertEqual(board["title"], "Board")
        self.assertEqual(
            [column["title"] for column in board["columns"]],
            ["Backlog", "To do", "In progress", "Done"],
        )
        self.assertTrue(
            all(card["repo"] == "Acme/app" for card in self._board_cards(board))
        )

        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1/issues", headers=full)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(
            all(card["repo"] == "Acme/app" for card in r.json()["items"])
        )
        for repo_filter in ("app", "Acme/app"):
            r = ctx.fea.get(
                "/api/v1/orgs/Acme/projects/1/issues",
                headers=full,
                params={"repo": repo_filter},
            )
            self.assertEqual(r.status_code, 200, (repo_filter, r.text))
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            params={"repo": "secret"},
        )
        self.assertEqual(r.status_code, 403)

        # Project allowlist by title works against real HTML (no Edit bug).
        by_title = ctx.create_token(
            self,
            name=ctx.unique("project-by-title"),
            claims_yaml=make_claims(
                repos=["Acme/app"],
                projects=["Acme/Board"],
                actions={
                    "project.read": "r",
                    "project.issue.list": "r",
                },
            ),
        )
        title_headers = ctx.bearer(by_title["token"])
        r = ctx.fea.get("/api/v1/orgs/Acme/projects", headers=title_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([p["title"] for p in r.json()["items"]], ["Board"])
        self.assertEqual(
            ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=title_headers).status_code,
            200,
        )
        self.assertEqual(
            ctx.fea.get("/api/v1/orgs/Acme/projects/2", headers=title_headers).status_code,
            403,
        )

        # Create a disposable issue for the project flow.
        marker = ctx.unique("project-card")
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers=full,
            json={"title": marker},
        )
        self.assertEqual(r.status_code, 201, r.text)
        index = int(r.json()["index"])
        self.addCleanup(ctx.fj_delete_issue, "Acme", "app", index)

        # Validation errors before binding.
        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            json={"repo": "app", "issue_index": index, "column_id": 99999},
        )
        self.assertEqual(r.status_code, 404, r.text)
        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            json={"repo": "feabot/app", "issue_index": index},
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")
        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects/99999/issues",
            headers=full,
            json={"repo": "app", "issue_index": index},
        )
        self.assertEqual(r.status_code, 404)
        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            json={"repo": "app", "issue_index": 999999},
        )
        self.assertEqual(r.status_code, 404)

        # Bind to default column.
        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            json={"repo": "app", "issue_index": index},
        )
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()
        first_column = board["columns"][0]
        target_column = board["columns"][2]
        self.assertEqual(card["project_id"], 1)
        self.assertEqual(card["repo"], "Acme/app")
        self.assertEqual(card["issue_index"], index)
        self.assertEqual(card["title"], marker)
        self.assertEqual(card["column_id"], first_column["id"])
        self.assertEqual(card["column_title"], first_column["title"])

        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=full)
        self.assertEqual(r.status_code, 200)
        cards = self._board_cards(r.json())
        matches = [
            c for c in cards if c["repo"] == "Acme/app" and c["issue_index"] == index
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["column_id"], first_column["id"])

        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn(
            index,
            [
                c["issue_index"]
                for c in r.json()["items"]
                if c["repo"] == "Acme/app"
            ],
        )

        # Repeated add is an idempotent no-op.
        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=full,
            json={"repo": "Acme/app", "issue_index": index},
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=full)
        cards = self._board_cards(r.json())
        self.assertEqual(
            len(
                [
                    c
                    for c in cards
                    if c["repo"] == "Acme/app" and c["issue_index"] == index
                ]
            ),
            1,
        )

        # Move between columns.
        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/1/issues/{index}/move",
            headers=full,
            json={"repo": "app", "column_id": target_column["id"], "sorting": 0},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_id"], target_column["id"])
        self.assertEqual(r.json()["column_title"], target_column["title"])
        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=full)
        cards = self._board_cards(r.json())
        moved = [
            c for c in cards if c["repo"] == "Acme/app" and c["issue_index"] == index
        ]
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0]["column_id"], target_column["id"])
        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/1/issues/{index}/move",
            headers=full,
            json={"repo": "app", "column_id": 99999},
        )
        self.assertEqual(r.status_code, 404)

        # Remove is idempotent.
        r = ctx.fea.delete(
            f"/api/v1/orgs/Acme/projects/1/issues/{index}", headers=full
        )
        self.assertEqual(r.status_code, 400, r.text)
        r = ctx.fea.delete(
            f"/api/v1/orgs/Acme/projects/1/issues/{index}",
            headers=full,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])
        r = ctx.fea.delete(
            f"/api/v1/orgs/Acme/projects/1/issues/{index}",
            headers=full,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["removed"])
        r = ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=full)
        cards = self._board_cards(r.json())
        self.assertFalse(
            any(
                c["repo"] == "Acme/app" and c["issue_index"] == index
                for c in cards
            )
        )

    def test_user_project_board_and_card_flow(self) -> None:
        ctx = self.ctx
        token = ctx.create_token(
            self,
            name=ctx.unique("user-project"),
            claims_yaml=make_claims(
                repos=["feabot/botrepo"],
                projects=["feabot/3"],
                actions={
                    "issue.read": "r",
                    "issue.create": "w",
                    "issue.update": "rw",
                    "issue.delete": "w",
                    "issue.comment.read": "r",
                    "issue.comment.create": "w",
                    "issue.label.read": "r",
                    "project.read": "r",
                    "project.issue.list": "r",
                    "project.issue.add": "w",
                    "project.issue.remove": "w",
                    "project.issue.move": "w",
                },
            ),
        )
        headers = ctx.bearer(token["token"])

        r = ctx.fea.get("/api/v1/users/feabot/projects", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertEqual([item["id"] for item in items], [3])
        self.assertEqual(items[0]["title"], "Board")
        self.assertTrue(all(item["title"].lower() != "edit" for item in items))

        r = ctx.fea.get("/api/v1/users/feabot/projects/3", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        board = r.json()
        self.assertEqual(board["title"], "Board")
        self.assertGreaterEqual(len(board["columns"]), 2)
        self.assertEqual(board["columns"][0]["title"], "Backlog")
        self.assertEqual(
            ctx.fea.get(
                "/api/v1/users/feabot/projects/1", headers=headers
            ).status_code,
            404,
        )
        self.assertEqual(
            ctx.fea.get("/api/v1/orgs/Acme/projects/1", headers=headers).status_code,
            403,
        )

        marker = ctx.unique("botrepo-card")
        r = ctx.fea.post(
            "/api/v1/repos/feabot/botrepo/issues",
            headers=headers,
            json={"title": marker},
        )
        self.assertEqual(r.status_code, 201, r.text)
        index = int(r.json()["index"])
        self.addCleanup(ctx.fj_delete_issue, "feabot", "botrepo", index)

        r = ctx.fea.post(
            "/api/v1/users/feabot/projects/3/issues",
            headers=headers,
            json={"repo": "Acme/app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        r = ctx.fea.post(
            "/api/v1/users/feabot/projects/3/issues",
            headers=headers,
            json={"repo": "app", "issue_index": index},
        )
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

        r = ctx.fea.post(
            "/api/v1/users/feabot/projects/3/issues",
            headers=headers,
            json={"repo": "botrepo", "issue_index": index},
        )
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()
        self.assertEqual(card["project_id"], 3)
        self.assertEqual(card["repo"], "feabot/botrepo")
        self.assertEqual(card["issue_index"], index)
        self.assertEqual(card["column_id"], board["columns"][0]["id"])

        target = board["columns"][1]
        r = ctx.fea.post(
            f"/api/v1/users/feabot/projects/3/issues/{index}/move",
            headers=headers,
            json={"repo": "botrepo", "column_id": target["id"], "sorting": 0},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_id"], target["id"])

        r = ctx.fea.get("/api/v1/users/feabot/projects/3", headers=headers)
        self.assertEqual(r.status_code, 200)
        cards = [c for col in r.json()["columns"] for c in col["issues"]]
        matches = [
            c for c in cards if c["repo"] == "feabot/botrepo" and c["issue_index"] == index
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["column_id"], target["id"])

        r = ctx.fea.delete(
            f"/api/v1/users/feabot/projects/3/issues/{index}",
            headers=headers,
            params={"repo": "botrepo"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])
        r = ctx.fea.delete(
            f"/api/v1/users/feabot/projects/3/issues/{index}",
            headers=headers,
            params={"repo": "botrepo"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["removed"])


    def test_project_and_column_management_lifecycle(self) -> None:
        ctx = self.ctx
        marker = ctx.unique("managed-project")
        renamed = ctx.unique("renamed-project")
        token = ctx.create_token(
            self,
            name=ctx.unique("project-mgmt"),
            claims_yaml=make_claims(
                projects=["Acme/*"],
                actions={
                    "project.read": "r",
                    "project.create": "w",
                    "project.update": "w",
                    "project.delete": "w",
                    "project.column.create": "w",
                    "project.column.update": "w",
                    "project.column.delete": "w",
                    "project.column.move": "w",
                    "project.column.default": "w",
                },
            ),
        )
        headers = ctx.bearer(token["token"])
        known_ids: set[int] = set()
        known_titles: set[str] = {marker, renamed}

        def cleanup_projects() -> None:
            for project_id in list(known_ids):
                with contextlib.suppress(Exception):
                    ctx.fea.delete(
                        f"/api/v1/orgs/Acme/projects/{project_id}",
                        headers=headers,
                    )
            for title in list(known_titles):
                with contextlib.suppress(Exception):
                    response = ctx.fea.get(
                        "/api/v1/orgs/Acme/projects",
                        headers=headers,
                        params={"state": "all", "q": title},
                    )
                    if response.status_code != 200:
                        continue
                    for item in response.json().get("items", []):
                        if item.get("title") == title:
                            ctx.fea.delete(
                                f"/api/v1/orgs/Acme/projects/{item['id']}",
                                headers=headers,
                            )

        self.addCleanup(cleanup_projects)

        r = ctx.fea.post(
            "/api/v1/orgs/Acme/projects",
            headers=headers,
            json={
                "title": marker,
                "description": "Managed project",
                "template_type": "none",
                "card_type": "images_and_text",
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        project = r.json()
        project_id = int(project["id"])
        known_ids.add(project_id)
        self.assertEqual(project["owner"], "Acme")
        self.assertEqual(project["title"], marker)
        self.assertEqual(project["state"], "open")
        self.assertTrue(project["url"].endswith(f"/Acme/-/projects/{project_id}"))

        r = ctx.fea.get(f"/api/v1/orgs/Acme/projects/{project_id}", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        board = r.json()
        self.assertEqual(board["title"], marker)
        self.assertEqual(board["state"], "open")
        self.assertEqual(board["columns"], [])

        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns",
            headers=headers,
            json={"title": "Todo", "color": "#112233"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        first = r.json()
        first_id = int(first["id"])
        self.assertEqual(first["title"], "Todo")
        self.assertEqual(first["color"], "#112233")
        self.assertTrue(first["default"])

        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns",
            headers=headers,
            json={"title": "Doing", "color": "#ABCDEF"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        second = r.json()
        second_id = int(second["id"])
        self.assertEqual(second["color"], "#abcdef")
        self.assertFalse(second["default"])

        r = ctx.fea.put(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/{first_id}",
            headers=headers,
            json={"title": "Todo updated", "color": "#AABBCC"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "Todo updated")
        self.assertEqual(r.json()["color"], "#aabbcc")
        r = ctx.fea.put(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/{first_id}",
            headers=headers,
            json={"color": None},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["color"])

        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/{second_id}/default",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["default"])
        r = ctx.fea.get(f"/api/v1/orgs/Acme/projects/{project_id}", headers=headers)
        defaults = {item["id"]: item["default"] for item in r.json()["columns"]}
        self.assertTrue(defaults[second_id])
        self.assertFalse(defaults[first_id])

        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/move",
            headers=headers,
            json={"column_ids": [second_id, first_id]},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [item["id"] for item in r.json()["columns"]],
            [second_id, first_id],
        )
        self.assertEqual(
            [item["sorting"] for item in r.json()["columns"]], [0, 1]
        )

        r = ctx.fea.patch(
            f"/api/v1/orgs/Acme/projects/{project_id}",
            headers=headers,
            json={
                "title": renamed,
                "description": "Updated description",
                "card_type": "text_only",
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], renamed)
        self.assertEqual(r.json()["state"], "open")

        r = ctx.fea.patch(
            f"/api/v1/orgs/Acme/projects/{project_id}",
            headers=headers,
            json={"state": "closed"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "closed")
        r = ctx.fea.get(
            "/api/v1/orgs/Acme/projects",
            headers=headers,
            params={"state": "closed", "q": renamed},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(project_id, [item["id"] for item in r.json()["items"]])
        r = ctx.fea.patch(
            f"/api/v1/orgs/Acme/projects/{project_id}",
            headers=headers,
            json={"state": "open"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "open")

        r = ctx.fea.delete(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/{second_id}",
            headers=headers,
        )
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "CONFLICT")
        r = ctx.fea.post(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/{first_id}/default",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = ctx.fea.delete(
            f"/api/v1/orgs/Acme/projects/{project_id}/columns/{second_id}",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.json(),
            {"project_id": project_id, "column_id": second_id, "deleted": True},
        )
        r = ctx.fea.get(f"/api/v1/orgs/Acme/projects/{project_id}", headers=headers)
        self.assertEqual([item["id"] for item in r.json()["columns"]], [first_id])

        r = ctx.fea.delete(
            f"/api/v1/orgs/Acme/projects/{project_id}", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.json(), {"project_id": project_id, "deleted": True}
        )
        known_ids.discard(project_id)
        self.assertEqual(
            ctx.fea.get(
                f"/api/v1/orgs/Acme/projects/{project_id}", headers=headers
            ).status_code,
            404,
        )

    def test_user_project_management_lifecycle(self) -> None:
        ctx = self.ctx
        marker = ctx.unique("user-managed-project")
        token = ctx.create_token(
            self,
            name=ctx.unique("user-project-mgmt"),
            claims_yaml=make_claims(
                projects=["feabot/*"],
                actions={
                    "project.read": "r",
                    "project.create": "w",
                    "project.delete": "w",
                    "project.column.create": "w",
                },
            ),
        )
        headers = ctx.bearer(token["token"])
        known_ids: set[int] = set()

        def cleanup_projects() -> None:
            for project_id in list(known_ids):
                with contextlib.suppress(Exception):
                    ctx.fea.delete(
                        f"/api/v1/users/feabot/projects/{project_id}",
                        headers=headers,
                    )
            with contextlib.suppress(Exception):
                response = ctx.fea.get(
                    "/api/v1/users/feabot/projects",
                    headers=headers,
                    params={"state": "all", "q": marker},
                )
                if response.status_code == 200:
                    for item in response.json().get("items", []):
                        if item.get("title") == marker:
                            ctx.fea.delete(
                                f"/api/v1/users/feabot/projects/{item['id']}",
                                headers=headers,
                            )

        self.addCleanup(cleanup_projects)

        r = ctx.fea.post(
            "/api/v1/users/feabot/projects",
            headers=headers,
            json={"title": marker, "template_type": "none"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        project = r.json()
        project_id = int(project["id"])
        known_ids.add(project_id)
        self.assertEqual(project["owner"], "feabot")
        self.assertEqual(project["title"], marker)

        r = ctx.fea.post(
            f"/api/v1/users/feabot/projects/{project_id}/columns",
            headers=headers,
            json={"title": "Inbox"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["title"], "Inbox")
        self.assertTrue(r.json()["default"])

        r = ctx.fea.delete(
            f"/api/v1/users/feabot/projects/{project_id}", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        known_ids.discard(project_id)


# ---------------------------------------------------------------------------
# Security guards / body limits / audit
# ---------------------------------------------------------------------------


@unittest.skipUnless(LIVE, SKIP_LIVE_REASON)
class TestLiveSecurityAndAudit(LiveE2EBase):
    def test_path_and_header_guards_and_body_limits(self) -> None:
        ctx = self.ctx
        full = ctx.header("full")

        for raw_path in (
            "/api/v1/repos/Acme/%2e%2e/issues",
            "/api/v1/healthz/../healthz",
            "/api/v1//healthz",
            "/api/v1/healthz;foo=1",
            "/api/v1/repos/Acme/app%5c/issues",
        ):
            response = raw_http(
                ctx.fea_url,
                "GET",
                raw_path,
                headers=full,
            )
            self.assertEqual(response.status, 400, (raw_path, response.text))
            self.assertEqual(
                response.json()["error"]["code"], "INVALID_REQUEST", raw_path
            )

        for extra_headers in (
            {"X-HTTP-Method-Override": "POST"},
            {"Upgrade": "websocket"},
        ):
            response = raw_http(
                ctx.fea_url,
                "GET",
                "/api/v1/healthz",
                headers=extra_headers,
            )
            self.assertEqual(response.status, 400, response.text)
            self.assertEqual(response.json()["error"]["code"], "INVALID_REQUEST")

        response = raw_http(
            ctx.fea_url,
            "POST",
            "/api/v1/tokens/validate",
            headers={
                "Content-Type": "application/json",
                "Content-Length": "abc",
            },
            body=b"{}",
        )
        self.assertEqual(response.status, 400, response.text)
        if "application/json" in response.headers.get("content-type", ""):
            self.assertEqual(response.json()["error"]["code"], "INVALID_REQUEST")
        else:
            # uvicorn rejects a non-numeric Content-Length before the ASGI app.
            self.assertIn("Invalid HTTP request", response.text)

        max_body = _live_max_body_bytes()
        oversized = b'{"title":"' + b"x" * (max_body + 100) + b'"}'
        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers={**full, "Content-Type": "application/json"},
            content=oversized,
        )
        self.assertEqual(r.status_code, 413, r.text)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        def big_chunks():
            yield b'{"title":"'
            yield b"y" * (max_body + 100)
            yield b'"}'

        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers={**full, "Content-Type": "application/json"},
            content=big_chunks(),
        )
        self.assertEqual(r.status_code, 413, r.text)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        marker = ctx.unique("chunked-ok")
        payload = json.dumps({"title": marker}).encode("utf-8")

        def small_chunks():
            midpoint = len(payload) // 2
            yield payload[:midpoint]
            yield payload[midpoint:]

        r = ctx.fea.post(
            "/api/v1/repos/Acme/app/issues",
            headers={**full, "Content-Type": "application/json"},
            content=small_chunks(),
        )
        self.assertEqual(r.status_code, 201, r.text)
        index = int(r.json()["index"])
        self.addCleanup(ctx.fj_delete_issue, "Acme", "app", index)
        self.assertEqual(r.json()["title"], marker)

    def test_audit_and_no_secret_leaks_and_cookie_ops(self) -> None:
        ctx = self.ctx

        self.assertEqual(
            ctx.fea.get("/api/v1/me", headers=ctx.header("full")).status_code, 200
        )
        self.assertEqual(
            ctx.fea.get("/api/v1/tokens", headers=ctx.header("full")).status_code,
            403,
        )

        r = ctx.fea.get(
            "/api/v1/audit",
            headers=ctx.admin_headers,
            params={"limit": 500},
        )
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertTrue(items)
        self.assertTrue(
            any(
                item.get("path") == "/api/v1/me"
                and item.get("status") == 200
                and item.get("outcome") == "allow"
                for item in items
            )
        )
        self.assertTrue(
            any(
                item.get("path") == "/api/v1/tokens"
                and item.get("status") == 403
                and item.get("outcome") == "deny"
                for item in items
            )
        )

        secrets_to_check = [
            token["token"] for token in ctx.tokens.values() if token.get("token")
        ] + [ctx.admin_jwt, ctx.admin_password]
        if ctx.bot_session:
            secrets_to_check.append(ctx.bot_session)

        for secret in secrets_to_check:
            self.assertNotIn(secret, r.text)

        r = ctx.fea.get("/api/v1/tokens", headers=ctx.admin_headers)
        self.assertEqual(r.status_code, 200)
        for secret in secrets_to_check:
            self.assertNotIn(secret, r.text)

        for token_key in ("full", "control"):
            token_id = ctx.tokens[token_key]["id"]
            r = ctx.fea.get(
                f"/api/v1/tokens/{token_id}", headers=ctx.admin_headers
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn(ctx.tokens[token_key]["token"], r.text)
            self.assertNotIn("token_hash", r.text)

        r = ctx.fea.get("/api/v1/forgejo-users", headers=ctx.admin_headers)
        self.assertEqual(r.status_code, 200, r.text)
        users = r.json()["items"]
        self.assertTrue(users)
        self.assertTrue(all(user["status"] == "active" for user in users))
        self.assertNotIn("cookie", r.text.lower())
        self.assertNotIn("session_ciphertext", r.text)
        for secret in secrets_to_check:
            self.assertNotIn(secret, r.text)

        if ctx.bot_session:
            target = next(
                (u for u in users if u["username"] == os.environ.get("FORGEJO_BOT_USERNAME", "feabot")),
                users[0],
            )
            user_id = int(target["id"])
            r = ctx.fea.post(
                f"/api/v1/forgejo-users/{user_id}/check",
                headers=ctx.admin_headers,
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["status"], "active")
            self.assertNotIn(ctx.bot_session, r.text)

            # Invalid cookie update is rejected without touching the active one.
            invalid_cookie = "session=invalid-e2e-cookie"
            r = ctx.fea.post(
                f"/api/v1/forgejo-users/{user_id}/cookie",
                headers=ctx.admin_headers,
                json={"cookie": invalid_cookie},
            )
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")
            self.assertNotIn(invalid_cookie, r.text)
            r = ctx.fea.get(
                f"/api/v1/forgejo-users/{user_id}", headers=ctx.admin_headers
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["status"], "active")


# ---------------------------------------------------------------------------
# Isolated instances (copied SQLite, temporary FEA process)
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _copy_sqlite(src: Path, dst: Path) -> None:
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


@contextlib.contextmanager
def _isolated_fea(**overrides):
    config_path = Path(os.environ["FEA_CONFIG"])
    loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    source_db = Path(str(loaded.get("db_path") or os.environ.get("FEA_DB", "")))
    if not source_db.exists():
        raise unittest.SkipTest(f"isolated DB not found: {source_db}")

    tmp = tempfile.TemporaryDirectory(prefix="fea-e2e-")
    proc: subprocess.Popen | None = None
    log_file = None
    try:
        tmp_path = Path(tmp.name)
        db_path = tmp_path / "fea.db"
        _copy_sqlite(source_db, db_path)

        port = _free_port()
        conf = dict(loaded)
        conf["listen_addr"] = f"127.0.0.1:{port}"
        conf["db_path"] = str(db_path)
        conf.update(overrides)
        isolated_config = tmp_path / "config.yml"
        isolated_config.write_text(
            yaml.safe_dump(conf, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        os.chmod(isolated_config, 0o600)

        log_path = tmp_path / "server.log"
        log_file = log_path.open("wb")
        child_env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("FEA_")
        }
        child_env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "fea",
                "--config",
                str(isolated_config),
                "serve",
            ],
            cwd=str(REPO_ROOT),
            env=child_env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 15.0
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                r = httpx.get(f"{base_url}/api/v1/healthz", timeout=1.0)
                if r.status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        if not ready:
            log_file.flush()
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
            raise RuntimeError(f"isolated FEA failed to start:\n{tail}")
        yield base_url
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if log_file is not None:
            log_file.close()
        tmp.cleanup()


@unittest.skipUnless(
    ISOLATED_ENABLED,
    SKIP_ISOLATED_REASON,
)
class TestIsolatedRateLimitsAndModes(unittest.TestCase):
    def _admin_credentials(self) -> tuple[str, str]:
        return (
            os.environ.get("FEA_ADMIN_USERNAME", "admin"),
            os.environ["FEA_ADMIN_PASSWORD"],
        )

    def _fixture_token(self, name: str) -> str:
        tokens = json.loads(
            Path(os.environ["FEA_TOKENS_FILE"]).read_text(encoding="utf-8")
        )
        return tokens[name]["token"]

    def test_action_rate_limit_and_xff_ignored(self) -> None:
        token = self._fixture_token("readonly")
        with _isolated_fea(
            default_rate_limit=3,
            login_rate_limit=100,
            login_ip_rate_limit=1000,
        ) as base:
            with httpx.Client(base_url=base, timeout=20.0) as client:
                headers = {"Authorization": f"Bearer {token}"}
                for _ in range(3):
                    r = client.get("/api/v1/me", headers=headers)
                    self.assertEqual(r.status_code, 200, r.text)

                r = client.get("/api/v1/me", headers=headers)
                self.assertEqual(r.status_code, 429, r.text)
                self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")
                retry_after = int(r.headers.get("retry-after", "0"))
                self.assertGreaterEqual(retry_after, 1)

                r = client.get(
                    "/api/v1/me",
                    headers={
                        **headers,
                        "X-Forwarded-For": "203.0.113.9",
                    },
                )
                self.assertEqual(r.status_code, 429, r.text)

                username, password = self._admin_credentials()
                r = client.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": password},
                )
                self.assertEqual(r.status_code, 200, r.text)
                admin_jwt = r.json()["access_token"]
                r = client.get(
                    "/api/v1/audit",
                    headers={"Authorization": f"Bearer {admin_jwt}"},
                    params={"limit": 100},
                )
                self.assertEqual(r.status_code, 200, r.text)
                rows = r.json()["items"]
                self.assertTrue(
                    any(
                        row.get("path") == "/api/v1/me"
                        and row.get("status") == 429
                        and row.get("outcome") == "deny"
                        for row in rows
                    )
                )
                self.assertNotIn(token, r.text)

    def test_login_rate_limits_user_and_ip_and_xff_ignored(self) -> None:
        with _isolated_fea(
            login_rate_limit=2,
            login_ip_rate_limit=4,
            default_rate_limit=1000,
        ) as base:
            with httpx.Client(base_url=base, timeout=20.0) as client:
                run = secrets.token_hex(3)
                user_a = f"e2e-rl-{run}-a"
                user_b = f"e2e-rl-{run}-b"
                user_c = f"e2e-rl-{run}-c"
                wrong_password = "WrongPass-123!"

                for _ in range(2):
                    r = client.post(
                        "/api/v1/auth/login",
                        json={"username": user_a, "password": wrong_password},
                    )
                    self.assertEqual(r.status_code, 401, r.text)

                r = client.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": "203.0.113.10"},
                    json={"username": user_a, "password": wrong_password},
                )
                self.assertEqual(r.status_code, 429, r.text)
                self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")
                self.assertGreaterEqual(int(r.headers.get("retry-after", "0")), 1)
                self.assertNotIn(wrong_password, r.text)

                username, password = self._admin_credentials()
                r = client.post(
                    "/api/v1/auth/login",
                    json={"username": username, "password": password},
                )
                self.assertEqual(r.status_code, 200, r.text)
                admin_jwt = r.json()["access_token"]

                r = client.post(
                    "/api/v1/auth/login",
                    json={"username": user_b, "password": wrong_password},
                )
                self.assertEqual(r.status_code, 401, r.text)

                for extra_headers in ({}, {"X-Forwarded-For": "203.0.113.11"}):
                    r = client.post(
                        "/api/v1/auth/login",
                        headers=extra_headers,
                        json={"username": user_c, "password": wrong_password},
                    )
                    self.assertEqual(r.status_code, 429, r.text)
                    self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")
                    self.assertNotIn(wrong_password, r.text)

                r = client.get(
                    "/api/v1/audit",
                    headers={"Authorization": f"Bearer {admin_jwt}"},
                    params={"limit": 100},
                )
                self.assertEqual(r.status_code, 200, r.text)
                self.assertNotIn(wrong_password, r.text)
                rows = r.json()["items"]
                actor_a = f"fea_login:{user_a.lower()}"
                actor_c = f"fea_login:{user_c.lower()}"
                self.assertTrue(
                    any(
                        row.get("actor_id") == actor_a and row.get("status") == 401
                        for row in rows
                    )
                )
                self.assertTrue(
                    any(
                        row.get("actor_id") == actor_a and row.get("status") == 429
                        for row in rows
                    )
                )
                self.assertTrue(
                    any(
                        row.get("actor_id") == actor_c and row.get("status") == 429
                        for row in rows
                    )
                )
                login_rows = [
                    row
                    for row in rows
                    if row.get("actor_id") in {actor_a, actor_c}
                ]
                self.assertTrue(login_rows)
                self.assertTrue(
                    all(row.get("ip") == "127.0.0.1" for row in login_rows),
                    login_rows,
                )

    def test_forgejo_mode_api_and_web(self) -> None:
        full_token = self._fixture_token("full")
        control_token = self._fixture_token("control")

        with _isolated_fea(
            forgejo_mode="api",
            default_rate_limit=1000,
            login_rate_limit=100,
            login_ip_rate_limit=1000,
        ) as base:
            with httpx.Client(base_url=base, timeout=20.0) as client:
                full_headers = {"Authorization": f"Bearer {full_token}"}
                control_headers = {"Authorization": f"Bearer {control_token}"}

                self.assertEqual(
                    client.get("/api/v1/me", headers=full_headers).status_code, 200
                )
                r = client.get(
                    "/api/v1/repos/Acme/app/issues", headers=full_headers
                )
                self.assertEqual(r.status_code, 200, r.text)
                for path in (
                    "/api/v1/orgs/Acme/projects",
                    "/api/v1/orgs/Acme/projects/1",
                    "/api/v1/users/feabot/projects",
                ):
                    r = client.get(path, headers=full_headers)
                    self.assertEqual(r.status_code, 404, (path, r.text))
                r = client.get("/api/v1/forgejo-users", headers=control_headers)
                self.assertEqual(r.status_code, 200, r.text)
                r = client.post(
                    "/api/v1/forgejo-users",
                    headers=control_headers,
                    json={"cookie": "session=ignored"},
                )
                self.assertIn(r.status_code, (404, 405), r.text)
                r = client.post(
                    "/api/v1/forgejo-users/1/check",
                    headers=control_headers,
                )
                self.assertEqual(r.status_code, 404, r.text)

        with _isolated_fea(
            forgejo_mode="web",
            default_rate_limit=1000,
            login_rate_limit=100,
            login_ip_rate_limit=1000,
        ) as base:
            with httpx.Client(base_url=base, timeout=20.0) as client:
                full_headers = {"Authorization": f"Bearer {full_token}"}
                control_headers = {"Authorization": f"Bearer {control_token}"}

                self.assertEqual(
                    client.get("/api/v1/me", headers=full_headers).status_code, 200
                )
                for path in (
                    "/api/v1/repos/Acme/app/issues",
                    "/api/v1/repos/Acme/app/issues/1",
                    "/api/v1/repos/Acme/app/labels",
                    "/api/v1/repos/Acme/app/issues/1/comments",
                ):
                    r = client.get(path, headers=full_headers)
                    self.assertEqual(r.status_code, 404, (path, r.text))
                r = client.get(
                    "/api/v1/orgs/Acme/projects", headers=full_headers
                )
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(
                    [item["title"] for item in r.json()["items"]], ["Board"]
                )
                r = client.get(
                    "/api/v1/orgs/Acme/projects/1", headers=full_headers
                )
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["title"], "Board")
                r = client.get("/api/v1/forgejo-users", headers=control_headers)
                self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
