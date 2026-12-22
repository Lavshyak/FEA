from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import httpx

from fea.config import Settings
from fea.crypto import decrypt_json, decrypt_pat, encrypt_json, encrypt_pat
from fea.db import Database
from fea.errors import FEAError
from fea.forgejo.client import ForgejoAPIClient
from tests.test_api import DEFAULT_CLAIMS, FEATestBase
from tests.test_control import ControlTestBase


class TestPatCryptoAndMigration(unittest.TestCase):
    def test_encrypt_decrypt_pat_uses_separate_aad(self):
        key = b"k" * 32
        ciphertext = encrypt_pat(key, "secret-pat-value")
        self.assertNotIn("secret-pat-value", ciphertext)
        self.assertEqual(decrypt_pat(key, ciphertext), "secret-pat-value")
        with self.assertRaises(Exception):
            decrypt_pat(b"x" * 32, ciphertext)
        with self.assertRaises(Exception):
            decrypt_pat(key, encrypt_json(key, {"session": "valid-session"}))
        with self.assertRaises(Exception):
            decrypt_json(key, ciphertext)
        with self.assertRaises(ValueError):
            encrypt_pat(key, "")

    def test_migration_adds_pat_columns_to_existing_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            conn = sqlite3.connect(path)
            try:
                conn.execute(
                    """
                    CREATE TABLE forgejo_users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        base_url TEXT NOT NULL,
                        username TEXT NOT NULL,
                        session_ciphertext TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'active',
                        expires_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()
            db = Database(str(path))
            conn = sqlite3.connect(path)
            try:
                columns = {
                    row[1]
                    for row in conn.execute("PRAGMA table_info(forgejo_users)").fetchall()
                }
            finally:
                conn.close()
            self.assertIn("pat_ciphertext", columns)
            self.assertIn("pat_checked_at", columns)

            key = b"k" * 32
            row = db.create_forgejo_user(
                "http://127.0.0.1:3000", "bot", encrypt_json(key, {"session": "x"})
            )
            user_id = int(row["id"])
            db.update_forgejo_pat(user_id, encrypt_pat(key, "pat-123"), "2026-12-22T00:00:00Z")
            stored = db.get_forgejo_user(user_id)
            assert stored is not None
            self.assertEqual(decrypt_pat(key, stored["pat_ciphertext"]), "pat-123")
            self.assertEqual(stored["pat_checked_at"], "2026-12-22T00:00:00Z")

            # Changing the Forgejo login invalidates the old PAT.
            db.update_forgejo_credentials(
                user_id, "other-bot", encrypt_json(key, {"session": "y"})
            )
            stored = db.get_forgejo_user(user_id)
            assert stored is not None
            self.assertIsNone(stored["pat_ciphertext"])
            self.assertIsNone(stored["pat_checked_at"])

            db.update_forgejo_pat(user_id, encrypt_pat(key, "pat-123"))
            db.clear_forgejo_pat(user_id)
            stored = db.get_forgejo_user(user_id)
            assert stored is not None
            self.assertIsNone(stored["pat_ciphertext"])


class TestPatControlAPI(ControlTestBase):
    def test_set_validate_and_clear_pat_hides_secret(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)
        fj_id = int(self.fj_user["id"])
        self.mock.pat_users["other-user-pat"] = "someone-else"
        self.mock.pat_users["bot-pat-secret"] = "bot"

        # Invalid PAT is rejected without storing anything.
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            headers=headers,
            json={"pat": "definitely-invalid-pat"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")
        self.assertNotIn("definitely-invalid-pat", r.text)
        self.assertFalse(self.db.get_forgejo_user(fj_id)["pat_ciphertext"])

        # Header-breaking characters are rejected before any Forgejo request.
        self.mock.api_tokens_seen.clear()
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            headers=headers,
            json={"pat": "bad\npat"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.mock.api_tokens_seen, [])
        self.assertNotIn("bad\npat", r.text)

        # A valid PAT of a different Forgejo login is rejected.
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            headers=headers,
            json={"pat": "other-user-pat"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("different Forgejo user", r.json()["error"]["message"])
        self.assertNotIn("other-user-pat", r.text)

        # Valid PAT is validated via GET /api/v1/user and stored encrypted.
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            headers=headers,
            json={"pat": "bot-pat-secret"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["has_pat"])
        self.assertTrue(data["pat_checked_at"])
        for forbidden in ("bot-pat-secret", "pat_ciphertext", "definitely-invalid-pat"):
            self.assertNotIn(forbidden, r.text)
        stored = self.db.get_forgejo_user(fj_id)
        assert stored is not None
        self.assertNotIn("bot-pat-secret", stored["pat_ciphertext"])
        self.assertEqual(
            decrypt_pat(self.settings.cookie_key_bytes(), stored["pat_ciphertext"]),
            "bot-pat-secret",
        )

        # Listing users exposes only the PAT status, never the secret.
        r = self.client.get("/api/v1/forgejo-users", headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("bot-pat-secret", r.text)
        item = next(u for u in r.json()["items"] if u["id"] == fj_id)
        self.assertTrue(item["has_pat"])
        self.assertTrue(item["pat_checked_at"])

        # Audit log contains neither the PAT nor validation attempts' body.
        r = self.client.get("/api/v1/audit", headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("bot-pat-secret", r.text)
        self.assertNotIn("other-user-pat", r.text)

        # Clear is idempotent and removes ciphertext.
        r = self.client.delete(f"/api/v1/forgejo-users/{fj_id}/pat", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["has_pat"])
        self.assertIsNone(r.json()["pat_checked_at"])
        self.assertIsNone(self.db.get_forgejo_user(fj_id)["pat_ciphertext"])
        r = self.client.delete(f"/api/v1/forgejo-users/{fj_id}/pat", headers=headers)
        self.assertEqual(r.status_code, 200)

        # Unknown Forgejo user -> 404.
        r = self.client.post(
            "/api/v1/forgejo-users/99999/pat",
            headers=headers,
            json={"pat": "bot-pat-secret"},
        )
        self.assertEqual(r.status_code, 404)

    def test_pat_can_be_set_via_token_create_and_update(self):
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)
        fj_id = int(self.fj_user["id"])
        self.mock.pat_users["create-pat-secret"] = "bot"
        self.mock.pat_users["update-pat-secret"] = "bot"

        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "action",
                "name": "pat-agent",
                "forgejo_user_id": fj_id,
                "claims_yaml": DEFAULT_CLAIMS,
                "forgejo_pat": "create-pat-secret",
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertNotIn("create-pat-secret", r.text)
        token_id = int(r.json()["id"])
        stored = self.db.get_forgejo_user(fj_id)
        self.assertEqual(
            decrypt_pat(self.settings.cookie_key_bytes(), stored["pat_ciphertext"]),
            "create-pat-secret",
        )

        r = self.client.patch(
            f"/api/v1/tokens/{token_id}",
            headers=headers,
            json={"forgejo_pat": "update-pat-secret"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("update-pat-secret", r.text)
        stored = self.db.get_forgejo_user(fj_id)
        self.assertEqual(
            decrypt_pat(self.settings.cookie_key_bytes(), stored["pat_ciphertext"]),
            "update-pat-secret",
        )

        # Invalid PAT on update leaves both token and stored PAT untouched.
        r = self.client.patch(
            f"/api/v1/tokens/{token_id}",
            headers=headers,
            json={"name": "renamed", "forgejo_pat": "bad-pat"},
        )
        self.assertEqual(r.status_code, 400)
        token_row = self.db.get_token(token_id)
        self.assertEqual(token_row["name"], "pat-agent")
        stored = self.db.get_forgejo_user(fj_id)
        self.assertEqual(
            decrypt_pat(self.settings.cookie_key_bytes(), stored["pat_ciphertext"]),
            "update-pat-secret",
        )

        # Invalid PAT on create does not create a token.
        before = len(self.db.list_tokens())
        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "action",
                "name": "should-not-exist",
                "forgejo_user_id": fj_id,
                "claims_yaml": DEFAULT_CLAIMS,
                "forgejo_pat": "another-bad-pat",
            },
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.db.list_tokens()), before)

        # Control tokens cannot carry forgejo_pat.
        r = self.client.post(
            "/api/v1/tokens",
            headers=headers,
            json={
                "kind": "control",
                "name": "bad-control",
                "claims_yaml": DEFAULT_CLAIMS,
                "forgejo_pat": "update-pat-secret",
            },
        )
        self.assertEqual(r.status_code, 400)

    def test_non_admin_can_update_pat_of_own_token_only(self):
        bob = self.make_fea_user("bob", role="user")
        ada = self.make_fea_user("ada", role="admin")
        self.mock.pat_users["bob-pat"] = "bot"
        bob_token, bob_row = self.create_db_token(
            owner_user_id=int(bob["id"]),
            forgejo_user_id=int(self.fj_user["id"]),
            name="bob-token",
        )
        ada_token, ada_row = self.create_db_token(
            owner_user_id=int(ada["id"]),
            forgejo_user_id=int(self.fj_user["id"]),
            name="ada-token",
        )
        bob_headers = self.jwt_headers(bob)
        ada_headers = self.jwt_headers(ada)

        r = self.client.patch(
            f"/api/v1/tokens/{bob_row['id']}",
            headers=bob_headers,
            json={"forgejo_pat": "bob-pat"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        stored = self.db.get_forgejo_user(int(self.fj_user["id"]))
        self.assertEqual(
            decrypt_pat(self.settings.cookie_key_bytes(), stored["pat_ciphertext"]),
            "bob-pat",
        )

        # Foreign token stays hidden, and the direct PAT endpoint is allowed
        # for regular FEA users just like cookie management.
        r = self.client.patch(
            f"/api/v1/tokens/{ada_row['id']}",
            headers=bob_headers,
            json={"forgejo_pat": "bob-pat"},
        )
        self.assertEqual(r.status_code, 404)
        r = self.client.post(
            f"/api/v1/forgejo-users/{self.fj_user['id']}/pat",
            headers=bob_headers,
            json={"pat": "bob-pat"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            self.client.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {bob_token}"}
            ).status_code,
            200,
        )

    def test_pat_endpoint_requires_csrf_for_cookie_session(self):
        self.make_fea_user("ada", "AdminPass123!", must_change_password=False)
        self.mock.pat_users["csrf-pat"] = "bot"
        fj_id = int(self.fj_user["id"])
        r = self.login(self.client, "ada", "AdminPass123!")
        self.assertEqual(r.status_code, 200, r.text)
        csrf = r.json()["csrf_token"]
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            json={"pat": "csrf-pat"},
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
        self.assertFalse(self.db.get_forgejo_user(fj_id)["pat_ciphertext"])
        r = self.client.delete(f"/api/v1/forgejo-users/{fj_id}/pat")
        self.assertEqual(r.status_code, 403)
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            headers={"X-FEA-CSRF": csrf},
            json={"pat": "csrf-pat"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.db.get_forgejo_user(fj_id)["pat_ciphertext"])


class TestPatInApiMode(ControlTestBase):
    forgejo_mode = "api"

    def test_pat_endpoint_works_in_api_mode_without_web_adapter(self):
        self.assertIsNone(self.app.state.fea.web)
        admin = self.make_fea_user("ada", "AdminPass123!")
        headers = self.jwt_headers(admin)
        fj_id = int(self.fj_user["id"])
        self.mock.pat_users["api-mode-pat"] = "bot"

        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/pat",
            headers=headers,
            json={"pat": "api-mode-pat"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["has_pat"])
        self.assertNotIn("api-mode-pat", r.text)

        # Cookie operations remain disabled in API mode.
        r = self.client.post(
            f"/api/v1/forgejo-users/{fj_id}/cookie",
            headers=headers,
            json={"cookie": "session=valid-session"},
        )
        self.assertEqual(r.status_code, 404)


class TestPatWebUI(unittest.TestCase):
    def test_pat_fields_are_password_inputs_and_have_clear_buttons(self):
        from fea.config import Settings
        from fea.app import create_app
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(
                db_path=str(Path(tmp) / "ui.db"),
                encryption_key="ab" * 32,
                forgejo_token=None,
                request_timeout=1.0,
            )
            app = create_app(settings, bootstrap_admin=False)
            client = TestClient(app)
            try:
                r = client.get("/")
                self.assertEqual(r.status_code, 200)
                html = r.text
                for field_id in ("token-forgejo-pat", "forgejo-pat"):
                    self.assertIn(f'id="{field_id}"', html)
                    start = html.index(f'id="{field_id}"')
                    tag = html[html.rfind("<", 0, start): html.index(">", start)]
                    self.assertIn('type="password"', tag)
                self.assertIn('id="token-pat-clear"', html)
                self.assertIn('id="forgejo-pat-clear"', html)
                js = client.get("/static/app.js").text
                self.assertIn("body.forgejo_pat = pat", js)
                self.assertIn("PAT задан", js)
                self.assertIn("PAT не задан", js)
            finally:
                client.close()
                app.state.fea.api.close()


class TestRuntimePatSelection(FEATestBase):
    def test_per_user_pat_selected_by_forgejo_user_id_with_global_fallback(self):
        key = self.settings.cookie_key_bytes()
        self.mock.pat_users["alice-pat"] = "alice"
        self.mock.pat_users["bob-pat"] = "bob"
        alice = self.db.create_forgejo_user(
            self.settings.forgejo_base_url,
            "alice",
            encrypt_json(key, {"session": "valid-session"}),
        )
        bob = self.db.create_forgejo_user(
            self.settings.forgejo_base_url,
            "bob",
            encrypt_json(key, {"session": "valid-session"}),
        )
        self.db.update_forgejo_pat(
            int(alice["id"]), encrypt_pat(key, "alice-pat"), "2026-12-22T00:00:00Z"
        )
        self.db.update_forgejo_pat(
            int(bob["id"]), encrypt_pat(key, "bob-pat"), "2026-12-22T00:00:00Z"
        )
        alice_token, _ = self.create_token(
            DEFAULT_CLAIMS, name="alice-agent", forgejo_user_id=int(alice["id"])
        )
        bob_token, _ = self.create_token(
            DEFAULT_CLAIMS, name="bob-agent", forgejo_user_id=int(bob["id"])
        )

        self.mock.api_tokens_seen.clear()
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {alice_token}"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "alice-pat")

        self.mock.api_tokens_seen.clear()
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {bob_token}"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "bob-pat")

        # Issues and comments also use the PAT of the token's Forgejo user.
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {alice_token}"},
            json={"title": "Alice PAT issue"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "alice-pat")
        self.mock.api_tokens_seen.clear()
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues/1/comments",
            headers={"Authorization": f"Bearer {bob_token}"},
            json={"body": "Comment via Bob PAT"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "bob-pat")

        # A Forgejo user without a PAT falls back to FEA_FORGEJO_TOKEN.
        self.mock.api_tokens_seen.clear()
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "test-pat")

        # Clearing one user's PAT switches only that user to the fallback.
        self.db.clear_forgejo_pat(int(alice["id"]))
        self.mock.api_tokens_seen.clear()
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {alice_token}"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "test-pat")
        self.mock.api_tokens_seen.clear()
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {bob_token}"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.mock.api_tokens_seen[-1], "bob-pat")

    def test_api_client_headers_and_logs_never_expose_pat(self):
        settings = Settings(
            forgejo_base_url="https://host/dev/forgejo",
            forgejo_token="global-token-secret",
            forgejo_mode="api",
            encryption_key="ab" * 32,
        )
        db = Database(":memory:")
        row = db.create_forgejo_user(
            "https://host/dev/forgejo", "bot", "unused-cookie-ciphertext"
        )
        assert row is not None
        db.update_forgejo_pat(
            int(row["id"]),
            encrypt_pat(settings.cookie_key_bytes(), "per-user-pat-secret"),
        )
        seen_headers: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("authorization"))
            return httpx.Response(
                404,
                json={"message": "repo not found"},
                headers={"content-type": "application/json"},
            )

        client = ForgejoAPIClient(
            settings, transport=httpx.MockTransport(handler), db=db
        )
        try:
            with self.assertLogs("fea", level="WARNING") as logs:
                with self.assertRaises(FEAError):
                    client.list_issues(
                        "Acme", "app", forgejo_user_id=int(row["id"])
                    )
            self.assertEqual(seen_headers[-1], "token per-user-pat-secret")
            text = "\n".join(logs.output)
            self.assertIn("token_configured=True", text)
            self.assertNotIn("per-user-pat-secret", text)
            self.assertNotIn("global-token-secret", text)

            with self.assertLogs("fea", level="WARNING") as logs:
                with self.assertRaises(FEAError):
                    client.list_issues("Acme", "app")
            self.assertEqual(seen_headers[-1], "token global-token-secret")
            self.assertNotIn("global-token-secret", "\n".join(logs.output))
        finally:
            client.close()

        # Without both a per-user PAT and a global token no Authorization
        # header is sent, and diagnostics still never leak secrets.
        no_global = Settings(
            forgejo_base_url="https://host/dev/forgejo",
            forgejo_token=None,
            forgejo_mode="api",
            encryption_key="ab" * 32,
        )
        no_global_client = ForgejoAPIClient(
            no_global, transport=httpx.MockTransport(handler), db=db
        )
        try:
            with self.assertLogs("fea", level="WARNING") as logs:
                with self.assertRaises(FEAError):
                    no_global_client.list_issues(
                        "Acme", "app", forgejo_user_id=99999
                    )
            self.assertIsNone(seen_headers[-1])
            text = "\n".join(logs.output)
            self.assertIn("token_configured=False", text)
            self.assertNotIn("per-user-pat-secret", text)
        finally:
            no_global_client.close()
