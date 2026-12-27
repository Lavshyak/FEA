from __future__ import annotations

import contextlib
import io
import json
import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from fea import __version__
from fea.app import create_app
from fea.claims import ACTION_KINDS
from fea.config import Settings, normalize_root_path
from fea.crypto import decrypt_json, generate_secret, hash_secret
from fea.db import Database, parse_iso
from fea.jwt_auth import issue_access_token
from fea.openapi import generate_openapi_document
from fea.passwords import hash_password
from tests.test_api import DEFAULT_CLAIMS, FEATestBase

REPO_ROOT = Path(__file__).resolve().parents[1]


class ControlTestBase(FEATestBase):
    def make_fea_user(
        self,
        username: str,
        password: str = "Password123!",
        *,
        role: str = "admin",
        status: str = "active",
        must_change_password: bool = False,
    ) -> dict:
        return self.db.create_fea_user(
            username=username,
            password_hash=hash_password(password),
            role=role,
            status=status,
            must_change_password=must_change_password,
        )

    def jwt_headers(self, user: dict) -> dict[str, str]:
        token, exp, jti, _csrf = issue_access_token(self.settings, user)
        from datetime import datetime, timezone

        from fea.db import iso

        self.db.create_fea_session(
            jti,
            int(user["id"]),
            iso(datetime.fromtimestamp(exp, tz=timezone.utc)),
        )
        return {"Authorization": f"Bearer {token}"}

    def login(self, client: TestClient, username: str, password: str):
        return client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
        )

    def create_db_token(
        self,
        *,
        kind: str = "action",
        name: str = "db-token",
        owner_user_id: int | None = None,
        forgejo_user_id: int | None = None,
        claims_yaml: str = DEFAULT_CLAIMS,
    ):
        claims = self._parse_claims(claims_yaml)
        row = self.db.create_token(
            kind=kind,
            name=name,
            description="",
            claims_yaml=claims.canonical_yaml(),
            owner="test",
            forgejo_user_id=forgejo_user_id if kind == "action" else None,
            owner_user_id=owner_user_id,
            expires_at=self._iso(claims),
        )
        secret = generate_secret()
        prefix = f"fea_{'act' if kind == 'action' else 'ctl'}_{row['id']}_"
        self.db.set_token_secret(int(row["id"]), prefix, hash_secret(secret))
        from fea.crypto import build_token

        token = build_token(kind, int(row["id"]), secret)
        return token, self.db.get_token(int(row["id"]))

    def _parse_claims(self, claims_yaml: str):
        from fea.claims import parse_claims

        return parse_claims(
            claims_yaml, default_forgejo_version=self.settings.forgejo_version
        )

    def _iso(self, claims):
        from fea.db import iso

        return iso(claims.expires_at)


class TestBootstrapAndAuth(ControlTestBase):
    def test_bootstrap_primary_admin_prints_password_once_and_forces_change(self):
        db_path = Path(self.tmp.name) / "bootstrap.db"
        settings = Settings(
            db_path=str(db_path),
            forgejo_base_url=self.settings.forgejo_base_url,
            forgejo_token="test-pat",
            encryption_key="ab" * 32,
            request_timeout=3.0,
            default_rate_limit=1000,
        )
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            app = create_app(settings)
        client = TestClient(app)
        try:
            output = captured.getvalue()
            match = re.search(
                r"username=(\S+) temporary_password=(\S+)", output
            )
            self.assertIsNotNone(match, output)
            username, password = match.groups()
            self.assertEqual(username, "admin")
            self.assertNotIn(password, output.replace(match.group(0), ""))

            # Password is printed once; a second app start does not reprint it.
            db = Database(str(db_path))
            admin = db.get_fea_user_by_username(username)
            self.assertIsNotNone(admin)
            self.assertNotEqual(admin["password_hash"], password)
            self.assertNotIn(password, admin["password_hash"])
            self.assertTrue(admin["password_hash"].startswith("$argon2"))
            self.assertEqual(admin["must_change_password"], 1)

            r = self.login(client, username, "wrong-password")
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["error"]["code"], "UNAUTHENTICATED")

            r = self.login(client, username, password)
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertTrue(data["fea_user"]["must_change_password"])
            self.assertEqual(data["fea_user"]["username"], username)
            set_cookie = r.headers.get("set-cookie", "")
            self.assertIn("fea_session=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=lax", set_cookie)
            self.assertNotIn(password, r.text)

            # Until the temporary password is changed, control API is closed.
            r = client.get("/api/v1/tokens")
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "PASSWORD_CHANGE_REQUIRED")

            # Cookie-authenticated POST requires CSRF.
            r = client.post(
                "/api/v1/auth/password",
                json={
                    "current_password": password,
                    "new_password": "NewPassword456!",
                },
            )
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

            csrf = data["csrf_token"]
            r = client.post(
                "/api/v1/auth/password",
                headers={"X-FEA-CSRF": csrf},
                json={
                    "current_password": password,
                    "new_password": "NewPassword456!",
                },
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertFalse(r.json()["fea_user"]["must_change_password"])

            # Password change revokes all existing sessions; sign in again.
            r = client.get("/api/v1/tokens")
            self.assertEqual(r.status_code, 401)

            # Old password no longer works, new one does.
            other = TestClient(app)
            try:
                self.assertEqual(
                    self.login(other, username, password).status_code, 401
                )
                r = self.login(other, username, "NewPassword456!")
                self.assertEqual(r.status_code, 200, r.text)
            finally:
                other.close()

            r = self.login(client, username, "NewPassword456!")
            self.assertEqual(r.status_code, 200, r.text)
            csrf = r.json()["csrf_token"]

            # Session cookie can refresh (with CSRF) and logout clears it.
            r = client.post(
                "/api/v1/auth/refresh", headers={"X-FEA-CSRF": csrf}
            )
            self.assertEqual(r.status_code, 200, r.text)
            new_csrf = r.json()["csrf_token"]
            self.assertEqual(new_csrf, csrf)
            set_cookie = r.headers.get_list("set-cookie")
            self.assertTrue(any("fea_session=" in item for item in set_cookie))
            self.assertFalse(any("fea_refresh=" in item for item in set_cookie))
            self.assertEqual(client.get("/api/v1/tokens").status_code, 200)
            r = client.post(
                "/api/v1/auth/logout", headers={"X-FEA-CSRF": new_csrf}
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(client.get("/api/v1/auth/session").status_code, 401)

            # Second startup keeps the existing admin and does not print again.
            captured2 = io.StringIO()
            with contextlib.redirect_stdout(captured2):
                app2 = create_app(settings)
            try:
                self.assertEqual(captured2.getvalue(), "")
                admin_again = app2.state.fea.db.get_fea_user_by_username("admin")
                self.assertEqual(admin_again["id"], admin["id"])
                self.assertEqual(app2.state.fea.db.count_fea_users(), 1)
            finally:
                app2.state.fea.api.close()
        finally:
            client.close()
            app.state.fea.api.close()

    def test_cookie_session_csrf_and_jwt_session_endpoints(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        client = TestClient(self.app)
        try:
            r = self.login(client, "ada", "AdminPass123!")
            self.assertEqual(r.status_code, 200, r.text)
            payload = r.json()
            csrf = payload["csrf_token"]

            r = client.get("/api/v1/auth/session")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["via"], "cookie")
            self.assertEqual(r.json()["fea_user"]["username"], "ada")
            self.assertEqual(r.json()["csrf_token"], csrf)
            self.assertNotIn("password_hash", r.text)

            # Cookie-authenticated writes need the CSRF header.
            body = {
                "kind": "control",
                "name": "ctl-by-cookie",
                "claims_yaml": DEFAULT_CLAIMS,
            }
            r = client.post("/api/v1/tokens", json=body)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
            r = client.post(
                "/api/v1/tokens",
                headers={"X-FEA-CSRF": "wrong"},
                json=body,
            )
            self.assertEqual(r.status_code, 403)
            r = client.post(
                "/api/v1/tokens", headers={"X-FEA-CSRF": csrf}, json=body
            )
            self.assertEqual(r.status_code, 201, r.text)
            self.assertTrue(r.json()["token"].startswith("fea_ctl_"))

            # JWT bearer works without a CSRF header.
            headers = self.jwt_headers(admin)
            r = client.get("/api/v1/tokens", headers=headers)
            self.assertEqual(r.status_code, 200)
            self.assertGreaterEqual(len(r.json()["items"]), 1)

            # A disabled FEA user's JWT stops working.
            self.db.update_fea_user(int(admin["id"]), status="disabled")
            self.assertEqual(
                client.get("/api/v1/tokens", headers=headers).status_code, 401
            )
        finally:
            client.close()

    def test_disabled_user_cannot_login(self):
        self.make_fea_user("blocked", "Password123!", role="user", status="disabled")
        client = TestClient(self.app)
        try:
            r = self.login(client, "blocked", "Password123!")
            self.assertEqual(r.status_code, 401)
        finally:
            client.close()


class TestSessionRevocation(ControlTestBase):
    def _bearer(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def _cookie(self, token: str) -> dict[str, str]:
        return {"Cookie": f"fea_session={token}"}

    def test_refresh_extends_single_session_cookie_and_keeps_csrf(self):
        self.make_fea_user("ada", "AdminPass123!")
        client = TestClient(self.app)
        other = TestClient(self.app)
        try:
            r = self.login(client, "ada", "AdminPass123!")
            self.assertEqual(r.status_code, 200, r.text)
            old_jwt = r.json()["access_token"]
            old_csrf = r.json()["csrf_token"]
            set_cookie = r.headers.get_list("set-cookie")
            session_cookies = [item for item in set_cookie if "fea_session=" in item]
            self.assertEqual(len(session_cookies), 1)
            self.assertIn("Max-Age=604800", session_cookies[0])
            self.assertFalse(any("fea_refresh=" in item for item in set_cookie))

            r = client.get("/api/v1/tokens", headers=self._bearer(old_jwt))
            self.assertEqual(r.status_code, 200)

            # Refresh extends the same server-side session and issues a new
            # JWT with the same jti/CSRF (safe for multiple tabs).
            r = client.post(
                "/api/v1/auth/refresh", headers=self._bearer(old_jwt)
            )
            self.assertEqual(r.status_code, 200, r.text)
            new_jwt = r.json()["access_token"]
            new_csrf = r.json()["csrf_token"]
            self.assertNotEqual(new_jwt, old_jwt)
            self.assertEqual(new_csrf, old_csrf)
            refreshed_cookies = r.headers.get_list("set-cookie")
            self.assertTrue(any("fea_session=" in item for item in refreshed_cookies))
            self.assertFalse(any("fea_refresh=" in item for item in refreshed_cookies))

            self.assertEqual(
                other.get("/api/v1/auth/session", headers=self._cookie(new_jwt)).status_code,
                200,
            )
            self.assertEqual(
                other.get("/api/v1/tokens", headers=self._bearer(new_jwt)).status_code,
                200,
            )
        finally:
            other.close()
            client.close()

    def test_logout_revokes_session(self):
        self.make_fea_user("ada", "AdminPass123!")
        client = TestClient(self.app)
        other = TestClient(self.app)
        try:
            r = self.login(client, "ada", "AdminPass123!")
            self.assertEqual(r.status_code, 200, r.text)
            jwt = r.json()["access_token"]
            csrf = r.json()["csrf_token"]

            r = client.post(
                "/api/v1/auth/logout", headers={"X-FEA-CSRF": csrf}
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIsNone(client.cookies.get("fea_session"))

            self.assertEqual(
                other.get(
                    "/api/v1/auth/session", headers=self._cookie(jwt)
                ).status_code,
                401,
            )
            self.assertEqual(
                other.get("/api/v1/tokens", headers=self._bearer(jwt)).status_code,
                401,
            )
        finally:
            other.close()
            client.close()

    def test_password_change_revokes_all_sessions(self):
        self.make_fea_user("ada", "AdminPass123!")
        c1 = TestClient(self.app)
        c2 = TestClient(self.app)
        other = TestClient(self.app)
        try:
            r1 = self.login(c1, "ada", "AdminPass123!")
            r2 = self.login(c2, "ada", "AdminPass123!")
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(r2.status_code, 200, r2.text)
            jwt1 = r1.json()["access_token"]
            jwt2 = r2.json()["access_token"]
            csrf1 = r1.json()["csrf_token"]

            r = c1.post(
                "/api/v1/auth/password",
                headers={"X-FEA-CSRF": csrf1},
                json={
                    "current_password": "AdminPass123!",
                    "new_password": "NewPassword456!",
                },
            )
            self.assertEqual(r.status_code, 200, r.text)

            for jwt in (jwt1, jwt2):
                self.assertEqual(
                    other.get(
                        "/api/v1/auth/session", headers=self._bearer(jwt)
                    ).status_code,
                    401,
                )
                self.assertEqual(
                    other.get(
                        "/api/v1/auth/session", headers=self._cookie(jwt)
                    ).status_code,
                    401,
                )

            r = self.login(other, "ada", "NewPassword456!")
            self.assertEqual(r.status_code, 200, r.text)
        finally:
            other.close()
            c2.close()
            c1.close()

    def test_admin_reset_role_and_disable_revoke_user_sessions(self):
        admin = self.make_fea_user("ada", "AdminPass123!", role="admin")
        bob = self.make_fea_user("bob", "Password123!", role="user")
        admin_headers = self.jwt_headers(admin)
        bob_client = TestClient(self.app)
        other = TestClient(self.app)
        try:
            r = self.login(bob_client, "bob", "Password123!")
            self.assertEqual(r.status_code, 200, r.text)
            bob_jwt = r.json()["access_token"]
            self.assertEqual(
                other.get("/api/v1/tokens", headers=self._bearer(bob_jwt)).status_code,
                200,
            )

            r = self.client.post(
                f"/api/v1/fea-users/{bob['id']}/reset-password",
                headers=admin_headers,
            )
            self.assertEqual(r.status_code, 200, r.text)
            temp_password = r.json()["temporary_password"]
            self.assertEqual(
                other.get("/api/v1/tokens", headers=self._bearer(bob_jwt)).status_code,
                401,
            )

            # New login after reset, then role change revokes that session too.
            r = self.login(bob_client, "bob", temp_password)
            self.assertEqual(r.status_code, 200, r.text)
            bob_jwt2 = r.json()["access_token"]
            self.assertEqual(
                other.get(
                    "/api/v1/auth/session", headers=self._bearer(bob_jwt2)
                ).status_code,
                200,
            )
            r = self.client.patch(
                f"/api/v1/fea-users/{bob['id']}",
                headers=admin_headers,
                json={"role": "admin"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(
                other.get(
                    "/api/v1/auth/session", headers=self._bearer(bob_jwt2)
                ).status_code,
                401,
            )

            r = self.login(bob_client, "bob", temp_password)
            self.assertEqual(r.status_code, 200, r.text)
            bob_jwt3 = r.json()["access_token"]
            r = self.client.patch(
                f"/api/v1/fea-users/{bob['id']}",
                headers=admin_headers,
                json={"status": "disabled"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(
                other.get(
                    "/api/v1/auth/session", headers=self._bearer(bob_jwt3)
                ).status_code,
                401,
            )
        finally:
            other.close()
            bob_client.close()


class TestConcurrentAdminUpdates(ControlTestBase):
    def _two_active_admins(self):
        bootstrap = self.db.get_fea_user_by_username("admin")
        if bootstrap is not None:
            self.db.update_fea_user(int(bootstrap["id"]), status="disabled")
        a = self.make_fea_user("ada", "AdminPass123!", role="admin")
        b = self.make_fea_user("bob", "Password123!", role="admin")
        return a, b

    def test_concurrent_db_updates_keep_one_active_admin(self):
        a, b = self._two_active_admins()
        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def worker(target_id: int) -> None:
            barrier.wait(timeout=5)
            outcome, _ = self.db.update_fea_user_protecting_admins(
                target_id, role="user"
            )
            outcomes.append(outcome)

        threads = [
            threading.Thread(target=worker, args=(int(a["id"]),)),
            threading.Thread(target=worker, args=(int(b["id"]),)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(sorted(outcomes), ["conflict", "updated"])
        self.assertEqual(self.db.count_active_admins(), 1)

    def test_concurrent_http_demotions_keep_one_active_admin(self):
        a, b = self._two_active_admins()
        headers_a = self.jwt_headers(a)
        headers_b = self.jwt_headers(b)
        barrier = threading.Barrier(2)
        results: dict[str, int] = {}

        def worker(name: str, target_id: int, headers: dict[str, str]) -> None:
            client = TestClient(self.app)
            try:
                barrier.wait(timeout=5)
                r = client.patch(
                    f"/api/v1/fea-users/{target_id}",
                    headers=headers,
                    json={"role": "user"},
                )
                results[name] = r.status_code
            finally:
                client.close()

        t1 = threading.Thread(
            target=worker, args=("a", int(b["id"]), headers_a)
        )
        t2 = threading.Thread(
            target=worker, args=("b", int(a["id"]), headers_b)
        )
        for thread in (t1, t2):
            thread.start()
        for thread in (t1, t2):
            thread.join(timeout=10)

        self.assertEqual(self.db.count_active_admins(), 1)
        self.assertIn(200, results.values())
        self.assertTrue(
            any(code in (401, 409) for code in results.values()), results
        )


class TestControlUsersAndForgejoUsers(ControlTestBase):
    def test_fea_users_admin_crud_and_guards(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)
        # Disable the bootstrap admin so ada is the only active admin.
        bootstrap = self.db.get_fea_user_by_username("admin")
        if bootstrap is not None:
            self.db.update_fea_user(int(bootstrap["id"]), status="disabled")

        r = self.client.get("/api/v1/fea-users", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        usernames = [item["username"] for item in r.json()["items"]]
        self.assertIn("ada", usernames)
        self.assertNotIn("password_hash", r.text)

        r = self.client.post(
            "/api/v1/fea-users",
            headers=headers,
            json={"username": "bob", "role": "user"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        self.assertEqual(created["username"], "bob")
        self.assertTrue(created["temporary_password"])
        self.assertTrue(created["must_change_password"])
        self.assertNotIn("password_hash", r.text)

        # Duplicate username (case-insensitive) is a conflict.
        r = self.client.post(
            "/api/v1/fea-users",
            headers=headers,
            json={"username": "BOB", "role": "user"},
        )
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["error"]["code"], "CONFLICT")

        bob_id = int(created["id"])
        # Cannot demote/disable the last active admin.
        r = self.client.patch(
            f"/api/v1/fea-users/{admin['id']}",
            headers=headers,
            json={"role": "user"},
        )
        self.assertEqual(r.status_code, 409)
        r = self.client.patch(
            f"/api/v1/fea-users/{admin['id']}",
            headers=headers,
            json={"status": "disabled"},
        )
        self.assertEqual(r.status_code, 409)

        # Promote Bob; now demoting Bob back is allowed because Ada remains.
        r = self.client.patch(
            f"/api/v1/fea-users/{bob_id}",
            headers=headers,
            json={"role": "admin", "status": "active"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["role"], "admin")
        r = self.client.patch(
            f"/api/v1/fea-users/{bob_id}",
            headers=headers,
            json={"role": "user"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["role"], "user")

        r = self.client.post(
            f"/api/v1/fea-users/{bob_id}/reset-password", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["temporary_password"])
        self.assertTrue(r.json()["must_change_password"])

        # Non-admin users cannot administer FEA users.
        bob = self.db.get_fea_user(bob_id)
        assert bob is not None
        bob_headers = self.jwt_headers(bob)
        self.assertEqual(
            self.client.get("/api/v1/fea-users", headers=bob_headers).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/fea-users",
                headers=bob_headers,
                json={"username": "carol", "role": "user"},
            ).status_code,
            403,
        )

    def test_forgejo_users_cookie_flow_hides_secrets(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)

        r = self.client.post(
            "/api/v1/forgejo-users",
            headers=headers,
            json={"cookie": "session=valid-session"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["username"], "bot")
        self.assertEqual(data["status"], "active")
        for forbidden in ("cookie", "session_ciphertext", "valid-session"):
            self.assertNotIn(forbidden, r.text)
        stored = self.db.get_forgejo_user(int(data["id"]))
        self.assertNotIn("valid-session", stored["session_ciphertext"])
        cookies = decrypt_json(
            self.settings.cookie_key_bytes(), stored["session_ciphertext"]
        )
        self.assertEqual(cookies.get("session"), "valid-session")

        r = self.client.get("/api/v1/forgejo-users", headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertIn(data["id"], [u["id"] for u in r.json()["items"]])
        self.assertNotIn("session_ciphertext", r.text)
        self.assertNotIn("valid-session", r.text)

        r = self.client.get(f"/api/v1/forgejo-users/{data['id']}", headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["username"], "bot")

        # Reject a bad cookie without overwriting the existing session.
        r = self.client.post(
            f"/api/v1/forgejo-users/{data['id']}/cookie",
            headers=headers,
            json={"cookie": "session=wrong"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.db.get_forgejo_user(int(data["id"]))["status"], "active")

        r = self.client.post(
            f"/api/v1/forgejo-users/{data['id']}/cookie",
            headers=headers,
            json={"cookie": "session=valid-session"},
        )
        self.assertEqual(r.status_code, 200, r.text)

        r = self.client.post(
            f"/api/v1/forgejo-users/{data['id']}/check", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)

        self.mock.session_valid = False
        try:
            r = self.client.post(
                f"/api/v1/forgejo-users/{data['id']}/check", headers=headers
            )
            self.assertEqual(r.status_code, 503)
            self.assertEqual(r.json()["error"]["code"], "UPSTREAM_SESSION_EXPIRED")
        finally:
            self.mock.session_valid = True

        # A regular FEA user can list and manage Forgejo users too.
        bob = self.make_fea_user("bob", role="user")
        bob_headers = self.jwt_headers(bob)
        r = self.client.get("/api/v1/forgejo-users", headers=bob_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(data["id"], [u["id"] for u in r.json()["items"]])
        self.assertNotIn("session_ciphertext", r.text)
        self.assertNotIn("valid-session", r.text)

        r = self.client.get(
            f"/api/v1/forgejo-users/{data['id']}", headers=bob_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(
            "/api/v1/forgejo-users",
            headers=bob_headers,
            json={"cookie": "session=valid-session"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        bob_fj_id = int(r.json()["id"])
        r = self.client.post(
            f"/api/v1/forgejo-users/{bob_fj_id}/cookie",
            headers=bob_headers,
            json={"cookie": "session=valid-session"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(
            f"/api/v1/forgejo-users/{bob_fj_id}/check", headers=bob_headers
        )
        self.assertEqual(r.status_code, 200, r.text)


class TestControlTokens(ControlTestBase):
    def test_token_lifecycle_validation_and_plane_separation(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)

        # Validate YAML claims (no persistence, canonical sparse output).
        r = self.client.post(
            "/api/v1/tokens/validate",
            headers=headers,
            json={
                "claims_yaml": (
                    "expiresAt: 2099-03-01T03:00:00.0000000+03:00\n"
                    "forgejoAPIVersion: \"17.0.4\"\n"
                    "issue.read: r\n"
                    "issue.delete: x\n"
                    "projects: [\"Acme/Board\"]\n"
                )
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["claims"]["expiresAt"], "2099-03-01T00:00:00Z")
        self.assertNotIn("issue.delete", r.json()["claims"])
        self.assertEqual(r.json()["claims"]["projects"], ["Acme/Board"])

        r = self.client.post(
            "/api/v1/tokens/validate",
            headers=headers,
            json={"claims_yaml": "expiresAt: 2099-01-01T00:00:00Z\nno.such: r\n"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("line 2", r.json()["error"]["message"])

        # Бессмысленные для категории claim значения нормализуются.
        r = self.client.post(
            "/api/v1/tokens/validate",
            headers=headers,
            json={
                "claims_yaml": (
                    "expiresAt: 2099-03-01T03:00:00.0000000+03:00\n"
                    "issue.read: w\n"
                    "issue.comment.read: rw\n"
                    "issue.create: rw\n"
                    "issue.delete: r\n"
                    "issue.update: rw\n"
                )
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        claims = r.json()["claims"]
        self.assertNotIn("issue.read", claims)
        self.assertEqual(claims["issue.comment.read"], "r")
        self.assertEqual(claims["issue.create"], "w")
        self.assertNotIn("issue.delete", claims)
        self.assertEqual(claims["issue.update"], "w")

        # Create an action token; secret is shown once.
        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "action",
                "name": "agent",
                "description": "issues agent",
                "forgejo_user_id": self.fj_user["id"],
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        action_token = created["token"]
        token_id = int(created["id"])
        self.assertTrue(action_token.startswith(f"fea_act_{token_id}_"))
        self.assertNotIn("token_hash", r.text)
        self.assertEqual(created["owner_username"], "ada")
        self.assertEqual(created["forgejo_username"], "bot")

        r = self.client.get(f"/api/v1/tokens/{token_id}", headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("token_hash", r.text)
        self.assertNotIn(action_token, r.text)
        r = self.client.get("/api/v1/tokens", headers=headers)
        self.assertNotIn(action_token, r.text)
        self.assertEqual(
            self.db.get_token(token_id)["token_hash"],
            hash_secret(action_token.split("_", 4)[-1]),
        )

        # Action token is rejected by control API; control token by action API.
        action_headers = {"Authorization": f"Bearer {action_token}"}
        r = self.client.get("/api/v1/tokens", headers=action_headers)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
        self.assertEqual(
            self.client.get("/api/v1/me", headers=action_headers).status_code, 200
        )

        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "control",
                "name": "ctl",
                "claims": {
                    "expiresAt": "2099-01-01T00:00:00Z",
                    "forgejoAPIVersion": "17.0.4",
                    "issue.read": "r",
                },
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        control_token = r.json()["token"]
        self.assertTrue(control_token.startswith("fea_ctl_"))
        ctl_headers = {"Authorization": f"Bearer {control_token}"}
        self.assertEqual(
            self.client.get("/api/v1/tokens", headers=ctl_headers).status_code, 200
        )
        r = self.client.get("/api/v1/me", headers=ctl_headers)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
        r = self.client.post("/api/v1/auth/refresh", headers=ctl_headers)
        self.assertEqual(r.status_code, 403)

        # Action token requires a Forgejo user; control token forbids it.
        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "action",
                "name": "missing-fj",
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 400)
        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "control",
                "name": "bad-ctl",
                "forgejo_user_id": self.fj_user["id"],
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 400)

        # Update claims via JSON claims object.
        new_yaml = (
            "expiresAt: 2099-06-01T00:00:00Z\n"
            "issue.read: r\n"
            "projects: [\"Acme/Board\"]\n"
        )
        r = self.client.patch(
            f"/api/v1/tokens/{token_id}",
            headers=headers,
            json={"name": "agent2", "claims_yaml": new_yaml},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name"], "agent2")
        self.assertEqual(r.json()["expires_at"], "2099-06-01T00:00:00Z")
        self.assertEqual(r.json()["claims"]["issue.read"], "r")
        self.assertNotIn("issue.create", r.json()["claims"])

        # Reissue invalidates the old secret immediately.
        r = self.client.post(
            f"/api/v1/tokens/{token_id}/reissue", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        reissued = r.json()["token"]
        self.assertNotEqual(reissued, action_token)
        self.assertEqual(
            self.client.get("/api/v1/me", headers=action_headers).status_code, 401
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {reissued}"}
            ).status_code,
            200,
        )

        # Revoke is idempotent and invalidates the current secret.
        r = self.client.delete(f"/api/v1/tokens/{token_id}", headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["revoked"])
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {reissued}"}
            ).status_code,
            401,
        )
        r = self.client.delete(f"/api/v1/tokens/{token_id}", headers=headers)
        self.assertFalse(r.json()["revoked"])

        # Revoked tokens remain editable.
        r = self.client.patch(
            f"/api/v1/tokens/{token_id}",
            headers=headers,
            json={"name": "revoked-but-editable"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name"], "revoked-but-editable")
        self.assertEqual(r.json()["status"], "revoked")

        # Revoked tokens can be reissued; the old secret stays invalid and the
        # token becomes active again while keeping claims/expiry.
        old_expiry = r.json()["expires_at"]
        r = self.client.post(
            f"/api/v1/tokens/{token_id}/reissue", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        revived = r.json()["token"]
        self.assertEqual(r.json()["expires_at"], old_expiry)
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {reissued}"}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {revived}"}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/tokens/{token_id}", headers=headers).json()["status"],
            "active",
        )

        # Reissue with ttl_minutes sets expiresAt = now + X minutes and revives
        # revoked tokens; both DB expiry and claims YAML are updated.
        self.assertEqual(
            self.client.delete(f"/api/v1/tokens/{token_id}", headers=headers).status_code,
            200,
        )
        before = datetime.now(timezone.utc)
        r = self.client.post(
            f"/api/v1/tokens/{token_id}/reissue",
            headers=headers,
            json={"ttl_minutes": 15},
        )
        self.assertEqual(r.status_code, 200, r.text)
        ttl_secret = r.json()["token"]
        expires = datetime.fromisoformat(r.json()["expires_at"].replace("Z", "+00:00"))
        self.assertGreaterEqual(expires, before + timedelta(minutes=15) - timedelta(seconds=2))
        self.assertLessEqual(expires, before + timedelta(minutes=15) + timedelta(seconds=30))
        row = self.db.get_token(token_id)
        self.assertIsNotNone(row)
        self.assertIsNone(row["revoked_at"])
        self.assertEqual(parse_iso(row["expires_at"]), expires)
        self.assertIn(
            expires.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
            row["claims_yaml"],
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {revived}"}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {ttl_secret}"}
            ).status_code,
            200,
        )

        # Permanent delete removes the row and invalidates the active secret.
        r = self.client.post(f"/api/v1/tokens/{token_id}/delete", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        self.assertIsNone(self.db.get_token(token_id))
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {ttl_secret}"}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/tokens/{token_id}", headers=headers).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/tokens/{token_id}/delete", headers=headers
            ).status_code,
            404,
        )

        r = self.client.get("/api/v1/tokens/999999", headers=headers)
        self.assertEqual(r.status_code, 404)

    def test_regular_user_can_create_action_tokens(self):
        bob = self.make_fea_user("bob", "Password123!", role="user")
        headers = self.jwt_headers(bob)

        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "action",
                "name": "bob-agent",
                "forgejo_user_id": self.fj_user["id"],
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        self.assertTrue(created["token"].startswith(f"fea_act_{created['id']}_"))
        self.assertEqual(created["owner_user_id"], bob["id"])
        self.assertEqual(created["owner_username"], "bob")
        self.assertEqual(created["forgejo_user_id"], self.fj_user["id"])

        action_headers = {"Authorization": f"Bearer {created['token']}"}
        self.assertEqual(
            self.client.get("/api/v1/me", headers=action_headers).status_code, 200
        )
        r = self.client.get("/api/v1/tokens", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([t["id"] for t in r.json()["items"]], [created["id"]])

        # Regular users still cannot create control tokens or edit claims.
        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "control",
                "name": "user-cannot-create-control",
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 403)
        r = self.client.patch(
            f"/api/v1/tokens/{created['id']}",
            headers=headers,
            json={"claims_yaml": DEFAULT_CLAIMS},
        )
        self.assertEqual(r.status_code, 403)

    def test_bare_resource_claims_are_rejected(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)
        bad_claims = (
            "expiresAt: 2099-01-01T00:00:00Z\nrepos: [\"app\"]\nissue.read: r\n",
            "expiresAt: 2099-01-01T00:00:00Z\nprojects: [\"Board\"]\nproject.read: r\n",
            "expiresAt: 2099-01-01T00:00:00Z\nprojects: [\"1\"]\nproject.read: r\n",
        )
        for claims_yaml in bad_claims:
            with self.subTest(claims_yaml=claims_yaml):
                r = self.client.post(
                    "/api/v1/tokens/validate",
                    headers=headers,
                    json={"claims_yaml": claims_yaml},
                )
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")
                r = self.client.post(
                    "/api/v1/tokens",
                    headers=headers,
                    json={
                        "kind": "control",
                        "name": "bad-scope",
                        "claims_yaml": claims_yaml,
                    },
                )
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

    def test_regular_user_sees_and_manages_only_own_tokens(self):
        admin = self.make_fea_user("ada", "AdminPass123!", role="admin")
        bob = self.make_fea_user("bob", "Password123!", role="user")
        admin_headers = self.jwt_headers(admin)
        bob_headers = self.jwt_headers(bob)

        # Admin creates an action token owned by the admin and Bob's own token.
        r = self.client.post(
            "/api/v1/tokens",
            headers=admin_headers,
            json={
                "kind": "action",
                "name": "admin-agent",
                "forgejo_user_id": self.fj_user["id"],
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        admin_token_id = int(r.json()["id"])
        bob_secret, bob_token = self.create_db_token(
            name="bob-agent",
            owner_user_id=int(bob["id"]),
            forgejo_user_id=int(self.fj_user["id"]),
        )

        r = self.client.get("/api/v1/tokens", headers=bob_headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([t["id"] for t in r.json()["items"]], [bob_token["id"]])
        self.assertNotIn("admin-agent", r.text)

        # Foreign token is hidden (404).
        r = self.client.get(f"/api/v1/tokens/{admin_token_id}", headers=bob_headers)
        self.assertEqual(r.status_code, 404)

        # Bob may rename/describe own token, but only admin changes claims.
        r = self.client.patch(
            f"/api/v1/tokens/{bob_token['id']}",
            headers=bob_headers,
            json={"name": "bob-agent-2", "description": "mine"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name"], "bob-agent-2")
        r = self.client.patch(
            f"/api/v1/tokens/{bob_token['id']}",
            headers=bob_headers,
            json={"claims_yaml": DEFAULT_CLAIMS},
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
        r = self.client.post(
            "/api/v1/tokens",
            headers=bob_headers,
            json={
                "kind": "control",
                "name": "nope",
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 403)

        # Reissue and revoke own tokens are allowed.
        r = self.client.post(
            f"/api/v1/tokens/{bob_token['id']}/reissue", headers=bob_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        new_secret = r.json()["token"]
        self.assertNotEqual(new_secret, bob_secret)
        r = self.client.delete(
            f"/api/v1/tokens/{bob_token['id']}", headers=bob_headers
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["revoked"])

        # Admin sees all tokens and can manage Bob's token.
        r = self.client.get("/api/v1/tokens", headers=admin_headers)
        ids = [t["id"] for t in r.json()["items"]]
        self.assertIn(admin_token_id, ids)
        self.assertIn(bob_token["id"], ids)
        r = self.client.patch(
            f"/api/v1/tokens/{bob_token['id']}",
            headers=admin_headers,
            json={"claims_yaml": DEFAULT_CLAIMS},
        )
        self.assertEqual(r.status_code, 200)

    def test_audit_admin_only_and_without_secrets(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        bob = self.make_fea_user("bob", "Password123!", role="user")
        headers = self.jwt_headers(admin)

        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "control",
                "name": "audited",
                "claims_yaml": DEFAULT_CLAIMS,
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        secret = r.json()["token"]
        cookie_client = TestClient(self.app)
        try:
            r = self.login(cookie_client, "ada", "AdminPass123!")
            self.assertEqual(r.status_code, 200)
            jwt_token = r.json()["access_token"]
        finally:
            cookie_client.close()

        r = self.client.get("/api/v1/audit", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertTrue(items)
        dump = json.dumps(items, ensure_ascii=False)
        for secret_value in (secret, jwt_token, "AdminPass123!", "Password123!"):
            self.assertNotIn(secret_value, dump)
        self.assertNotIn("fea_session", dump)
        self.assertIn("/api/v1/tokens", {item["path"] for item in items})

        bob_headers = self.jwt_headers(bob)
        self.assertEqual(
            self.client.get("/api/v1/audit", headers=bob_headers).status_code, 403
        )


class TestUserLevelProjects(ControlTestBase):
    def setUp(self):
        super().setUp()
        self.mock.add_repo("alice", "notes")
        self.mock.add_project("alice", 2, "AliceBoard", [(1, "Todo"), (2, "Done")])

    def test_user_projects_list_board_bind_move_remove(self):
        r = self.client.get("/api/v1/users/alice/projects", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertEqual(
            items,
            [
                {
                    "id": 2,
                    "owner": "alice",
                    "title": "AliceBoard",
                    "state": "open",
                    "url": "/alice/-/projects/2",
                }
            ],
        )

        r = self.client.get("/api/v1/users/alice/projects/2", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        board = r.json()
        self.assertEqual(board["owner"], "alice")
        self.assertEqual(board["title"], "AliceBoard")
        self.assertEqual([c["title"] for c in board["columns"]], ["Todo", "Done"])

        # Existing organization routes still work and stay isolated.
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p["owner"] for p in r.json()["items"]], ["Acme"])
        r = self.client.get("/api/v1/users/alice/projects/1", headers=self.auth)
        self.assertEqual(r.status_code, 404)

        # Create an issue in Alice's repository and bind it to her project.
        r = self.client.post(
            "/api/v1/repos/alice/notes/issues",
            headers=self.auth,
            json={"title": "Alice issue"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["index"], 1)

        r = self.client.post(
            "/api/v1/users/alice/projects/2/issues",
            headers=self.auth,
            json={"repo": "notes", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 200, r.text)
        card = r.json()
        self.assertEqual(card["project_id"], 2)
        self.assertEqual(card["repo"], "alice/notes")
        self.assertEqual(card["column_title"], "Todo")
        self.assertEqual(
            self.mock.last_bind_form, {"id": ["2"], "issue_ids": ["1000"]}
        )
        self.assertIn("/alice/notes/issues/projects", self.mock.web_paths)
        self.assertIn("/alice/-/projects", self.mock.web_paths)
        self.assertIn("/alice/-/projects/2", self.mock.web_paths)
        self.assertTrue(
            self.mock.last_bind_headers.get("origin", "").startswith("http://127.0.0.1:")
        )

        r = self.client.get(
            "/api/v1/users/alice/projects/2/issues",
            headers=self.auth,
            params={"repo": "notes"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["items"]), 1)
        self.assertEqual(r.json()["owner"], "alice")

        # Move card to the second column.
        r = self.client.post(
            "/api/v1/users/alice/projects/2/issues/1/move",
            headers=self.auth,
            json={"repo": "alice/notes", "column_id": 2},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_title"], "Done")

        # Adding with column_id moves immediately.
        r = self.client.delete(
            "/api/v1/users/alice/projects/2/issues/1",
            headers=self.auth,
            params={"repo": "notes"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])
        self.assertEqual(
            self.mock.last_bind_form, {"id": ["0"], "issue_ids": ["1000"]}
        )
        r = self.client.post(
            "/api/v1/users/alice/projects/2/issues",
            headers=self.auth,
            json={"repo": "notes", "issue_index": 1, "column_id": 2},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_title"], "Done")

    def test_user_project_rejects_repo_of_another_owner_and_checks_scope(self):
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": "Acme issue"},
        )
        self.assertEqual(r.status_code, 201)
        r = self.client.post(
            "/api/v1/users/alice/projects/2/issues",
            headers=self.auth,
            json={"repo": "Acme/app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        # A project scope for alice grants access; another owner's scope is denied.
        allowed_yaml = """
expiresAt: 2099-01-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
projects: ["alice/AliceBoard"]
project.read: r
"""
        allowed, _ = self.create_token(allowed_yaml, name="alice-scope")
        allowed_headers = {"Authorization": f"Bearer {allowed}"}
        self.assertEqual(
            self.client.get(
                "/api/v1/users/alice/projects/2", headers=allowed_headers
            ).status_code,
            200,
        )

        denied_yaml = """
expiresAt: 2099-01-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
projects: ["Other/2"]
project.read: r
"""
        denied, _ = self.create_token(denied_yaml, name="other-scope")
        denied_headers = {"Authorization": f"Bearer {denied}"}
        r = self.client.get(
            "/api/v1/users/alice/projects/2", headers=denied_headers
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")


class TestRootPath(unittest.TestCase):
    def test_normalize_root_path(self):
        self.assertEqual(normalize_root_path(""), "")
        self.assertEqual(normalize_root_path("/"), "")
        self.assertEqual(normalize_root_path("fea/"), "/fea")
        self.assertEqual(normalize_root_path("/a/b/"), "/a/b")
        for bad in ("/a b", "/a//b", "/a?x=1", "/a/../b", "/a|b", "/a#b"):
            with self.assertRaises(ValueError, msg=bad):
                normalize_root_path(bad)

    def test_app_serves_under_root_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(
                db_path=str(Path(tmp) / "root.db"),
                forgejo_base_url="http://127.0.0.1:1",
                forgejo_token="test-pat",
                encryption_key="ab" * 32,
                request_timeout=3.0,
                default_rate_limit=1000,
                root_path="/fea",
            )
            with contextlib.redirect_stdout(io.StringIO()):
                app = create_app(settings)
            client = TestClient(app)
            try:
                for path in ("/fea/", "/fea"):
                    r = client.get(path)
                    self.assertEqual(r.status_code, 200, path)
                    self.assertIn("/fea/static/app.js", r.text)
                    self.assertIn("/fea/static/app.css", r.text)
                    self.assertIn('content="/fea"', r.text)
                    self.assertNotIn("__FEA_ROOT__", r.text)

                r = client.get("/fea/static/app.js")
                self.assertEqual(r.status_code, 200)
                self.assertIn("FEA_ROOT_PATH", r.text)

                self.assertEqual(client.get("/fea/api/v1/healthz").status_code, 200)
                # Без префикса тоже работает (например, healthcheck/прокси со strip).
                self.assertEqual(client.get("/api/v1/healthz").status_code, 200)

                docs = client.get("/fea/api/v1/docs")
                self.assertEqual(docs.status_code, 200)
                self.assertIn("/fea/api/v1/openapi.json", docs.text)

                schema = client.get("/fea/api/v1/openapi.json")
                self.assertEqual(schema.status_code, 200)
                self.assertEqual(schema.json()["servers"][0]["url"], "/fea")

                user = app.state.fea.db.create_fea_user(
                    username="rootadmin",
                    password_hash=hash_password("Password123!"),
                    role="admin",
                    must_change_password=False,
                )
                self.assertEqual(user["username"], "rootadmin")
                login = client.post(
                    "/fea/api/v1/auth/login",
                    json={"username": "rootadmin", "password": "Password123!"},
                )
                self.assertEqual(login.status_code, 200, login.text)
                self.assertIn("Path=/fea", login.headers.get("set-cookie", ""))
            finally:
                client.close()
                app.state.fea.api.close()


class TestWebUIAndOpenAPI(ControlTestBase):
    def test_static_ui_assets_served(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        html = r.text
        self.assertIn('/static/app.js', html)
        self.assertIn('/static/app.css', html)
        self.assertIn("Пользователи FEA", html)
        self.assertIn("Пользователь Forgejo", html)
        self.assertIn(f'id="app-version"', html)
        self.assertIn(f">v{__version__}<", html)
        self.assertNotIn("__FEA_VERSION__", html)
        app_view = html[html.index('id="app-view"'):]
        self.assertIn(f">v{__version__}<", app_view)
        self.assertNotIn("__FEA_CLAIM_KINDS__", html)
        self.assertIn('<script id="claim-kinds" type="application/json">', html)
        kinds_match = re.search(
            r'<script id="claim-kinds" type="application/json">(.*?)</script>',
            html,
            re.S,
        )
        self.assertIsNotNone(kinds_match)
        kinds = json.loads(kinds_match.group(1))
        self.assertEqual(kinds["issue.read"], "read")
        self.assertEqual(kinds["issue.create"], "write")
        self.assertEqual(kinds["issue.update"], "write")
        self.assertEqual(kinds["project.issue.list"], "read")
        self.assertEqual(list(kinds), list(ACTION_KINDS))
        self.assertIn("X-FEA-CSRF", self.client.get("/static/app.js").text)
        js = self.client.get("/static/app.js")
        self.assertEqual(js.status_code, 200)
        css = self.client.get("/static/app.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("--red", css.text)

    def test_openapi_artifact_is_committed_and_current(self):
        artifact = REPO_ROOT / "docs" / "openapi.json"
        self.assertTrue(artifact.exists(), "docs/openapi.json must be generated")
        stored = json.loads(artifact.read_text(encoding="utf-8"))
        generated = generate_openapi_document()
        self.assertEqual(stored, generated)

        r = self.client.get("/api/v1/openapi.json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), stored)

        paths = stored["paths"]
        schemes = stored["components"]["securitySchemes"]
        for name in ("ActionToken", "ControlToken", "FeaJWT", "CookieSession"):
            self.assertIn(name, schemes)
        # Auth and control API are documented.
        self.assertIn("/api/v1/auth/login", paths)
        self.assertIsNone(paths["/api/v1/auth/login"]["post"].get("security"))
        self.assertIn("/api/v1/fea-users", paths)
        self.assertIn("/api/v1/forgejo-users", paths)
        self.assertIn("/api/v1/tokens", paths)
        self.assertIn("/api/v1/audit", paths)
        control_security = paths["/api/v1/tokens"]["get"]["security"]
        self.assertIn({"ControlToken": []}, control_security)
        self.assertIn({"FeaJWT": []}, control_security)
        self.assertIn({"CookieSession": []}, control_security)
        # User-level projects are documented with action-token auth.
        for path in (
            "/api/v1/users/{username}/projects",
            "/api/v1/users/{username}/projects/{project_id}",
            "/api/v1/users/{username}/projects/{project_id}/issues",
            "/api/v1/users/{username}/projects/{project_id}/issues/{issue_index}",
            "/api/v1/users/{username}/projects/{project_id}/issues/{issue_index}/move",
        ):
            self.assertIn(path, paths)
            for operation in paths[path].values():
                self.assertEqual(operation["security"], [{"ActionToken": []}])
        # Existing org-level project paths are preserved.
        self.assertIn("/api/v1/orgs/{org}/projects", paths)


if __name__ == "__main__":
    unittest.main()
