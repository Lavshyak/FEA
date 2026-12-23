from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from fea.app import create_app
from fea.claims import parse_claims
from fea.config import Settings, load_settings, normalize_forgejo_base_url
from fea.crypto import build_token, encrypt_json, generate_secret, hash_secret
from fea.db import Database, iso
from fea.errors import FEAError
from fea.forgejo.client import ForgejoAPIClient
from fea.forgejo.web import CookieValidationError, verify_cookie
from fea.passwords import hash_password
from tests.mock_forgejo import MockForgejo, start_mock_forgejo

DEFAULT_CLAIMS = """
expiresAt: 2099-01-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
repos: ["Acme/app", "alice/notes"]
projects: ["Acme/Board", "Acme/1", "alice/AliceBoard", "alice/2"]
issue.read: rw
issue.create: w
issue.update: rw
issue.delete: w
issue.comment.read: r
issue.comment.create: w
issue.comment.update: w
issue.comment.delete: w
issue.label.read: r
issue.label.write: w
project.read: r
project.create: w
project.update: w
project.delete: w
project.column.create: w
project.column.update: w
project.column.delete: w
project.column.move: w
project.column.default: w
project.issue.list: r
project.issue.add: w
project.issue.remove: w
project.issue.move: w
"""


class FEATestBase(unittest.TestCase):
    claims_yaml = DEFAULT_CLAIMS
    extra_claims: list[str] = []
    rate_limit = 1000
    login_rate_limit = 10
    login_ip_rate_limit = 30
    max_body_bytes = 1048576
    forgejo_mode = "hybrid"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mock = MockForgejo(pat="test-pat")
        self.mock.add_repo("Acme", "app", labels=[("bug", "d00"), ("ui", "0f0")])
        self.mock.add_project(
            "Acme", 1, "Board", [(1, "Backlog"), (2, "Doing")]
        )
        self.mock, self.server = start_mock_forgejo(self.mock)
        port = self.server.server_address[1]
        self.settings = Settings(
            db_path=str(Path(self.tmp.name) / "fea.db"),
            forgejo_base_url=f"http://127.0.0.1:{port}",
            forgejo_token="test-pat",
            forgejo_mode=self.forgejo_mode,
            encryption_key="ab" * 32,
            default_rate_limit=self.rate_limit,
            login_rate_limit=self.login_rate_limit,
            login_ip_rate_limit=self.login_ip_rate_limit,
            request_timeout=3.0,
            max_body_bytes=self.max_body_bytes,
        )
        self.db = Database(self.settings.db_path)
        cookies = {"session": "valid-session"}
        login, updated = verify_cookie(
            self.settings.forgejo_base_url, cookies, timeout=3.0
        )
        self.assertEqual(login, "bot")
        self.fj_user = self.db.create_forgejo_user(
            base_url=self.settings.forgejo_base_url,
            username=login,
            session_ciphertext=encrypt_json(
                self.settings.cookie_key_bytes(), updated
            ),
        )
        self.token, self.token_row = self.create_token(self.claims_yaml)
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        self.auth = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        try:
            self.client.close()
        finally:
            try:
                self.app.state.fea.api.close()
            except Exception:
                pass
            self.server.shutdown()
            self.server.server_close()
            self.tmp.cleanup()

    def create_token(
        self,
        claims_yaml: str,
        *,
        kind: str = "action",
        name: str = "test-token",
        forgejo_user_id: int | None = None,
        expires_override: str | None = None,
    ):
        claims = parse_claims(
            claims_yaml, default_forgejo_version=self.settings.forgejo_version
        )
        if kind == "action" and forgejo_user_id is None:
            forgejo_user_id = int(self.fj_user["id"])
        row = self.db.create_token(
            kind=kind,
            name=name,
            description="",
            claims_yaml=claims.canonical_yaml(),
            owner="tests",
            forgejo_user_id=forgejo_user_id if kind == "action" else None,
            expires_at=expires_override or iso(claims.expires_at),
        )
        secret = generate_secret()
        prefix = f"fea_{'act' if kind == 'action' else 'ctl'}_{row['id']}_"
        self.db.set_token_secret(int(row["id"]), prefix, hash_secret(secret))
        token = build_token(kind, int(row["id"]), secret)
        return token, self.db.get_token(int(row["id"]))


class TestAuthAndService(FEATestBase):
    def test_healthz_without_auth(self):
        r = self.client.get("/api/v1/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")
        r = self.client.get("/", follow_redirects=False)
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertIn("FEA", r.text)
        # Swagger UI remains available at the dedicated docs route.
        r = self.client.get("/api/v1/docs", follow_redirects=False)
        self.assertEqual(r.status_code, 200)

    def test_me_and_auth_errors(self):
        r = self.client.get("/api/v1/me", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["token_id"], self.token_row["id"])
        self.assertEqual(data["kind"], "action")
        self.assertNotIn("token", data)
        self.assertNotIn(self.token, r.text)
        # Read-only claim нормализован: rw -> r.
        self.assertEqual(data["claims"]["issue.read"], "r")
        self.assertEqual(data["claims"]["issue.create"], "w")

        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)
        bad = {"Authorization": "Bearer fea_act_1_" + "0" * 64}
        self.assertEqual(self.client.get("/api/v1/me", headers=bad).status_code, 401)
        self.assertEqual(
            self.client.get("/api/v1/me", headers={"Authorization": "Basic xxx"}).status_code,
            401,
        )

    def test_control_token_rejected_on_action_api(self):
        control, _ = self.create_token(DEFAULT_CLAIMS, kind="control", name="ctl")
        r = self.client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {control}"}
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

    def test_verify_cookie_uses_web_settings_not_api(self):
        # Forgejo 17.0.4 does not accept a session cookie on /api/v1/user.
        r = httpx.get(
            f"{self.settings.forgejo_base_url}/api/v1/user",
            cookies={"session": "valid-session"},
            timeout=3.0,
        )
        self.assertEqual(r.status_code, 401)

        login, updated = verify_cookie(
            self.settings.forgejo_base_url,
            {"session": "valid-session"},
            timeout=3.0,
        )
        self.assertEqual(login, "bot")
        self.assertEqual(updated.get("session"), "valid-session")
        with self.assertRaises(CookieValidationError):
            verify_cookie(
                self.settings.forgejo_base_url,
                {"session": "wrong"},
                timeout=3.0,
            )

    def test_revoked_and_expired_tokens(self):
        self.assertTrue(self.db.revoke_token(int(self.token_row["id"])))
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.auth).status_code, 401
        )
        # New token whose DB expires_at is in the past.
        expired_yaml = DEFAULT_CLAIMS.replace("2099-01-01T00:00:00Z", "2099-01-01T00:00:00Z")
        expired_token, _ = self.create_token(
            expired_yaml, name="expired", expires_override="2020-01-01T00:00:00Z"
        )
        r = self.client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {expired_token}"}
        )
        self.assertEqual(r.status_code, 401)

    def test_openapi_available(self):
        r = self.client.get("/api/v1/openapi.json")
        self.assertEqual(r.status_code, 200)
        spec = r.json()
        paths = spec["paths"]
        self.assertIn("/api/v1/orgs/{org}/projects/{project_id}/issues", paths)
        self.assertIn("/api/v1/repos/{owner}/{repo}/issues/{index}", paths)
        # Full documentation: description, tags, schemas and auth.
        self.assertIn("FEA", spec["info"]["title"])
        self.assertIn("Аутентификация", spec["info"]["description"])
        self.assertIn("ActionToken", spec["components"]["securitySchemes"])
        schemas = spec["components"]["schemas"]
        for name in ("IssueOut", "CommentOut", "BoardOut", "ErrorEnvelope"):
            self.assertIn(name, schemas)
        me_op = paths["/api/v1/me"]["get"]
        self.assertEqual(me_op["security"], [{"ActionToken": []}])
        self.assertEqual(me_op["tags"], ["auth"])
        self.assertIn("401", me_op["responses"])
        self.assertIn("summary", me_op)
        self.assertIn("description", me_op)
        self.assertIsNone(paths["/api/v1/healthz"]["get"].get("security"))


class TestForgejoBaseUrlAndDiagnostics(unittest.TestCase):
    def test_normalize_forgejo_base_url_strips_api_v1_and_slash(self):
        cases = {
            "https://host/dev/forgejo/": "https://host/dev/forgejo",
            " https://host/dev/forgejo/api/v1/ ": "https://host/dev/forgejo",
            "https://host/forgejo/api/v1": "https://host/forgejo",
            "http://127.0.0.1:3000": "http://127.0.0.1:3000",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_forgejo_base_url(raw), expected)
                self.assertEqual(
                    Settings(forgejo_base_url=raw).forgejo_base_url, expected
                )
        with self.assertRaises(ValueError):
            normalize_forgejo_base_url("ftp://example.invalid")

    def test_load_settings_strips_api_v1_suffix_and_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yml"
            path.write_text("forgejo_mode: api\n", encoding="utf-8")
            env = {
                "FEA_FORGEJO_BASE_URL": "https://host/dev/forgejo/api/v1/",
            }
            with patch.dict(os.environ, env, clear=False):
                with self.assertLogs("fea", level="WARNING") as logs:
                    settings = load_settings(str(path))
            self.assertEqual(
                settings.forgejo_base_url, "https://host/dev/forgejo"
            )
            self.assertIn("/api/v1", "\n".join(logs.output))

    def test_api_client_preserves_base_url_subpath(self):
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(200, json=[])

        settings = Settings(
            forgejo_base_url="https://host/dev/forgejo",
            forgejo_token="token",
            forgejo_mode="api",
        )
        client = ForgejoAPIClient(settings, transport=httpx.MockTransport(handler))
        try:
            client.list_issues("Acme", "app")
        finally:
            client.close()
        self.assertEqual(
            seen,
            ["https://host/dev/forgejo/api/v1/repos/Acme/app/issues"],
        )

    def test_api_client_404_logs_upstream_details_and_returns_generic_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                404,
                json={"message": "repo not found"},
                headers={"content-type": "application/json"},
            )

        settings = Settings(
            forgejo_base_url="https://host/dev/forgejo",
            forgejo_token=None,
            forgejo_mode="api",
        )
        client = ForgejoAPIClient(settings, transport=httpx.MockTransport(handler))
        try:
            with self.assertLogs("fea", level="WARNING") as logs:
                with self.assertRaises(FEAError) as ctx:
                    client.list_issues("Acme", "app")
        finally:
            client.close()
        self.assertEqual(ctx.exception.code, "NOT_FOUND")
        self.assertEqual(ctx.exception.message, "Upstream resource not found")
        text = "\n".join(logs.output)
        self.assertIn(
            "GET https://host/dev/forgejo/api/v1/repos/Acme/app/issues -> HTTP 404",
            text,
        )
        self.assertIn("token_configured=False", text)
        self.assertIn("repo not found", text)


class TestIssues(FEATestBase):
    def test_issue_crud_and_dto_allowlist(self):
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={
                "title": "First issue",
                "body": "Body text",
                "labels": [1],
                "assignees": ["alice"],
                "milestone": 7,
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["index"], 1)
        self.assertEqual(data["title"], "First issue")
        self.assertEqual(data["author"], "bot")
        self.assertEqual(data["assignees"], ["alice"])
        self.assertEqual([l["name"] for l in data["labels"]], ["bug"])
        self.assertEqual(data["milestone"]["id"], 7)
        self.assertEqual(data["url"], "/Acme/app/issues/1")
        # DTO allowlist: raw Forgejo fields must not leak.
        for forbidden in ("repository", "assets", "original_author"):
            self.assertNotIn(forbidden, data)
        self.assertNotIn("should-not-leak", r.text)
        self.assertNotIn("1000", [k for k in data.keys() if k == "id"])

        r = self.client.get("/api/v1/repos/Acme/app/issues/1", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["title"], "First issue")

        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            params={"state": "open", "page": 1, "limit": 10},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["items"]), 1)
        self.assertEqual(r.json()["page"], 1)

        r = self.client.patch(
            "/api/v1/repos/Acme/app/issues/1",
            headers=self.auth,
            json={"title": "Updated", "body": "", "state": "closed"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "Updated")
        self.assertEqual(r.json()["state"], "closed")
        self.assertIsNotNone(r.json()["closed_at"])

        # Closed issue is hidden from default open listing.
        r = self.client.get("/api/v1/repos/Acme/app/issues", headers=self.auth)
        self.assertEqual(r.json()["items"], [])
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            params={"state": "all"},
        )
        self.assertEqual(len(r.json()["items"]), 1)

        r = self.client.delete("/api/v1/repos/Acme/app/issues/1", headers=self.auth)
        self.assertEqual(r.status_code, 204)
        r = self.client.get("/api/v1/repos/Acme/app/issues/1", headers=self.auth)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"]["code"], "NOT_FOUND")

    def test_upstream_404_returns_generic_error_and_logs_url(self):
        self.mock.repos.pop(("Acme", "app"))
        with self.assertLogs("fea", level="WARNING") as logs:
            r = self.client.get("/api/v1/repos/Acme/app/issues", headers=self.auth)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(
            r.json(),
            {
                "error": {
                    "code": "NOT_FOUND",
                    "message": "Upstream resource not found",
                }
            },
        )
        self.assertIn(
            "/api/v1/repos/Acme/app/issues",
            "\n".join(logs.output),
        )

    def test_issue_validation(self):
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues", headers=self.auth, json={"title": ""}
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues", headers=self.auth, params={"limit": 1000}
        )
        self.assertEqual(r.status_code, 400)
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues/1", headers=self.auth, params={"x": 1}
        )
        self.assertEqual(r.status_code, 404)

    def test_comments_crud(self):
        self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": "With comments"},
        )
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues/1/comments",
            headers=self.auth,
            json={"body": "hello"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        cid = r.json()["id"]
        self.assertEqual(r.json()["author"], "bot")
        self.assertNotIn("original_author", r.json())
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues/1/comments", headers=self.auth
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["items"]), 1)
        r = self.client.patch(
            f"/api/v1/repos/Acme/app/issues/1/comments/{cid}",
            headers=self.auth,
            json={"body": "edited"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["body"], "edited")
        # Wrong issue index must not find comment.
        r = self.client.patch(
            f"/api/v1/repos/Acme/app/issues/2/comments/{cid}",
            headers=self.auth,
            json={"body": "nope"},
        )
        self.assertEqual(r.status_code, 404)
        r = self.client.delete(
            f"/api/v1/repos/Acme/app/issues/1/comments/{cid}", headers=self.auth
        )
        self.assertEqual(r.status_code, 204)
        r = self.client.delete(
            f"/api/v1/repos/Acme/app/issues/1/comments/{cid}", headers=self.auth
        )
        self.assertEqual(r.status_code, 404)

    def test_labels(self):
        self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": "Labeled"},
        )
        r = self.client.get("/api/v1/repos/Acme/app/labels", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([l["name"] for l in r.json()["items"]], ["bug", "ui"])
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues/1/labels",
            headers=self.auth,
            json={"labels": ["bug", 2]},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(sorted(l["name"] for l in r.json()["labels"]), ["bug", "ui"])
        r = self.client.put(
            "/api/v1/repos/Acme/app/issues/1/labels",
            headers=self.auth,
            json={"labels": ["ui"]},
        )
        self.assertEqual([l["name"] for l in r.json()["labels"]], ["ui"])
        r = self.client.delete(
            "/api/v1/repos/Acme/app/issues/1/labels/2", headers=self.auth
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["labels"], [])


class TestPermissions(FEATestBase):
    def test_missing_claim_and_repo_scope(self):
        read_only = """
expiresAt: 2099-01-01T00:00:00Z
repos: ["Acme/app"]
issue.read: r
"""
        token, _ = self.create_token(read_only, name="read-only")
        h = {"Authorization": f"Bearer {token}"}
        # Reading is allowed.
        r = self.client.get("/api/v1/repos/Acme/app/issues", headers=h)
        self.assertEqual(r.status_code, 200)
        # Creating is not.
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues", headers=h, json={"title": "x"}
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

        scoped = """
expiresAt: 2099-01-01T00:00:00Z
repos: ["Acme/other"]
issue.create: w
"""
        token2, _ = self.create_token(scoped, name="scoped")
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {token2}"},
            json={"title": "x"},
        )
        self.assertEqual(r.status_code, 403)

    def test_empty_repos_scope_denies_all_repos(self):
        no_repos = """
expiresAt: 2099-01-01T00:00:00Z
issue.read: r
"""
        token, _ = self.create_token(no_repos, name="no-repos")
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

        empty_repos = """
expiresAt: 2099-01-01T00:00:00Z
repos: []
issue.read: r
"""
        token2, _ = self.create_token(empty_repos, name="empty-repos")
        self.assertEqual(
            self.client.get(
                "/api/v1/repos/Acme/app/issues",
                headers={"Authorization": f"Bearer {token2}"},
            ).status_code,
            403,
        )

    def test_unknown_claim_token_is_unauthenticated(self):
        # Simulate a DB row whose claims were tampered with after issuance.
        self.db.create_token(
            kind="action",
            name="bad",
            description="",
            claims_yaml="expiresAt: 2099-01-01T00:00:00Z\nnot.a.real.claim: r\n",
            owner="tests",
            forgejo_user_id=int(self.fj_user["id"]),
            expires_at="2099-01-01T00:00:00Z",
        )
        row = self.db.list_tokens()[-1]
        secret = generate_secret()
        self.db.set_token_secret(
            int(row["id"]), f"fea_act_{row['id']}_", hash_secret(secret)
        )
        token = build_token("action", int(row["id"]), secret)
        r = self.client.get(
            "/api/v1/repos/Acme/app/issues",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 401)


class TestProjects(FEATestBase):
    def _create_issue(self, title="Project issue"):
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": title},
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def test_project_list_board_and_binding_flow(self):
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.json()["items"],
            [
                {
                    "id": 1,
                    "owner": "Acme",
                    "title": "Board",
                    "state": "open",
                    "url": "/Acme/-/projects/1",
                }
            ],
        )
        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        board = r.json()
        self.assertEqual(board["title"], "Board")
        self.assertEqual([c["title"] for c in board["columns"]], ["Backlog", "Doing"])
        self.assertEqual(board["columns"][0]["issues"], [])

        issue = self._create_issue()
        self.assertEqual(issue["index"], 1)
        # Internal issue ID in the mock is 1000.
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["project_id"], 1)
        self.assertEqual(data["column_id"], 1)
        self.assertEqual(data["column_title"], "Backlog")
        self.assertEqual(data["repo"], "Acme/app")
        self.assertEqual(data["issue_index"], 1)
        self.assertEqual(data["title"], "Project issue")
        self.assertEqual(self.mock.last_bind_form, {"id": ["1"], "issue_ids": ["1000"]})
        self.assertEqual(
            self.mock.last_bind_headers.get("sec-fetch-site"), "same-origin"
        )
        self.assertTrue(
            self.mock.last_bind_headers.get("origin", "").startswith("http://127.0.0.1:")
        )

        # Board and project issues list reflect the binding.
        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(
            len(r.json()["columns"][0]["issues"]), 1
        )
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"][0]["issue_index"], 1)

        # Repeated add is an idempotent no-op and must not call Forgejo again.
        self.mock.last_bind_form = None
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "Acme/app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self.mock.last_bind_form)

        # Move between columns.
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues/1/move",
            headers=self.auth,
            json={"repo": "app", "column_id": 2},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_id"], 2)
        self.assertEqual(r.json()["column_title"], "Doing")

        # Remove.
        r = self.client.delete(
            "/api/v1/orgs/Acme/projects/1/issues/1",
            headers=self.auth,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])
        self.assertEqual(self.mock.last_bind_form, {"id": ["0"], "issue_ids": ["1000"]})
        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(r.json()["columns"][0]["issues"], [])
        self.assertEqual(r.json()["columns"][1]["issues"], [])

        # Removing again is an idempotent no-op.
        self.mock.last_bind_form = None
        r = self.client.delete(
            "/api/v1/orgs/Acme/projects/1/issues/1",
            headers=self.auth,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["removed"])
        self.assertIsNone(self.mock.last_bind_form)

    def test_projects_list_ignores_edit_link_and_enforces_title_allowlist(self):
        self.mock.add_project("Acme", 2, "SecretBoard", [(1, "Todo")])
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [item["title"] for item in r.json()["items"]], ["Board"]
        )

        edit_token, _ = self.create_token(
            """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Acme/Edit"]
project.read: r
""",
            name="edit-title-bypass",
        )
        r = self.client.get(
            "/api/v1/orgs/Acme/projects",
            headers={"Authorization": f"Bearer {edit_token}"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["items"], [])

        board_token, _ = self.create_token(
            """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Acme/Board"]
project.read: r
""",
            name="board-title",
        )
        r = self.client.get(
            "/api/v1/orgs/Acme/projects",
            headers={"Authorization": f"Bearer {board_token}"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [item["title"] for item in r.json()["items"]], ["Board"]
        )

    def test_project_cards_filtered_by_repo_allowlist(self):
        self.mock.add_repo("Acme", "secret")
        app_issue = self.mock.add_issue("Acme", "app", "App issue")
        secret_issue = self.mock.add_issue("Acme", "secret", "Secret issue")
        self.mock.bind_issue("Acme", "app", 1, [app_issue["id"]])
        self.mock.bind_issue("Acme", "secret", 1, [secret_issue["id"]])

        # Default token allows Acme/app but not Acme/secret.
        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        cards = r.json()["columns"][0]["issues"]
        self.assertEqual([c["repo"] for c in cards], ["Acme/app"])
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1/issues", headers=self.auth
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [c["repo"] for c in r.json()["items"]], ["Acme/app"]
        )

        # Project permission without repos must not reveal any cards.
        no_repos, _ = self.create_token(
            """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Acme/Board"]
project.read: r
project.issue.list: r
""",
            name="project-no-repos",
        )
        no_repos_headers = {"Authorization": f"Bearer {no_repos}"}
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1", headers=no_repos_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["columns"][0]["issues"], [])
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1/issues", headers=no_repos_headers
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])

        # A token allowing only Acme/secret sees only that card; asking for
        # ?repo=app is still denied by the repo allowlist.
        secret_only, _ = self.create_token(
            """
expiresAt: 2099-01-01T00:00:00Z
repos: ["Acme/secret"]
projects: ["Acme/Board"]
project.read: r
project.issue.list: r
""",
            name="project-secret-only",
        )
        secret_headers = {"Authorization": f"Bearer {secret_only}"}
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1", headers=secret_headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [c["repo"] for c in r.json()["columns"][0]["issues"]],
            ["Acme/secret"],
        )
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=secret_headers,
            params={"repo": "secret"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            [c["repo"] for c in r.json()["items"]], ["Acme/secret"]
        )
        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=secret_headers,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 403)

    def test_add_with_column_id_moves_card(self):
        self._create_issue()
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1, "column_id": 2},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_id"], 2)
        self.assertEqual(r.json()["column_title"], "Doing")

    def test_add_unknown_column_and_project(self):
        self._create_issue()
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1, "column_id": 99},
        )
        self.assertEqual(r.status_code, 404)
        r = self.client.get("/api/v1/orgs/Acme/projects/99", headers=self.auth)
        self.assertEqual(r.status_code, 404)

    def test_if_issue_is_pull_request(self):
        issue = self.mock._find_issue("Acme", "app", 1)
        # Simulate a PR by creating one manually.
        self.mock.repo_issues[("Acme", "app")] = 1
        pr = {
            "id": 2000,
            "key": ("Acme", "app", 2),
            "owner": "Acme",
            "repo": "app",
            "index": 2,
            "title": "PR",
            "body": "",
            "state": "open",
            "author": "bot",
            "assignees": [],
            "label_ids": [],
            "milestone": None,
            "created_at": "2026-12-20T09:00:00Z",
            "updated_at": "2026-12-20T09:00:00Z",
            "pull_request": {"merged": False},
        }
        self.mock.issues[pr["key"]] = pr
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 2},
        )
        self.assertEqual(r.status_code, 400)

    def test_swallowed_upstream_failure_is_detected(self):
        self._create_issue()
        self.mock.fail_bind_silently = True
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.json()["error"]["code"], "UPSTREAM_ERROR")

        self.mock.fail_bind_silently = False
        self.assertEqual(
            self.client.post(
                "/api/v1/orgs/Acme/projects/1/issues",
                headers=self.auth,
                json={"repo": "app", "issue_index": 1},
            ).status_code,
            200,
        )
        self.mock.fail_unbind_silently = True
        r = self.client.delete(
            "/api/v1/orgs/Acme/projects/1/issues/1",
            headers=self.auth,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 502)

    def test_projects_work_with_deployment_prefix_in_links(self):
        self.mock.href_prefix = "/dev/forgejo"
        self.mock.add_project("Acme", 2, "SecretBoard", [(1, "Todo")])
        self.mock.add_repo("Acme", "secret")
        app_issue = self.mock.add_issue("Acme", "app", "App issue")
        secret_issue = self.mock.add_issue("Acme", "secret", "Secret issue")
        self.mock.bind_issue("Acme", "app", 1, [app_issue["id"]])
        self.mock.bind_issue("Acme", "secret", 1, [secret_issue["id"]])

        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.json()["items"],
            [
                {
                    "id": 1,
                    "owner": "Acme",
                    "title": "Board",
                    "state": "open",
                    "url": "/dev/forgejo/Acme/-/projects/1",
                }
            ],
        )

        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        cards = r.json()["columns"][0]["issues"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["repo"], "Acme/app")
        self.assertEqual(cards[0]["issue_index"], 1)
        self.assertEqual(cards[0]["title"], "App issue")
        self.assertEqual(cards[0]["url"], "/dev/forgejo/Acme/app/issues/1")

        r = self.client.get(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [(c["repo"], c["issue_index"]) for c in r.json()["items"]],
            [("Acme/app", 1)],
        )

        self.mock.add_issue("Acme", "app", "Second issue")
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 2},
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["repo"], "Acme/app")
        self.assertEqual(data["issue_index"], 2)
        self.assertEqual(data["title"], "Second issue")
        self.assertEqual(data["url"], "/dev/forgejo/Acme/app/issues/2")

    def test_parsers_reject_links_of_another_owner(self):
        from fea.forgejo.parse import parse_board, parse_projects_list

        projects = parse_projects_list(
            '<a href="/dev/forgejo/Other/-/projects/1">Board</a>', "Acme"
        )
        self.assertEqual(projects, [])
        board = parse_board(
            '<div class="project-column" data-id="1">'
            '<span class="project-column-title-label">Todo</span>'
            '<div class="issue-card" data-issue="1">'
            '<a class="issue-card-title" href="/dev/forgejo/Other/app/issues/1">'
            "Foreign issue</a></div></div>",
            owner="Acme",
        )
        card = board["columns"][0]["cards"][0]
        self.assertIsNone(card["repo_owner"])
        self.assertIsNone(card["repo"])
        self.assertIsNone(card["issue_index"])

    def test_expired_session_returns_503_and_marks_user(self):
        self.mock.session_valid = False
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["code"], "UPSTREAM_SESSION_EXPIRED")
        user = self.db.get_forgejo_user(int(self.fj_user["id"]))
        self.assertEqual(user["status"], "expired")
        r2 = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r2.status_code, 503)

    def test_web_404_with_expired_session_is_reported_as_session_expired(self):
        # Private Forgejo pages answer 404 when the web session is invalid.
        self.mock.web_hide_unauthorized = True
        self.mock.session_valid = False
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["error"]["code"], "UPSTREAM_SESSION_EXPIRED")
        user = self.db.get_forgejo_user(int(self.fj_user["id"]))
        self.assertEqual(user["status"], "expired")

        # With a valid session a missing project still returns 404.
        self.mock.session_valid = True
        self.db.set_forgejo_user_status(int(self.fj_user["id"]), "active")
        r = self.client.get("/api/v1/orgs/Acme/projects/99", headers=self.auth)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["error"]["code"], "NOT_FOUND")
        user = self.db.get_forgejo_user(int(self.fj_user["id"]))
        self.assertEqual(user["status"], "active")

    def test_project_permissions_and_scopes(self):
        # Без allowlist projects не разрешён ни один проект: список пуст,
        # доступ к конкретному проекту — 403.
        no_projects = """
expiresAt: 2099-01-01T00:00:00Z
project.read: r
"""
        token0, _ = self.create_token(no_projects, name="proj-no-scope")
        h0 = {"Authorization": f"Bearer {token0}"}
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=h0)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])
        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=h0)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")

        read_only = """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Acme/Board"]
project.read: r
"""
        token, _ = self.create_token(read_only, name="proj-read")
        h = {"Authorization": f"Bearer {token}"}
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["items"]), 1)
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=h,
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 403)

        scoped = """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Other/1"]
project.issue.add: w
"""
        token2, _ = self.create_token(scoped, name="proj-scoped")
        self._create_issue()
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers={"Authorization": f"Bearer {token2}"},
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 403)

        # Есть проект, но нет repos — добавление ишуя запрещено.
        no_repos = """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Acme/Board"]
project.issue.add: w
"""
        token4, _ = self.create_token(no_repos, name="proj-no-repos")
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers={"Authorization": f"Bearer {token4}"},
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 403)

        # Есть repo, но нет projects — добавление ишуя запрещено.
        no_projects = """
expiresAt: 2099-01-01T00:00:00Z
repos: ["Acme/app"]
project.issue.add: w
"""
        token5, _ = self.create_token(no_projects, name="proj-missing-scope")
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers={"Authorization": f"Bearer {token5}"},
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 403)

        by_title = """
expiresAt: 2099-01-01T00:00:00Z
projects: ["Acme/Board"]
repos: ["Acme/app"]
project.issue.add: w
"""
        token3, _ = self.create_token(by_title, name="proj-title")
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers={"Authorization": f"Bearer {token3}"},
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 200, r.text)


    def _mgmt_headers(self, projects, actions=None, *, name="mgmt"):
        if actions is None:
            actions = {
                "project.read": "r",
                "project.create": "w",
                "project.update": "w",
                "project.delete": "w",
                "project.column.create": "w",
                "project.column.update": "w",
                "project.column.delete": "w",
                "project.column.move": "w",
                "project.column.default": "w",
            }
        lines = [
            "expiresAt: 2099-01-01T00:00:00Z",
            "projects: [" + ", ".join(f'"{item}"' for item in projects) + "]",
        ]
        lines.extend(f"{action}: {value}" for action, value in actions.items())
        token, _ = self.create_token("\n".join(lines) + "\n", name=name)
        return {"Authorization": f"Bearer {token}"}

    def test_project_and_column_management_lifecycle(self):
        headers = self._mgmt_headers(
            ["Acme/Board", "Acme/NewBoard", "Acme/2"]
        )
        r = self.client.post(
            "/api/v1/orgs/Acme/projects",
            headers=headers,
            json={
                "title": "NewBoard",
                "description": "Desc",
                "template_type": "basic_kanban",
                "card_type": "text_only",
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        self.assertEqual(created["id"], 2)
        self.assertEqual(created["owner"], "Acme")
        self.assertEqual(created["title"], "NewBoard")
        self.assertEqual(created["state"], "open")
        self.assertEqual(created["url"], "/Acme/-/projects/2")
        self.assertEqual(
            self.mock.last_project_create_form,
            {
                "title": "NewBoard",
                "content": "Desc",
                "template_type": "basic_kanban",
                "card_type": "text_only",
            },
        )
        self.assertIn("/Acme/-/projects/new", self.mock.web_paths)

        r = self.client.get("/api/v1/orgs/Acme/projects/2", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        board = r.json()
        self.assertEqual(board["title"], "NewBoard")
        self.assertEqual(board["state"], "open")
        self.assertEqual(
            [column["title"] for column in board["columns"]],
            ["Backlog", "To do", "In progress", "Done"],
        )
        self.assertTrue(board["columns"][0]["default"])
        self.assertFalse(board["columns"][1]["default"])
        self.assertIsNone(board["columns"][0]["color"])
        previous_default_id = board["columns"][0]["id"]

        r = self.client.post(
            "/api/v1/orgs/Acme/projects/2/columns",
            headers=headers,
            json={"title": "Review", "color": "#AABBCC"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        column = r.json()
        column_id = column["id"]
        self.assertEqual(column["title"], "Review")
        self.assertEqual(column["color"], "#aabbcc")
        self.assertFalse(column["default"])
        self.assertEqual(column["issues"], [])
        self.assertEqual(
            self.mock.last_column_form, {"title": "Review", "color": "#aabbcc"}
        )

        r = self.client.put(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}",
            headers=headers,
            json={"title": "QA", "color": "#AABBCC"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "QA")
        self.assertEqual(r.json()["color"], "#aabbcc")
        r = self.client.put(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}",
            headers=headers,
            json={"color": None},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "QA")
        self.assertIsNone(r.json()["color"])
        self.assertEqual(self.mock.last_column_form["color"], "")

        r = self.client.post(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}/default",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["default"])
        paths_before = len(self.mock.web_paths)
        r = self.client.post(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}/default",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(
            any(
                path.endswith(f"/columns/{column_id}/default")
                for path in self.mock.web_paths[paths_before:]
            )
        )
        r = self.client.get("/api/v1/orgs/Acme/projects/2", headers=headers)
        defaults = {
            item["id"]: item["default"] for item in r.json()["columns"]
        }
        self.assertTrue(defaults[column_id])
        self.assertFalse(defaults[previous_default_id])

        board = r.json()
        original_ids = [item["id"] for item in board["columns"]]
        reordered = list(reversed(original_ids))
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/2/columns/move",
            headers=headers,
            json={"column_ids": reordered},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [item["id"] for item in r.json()["columns"]], reordered
        )
        self.assertEqual(
            [item["sorting"] for item in r.json()["columns"]],
            list(range(len(reordered))),
        )
        self.assertEqual(
            self.mock.last_columns_move,
            {
                "columns": [
                    {"columnID": column_id, "sorting": index}
                    for index, column_id in enumerate(reordered)
                ]
            },
        )

        r = self.client.patch(
            "/api/v1/orgs/Acme/projects/2",
            headers=headers,
            json={
                "title": "RenamedBoard",
                "description": "New desc",
                "card_type": "text_only",
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "RenamedBoard")
        self.assertEqual(r.json()["state"], "open")
        self.assertEqual(
            self.mock.last_project_edit_form,
            {
                "title": "RenamedBoard",
                "content": "New desc",
                "card_type": "text_only",
            },
        )
        r = self.client.patch(
            "/api/v1/orgs/Acme/projects/2",
            headers=headers,
            json={"state": "closed"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "closed")
        r = self.client.get(
            "/api/v1/orgs/Acme/projects",
            headers=headers,
            params={"state": "closed"},
        )
        self.assertIn(2, [item["id"] for item in r.json()["items"]])
        r = self.client.get(
            "/api/v1/orgs/Acme/projects",
            headers=headers,
            params={"state": "open"},
        )
        self.assertNotIn(2, [item["id"] for item in r.json()["items"]])
        r = self.client.patch(
            "/api/v1/orgs/Acme/projects/2",
            headers=headers,
            json={"state": "open"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "open")

        r = self.client.delete(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}",
            headers=headers,
        )
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "CONFLICT")
        self.assertIn(
            column_id, [item["id"] for item in self.mock.projects[2]["columns"]]
        )
        r = self.client.post(
            f"/api/v1/orgs/Acme/projects/2/columns/{previous_default_id}/default",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.delete(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.json(),
            {"project_id": 2, "column_id": column_id, "deleted": True},
        )
        r = self.client.get("/api/v1/orgs/Acme/projects/2", headers=headers)
        self.assertNotIn(
            column_id, [item["id"] for item in r.json()["columns"]]
        )
        r = self.client.delete(
            f"/api/v1/orgs/Acme/projects/2/columns/{column_id}",
            headers=headers,
        )
        self.assertEqual(r.status_code, 404)

        r = self.client.delete(
            "/api/v1/orgs/Acme/projects/2", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"project_id": 2, "deleted": True})
        r = self.client.get("/api/v1/orgs/Acme/projects/2", headers=headers)
        self.assertEqual(r.status_code, 404)
        r = self.client.get(
            "/api/v1/orgs/Acme/projects",
            headers=headers,
            params={"state": "all"},
        )
        self.assertNotIn(2, [item["id"] for item in r.json()["items"]])

    def test_user_level_project_and_column_management(self):
        self.mock.add_project(
            "alice", 2, "AliceBoard", [(1, "Todo"), (2, "Done")]
        )
        headers = self._mgmt_headers(
            ["alice/AliceBoard", "alice/NewAlice", "alice/2", "alice/3"]
        )
        r = self.client.post(
            "/api/v1/users/alice/projects",
            headers=headers,
            json={"title": "NewAlice", "template_type": "none"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        project = r.json()
        self.assertEqual(project["id"], 3)
        self.assertEqual(project["owner"], "alice")
        self.assertIn("/alice/-/projects/new", self.mock.web_paths)

        r = self.client.post(
            "/api/v1/users/alice/projects/3/columns",
            headers=headers,
            json={"title": "Todo", "color": "#112233"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        column_id = r.json()["id"]
        self.assertEqual(r.json()["color"], "#112233")
        self.assertTrue(r.json()["default"])
        r = self.client.put(
            f"/api/v1/users/alice/projects/3/columns/{column_id}",
            headers=headers,
            json={"title": "Done"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "Done")
        r = self.client.patch(
            "/api/v1/users/alice/projects/3",
            headers=headers,
            json={"state": "closed"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["state"], "closed")
        r = self.client.delete(
            "/api/v1/users/alice/projects/3", headers=headers
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        self.assertEqual(
            self.client.get(
                "/api/v1/users/alice/projects/3", headers=headers
            ).status_code,
            404,
        )

    def test_project_management_claims_and_allowlist(self):
        self.mock.add_project("Acme", 2, "SecretBoard", [(1, "Todo")])
        # No claim: create is denied even if the title matches the allowlist.
        no_create = self._mgmt_headers(
            ["Acme/NewBoard"],
            actions={"project.read": "r"},
            name="no-create",
        )
        r = self.client.post(
            "/api/v1/orgs/Acme/projects",
            headers=no_create,
            json={"title": "NewBoard"},
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "PERMISSION_DENIED")
        self.assertNotIn("/Acme/-/projects/new", self.mock.web_paths)

        # Create claim present but the new title is outside the allowlist.
        wrong_title = self._mgmt_headers(["Acme/OtherTitle"], name="wrong-title")
        r = self.client.post(
            "/api/v1/orgs/Acme/projects",
            headers=wrong_title,
            json={"title": "NewBoard"},
        )
        self.assertEqual(r.status_code, 403)
        self.assertNotIn("/Acme/-/projects/new", self.mock.web_paths)

        # Wildcard allowlist permits creation by title.
        wildcard = self._mgmt_headers(["Acme/*"], name="wildcard")
        r = self.client.post(
            "/api/v1/orgs/Acme/projects",
            headers=wildcard,
            json={"title": "WildBoard"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        wild_id = r.json()["id"]

        # Project 2 is outside the allowlist for the Board-only token.
        board_only = self._mgmt_headers(["Acme/Board"], name="board-only")
        for method, path, payload in (
            ("patch", "/api/v1/orgs/Acme/projects/2", {"state": "closed"}),
            ("delete", "/api/v1/orgs/Acme/projects/2", None),
            (
                "post",
                "/api/v1/orgs/Acme/projects/2/columns",
                {"title": "X"},
            ),
            (
                "put",
                "/api/v1/orgs/Acme/projects/2/columns/1",
                {"title": "X"},
            ),
            ("delete", "/api/v1/orgs/Acme/projects/2/columns/1", None),
            (
                "post",
                "/api/v1/orgs/Acme/projects/2/columns/1/default",
                None,
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/2/columns/move",
                {"column_ids": [1]},
            ),
        ):
            kwargs = {"headers": board_only}
            if payload is not None:
                kwargs["json"] = payload
            r = getattr(self.client, method)(path, **kwargs)
            self.assertEqual(r.status_code, 403, (method, path, r.text))
        self.assertEqual(self.mock.projects[2]["state"], "open")
        self.assertEqual(len(self.mock.projects[2]["columns"]), 1)

        # Missing individual column/project claims.
        read_only = self._mgmt_headers(
            ["Acme/Board"],
            actions={"project.read": "r"},
            name="read-only-mgmt",
        )
        for method, path, payload in (
            ("patch", "/api/v1/orgs/Acme/projects/1", {"title": "X"}),
            ("delete", "/api/v1/orgs/Acme/projects/1", None),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns",
                {"title": "X"},
            ),
            (
                "put",
                "/api/v1/orgs/Acme/projects/1/columns/1",
                {"title": "X"},
            ),
            ("delete", "/api/v1/orgs/Acme/projects/1/columns/1", None),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns/1/default",
                None,
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns/move",
                {"column_ids": [2, 1]},
            ),
        ):
            kwargs = {"headers": read_only}
            if payload is not None:
                kwargs["json"] = payload
            r = getattr(self.client, method)(path, **kwargs)
            self.assertEqual(r.status_code, 403, (method, path, r.text))
        self.assertEqual(self.mock.projects[1]["title"], "Board")
        self.assertEqual(
            [c["id"] for c in self.mock.projects[1]["columns"]], [1, 2]
        )

        # Cleanup created wildcard project through the API.
        r = self.client.delete(
            f"/api/v1/orgs/Acme/projects/{wild_id}", headers=wildcard
        )
        self.assertEqual(r.status_code, 200, r.text)

    def test_project_management_validation(self):
        headers = self._mgmt_headers(["Acme/*"], name="validation")
        bad_requests = (
            ("post", "/api/v1/orgs/Acme/projects", {"title": "   "}),
            (
                "post",
                "/api/v1/orgs/Acme/projects",
                {"title": "X", "template_type": "unknown"},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns",
                {"title": "X", "color": "#zzzzzz"},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns",
                {"title": "X", "color": "#abc"},
            ),
            (
                "put",
                "/api/v1/orgs/Acme/projects/1/columns/1",
                {"color": "red"},
            ),
        )
        for method, path, payload in bad_requests:
            r = getattr(self.client, method)(
                path, headers=headers, json=payload
            )
            self.assertEqual(r.status_code, 400, (path, r.text))

        for method, path, payload in (
            ("patch", "/api/v1/orgs/Acme/projects/1", {}),
            ("patch", "/api/v1/orgs/Acme/projects/1", {"title": None}),
            ("put", "/api/v1/orgs/Acme/projects/1/columns/1", {}),
            (
                "put",
                "/api/v1/orgs/Acme/projects/1/columns/1",
                {"title": None},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns/move",
                {"column_ids": [1, 1]},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns/move",
                {"column_ids": [1]},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/columns/move",
                {"column_ids": [1, 99]},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/0/columns",
                {"title": "X"},
            ),
            (
                "put",
                "/api/v1/orgs/Acme/projects/1/columns/0",
                {"title": "X"},
            ),
        ):
            r = getattr(self.client, method)(
                path, headers=headers, json=payload
            )
            self.assertEqual(r.status_code, 400, (path, payload, r.text))
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/columns/move",
            headers=headers,
            json={"column_ids": []},
        )
        self.assertEqual(r.status_code, 400)

    def test_project_management_unconfirmed_upstream_operations(self):
        headers = self._mgmt_headers(["Acme/*"], name="failures")
        cases = (
            ("fail_project_create_silently", "post", "/api/v1/orgs/Acme/projects", {"title": "FailCreate"}),
            ("fail_project_edit_silently", "patch", "/api/v1/orgs/Acme/projects/1", {"title": "FailEdit"}),
            ("fail_project_status_silently", "patch", "/api/v1/orgs/Acme/projects/1", {"state": "closed"}),
            ("fail_column_create_silently", "post", "/api/v1/orgs/Acme/projects/1/columns", {"title": "FailCol"}),
            ("fail_column_edit_silently", "put", "/api/v1/orgs/Acme/projects/1/columns/1", {"title": "FailCol"}),
            ("fail_column_default_silently", "post", "/api/v1/orgs/Acme/projects/1/columns/2/default", None),
            ("fail_columns_move_silently", "post", "/api/v1/orgs/Acme/projects/1/columns/move", {"column_ids": [2, 1]}),
            ("fail_column_delete_silently", "delete", "/api/v1/orgs/Acme/projects/1/columns/2", None),
            ("fail_project_delete_silently", "delete", "/api/v1/orgs/Acme/projects/1", None),
        )
        for attr, method, path, payload in cases:
            with self.subTest(attr=attr):
                setattr(self.mock, attr, True)
                try:
                    kwargs = {"headers": headers}
                    if payload is not None:
                        kwargs["json"] = payload
                    r = getattr(self.client, method)(path, **kwargs)
                    self.assertEqual(r.status_code, 502, (attr, r.text))
                    self.assertEqual(
                        r.json()["error"]["code"], "UPSTREAM_ERROR"
                    )
                finally:
                    setattr(self.mock, attr, False)


class TestLimitsAndAudit(FEATestBase):
    rate_limit = 2
    max_body_bytes = 1024

    def test_rate_limit(self):
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.auth).status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.auth).status_code, 200
        )
        r = self.client.get("/api/v1/me", headers=self.auth)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")

    def test_body_limit_and_method_override_and_path(self):
        big = "x" * 2000
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": big},
        )
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        r = self.client.get(
            "/api/v1/healthz",
            headers={"X-HTTP-Method-Override": "POST"},
        )
        self.assertEqual(r.status_code, 400)
        r = self.client.get("/api/v1/healthz", headers={"Upgrade": "websocket"})
        self.assertEqual(r.status_code, 400)
        r = self.client.get(
            "/api/v1/repos/Acme/%2e%2e/issues", headers=self.auth
        )
        self.assertEqual(r.status_code, 400)

    def test_audit_has_no_secret(self):
        self.client.get("/api/v1/me", headers=self.auth)
        rows = self.db.list_audit(limit=10)
        self.assertTrue(rows)
        self.assertTrue(any(row["path"] == "/api/v1/me" for row in rows))
        dump = repr(rows)
        self.assertNotIn(self.token, dump)


class TestBodyLimit(FEATestBase):
    max_body_bytes = 1024

    def test_chunked_body_limit_and_invalid_content_length(self):
        headers = {**self.auth, "Content-Type": "application/json"}

        def big_chunks():
            yield b'{"title":"'
            yield b"x" * 2000
            yield b'"}'

        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=headers,
            content=big_chunks(),
        )
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")

        def small_chunks():
            yield b'{"title":"chunked ok"}'

        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=headers,
            content=small_chunks(),
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["title"], "chunked ok")

        for value, expected in (
            ("abc", 400),
            ("-1", 400),
            (str(self.max_body_bytes + 1), 413),
        ):
            r = self.client.post(
                "/api/v1/repos/Acme/app/issues",
                headers={**headers, "Content-Length": value},
                content=b"{}",
            )
            self.assertEqual(r.status_code, expected, (value, r.text))


class TestLoginRateLimit(FEATestBase):
    login_rate_limit = 2
    login_ip_rate_limit = 100

    def test_login_rate_limit_per_user_ignores_xff_and_audits(self):
        self.db.create_fea_user(
            username="ada",
            password_hash=hash_password("Password123!"),
            role="admin",
            must_change_password=False,
        )
        for _ in range(2):
            r = self.client.post(
                "/api/v1/auth/login",
                json={"username": "ada", "password": "wrong"},
            )
            self.assertEqual(r.status_code, 401)

        r = self.client.post(
            "/api/v1/auth/login",
            json={"username": "ada", "password": "wrong"},
        )
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")
        self.assertGreaterEqual(int(r.headers["retry-after"]), 1)

        # Case-insensitive username and X-Forwarded-For do not bypass the limit.
        r = self.client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.9"},
            json={"username": "ADA", "password": "wrong"},
        )
        self.assertEqual(r.status_code, 429)

        # A different username has its own bucket.
        r = self.client.post(
            "/api/v1/auth/login",
            json={"username": "bob", "password": "wrong"},
        )
        self.assertEqual(r.status_code, 401)

        carol = self.db.create_fea_user(
            username="carol",
            password_hash=hash_password("Password123!"),
            role="user",
            must_change_password=False,
        )
        r = self.client.post(
            "/api/v1/auth/login",
            json={"username": "carol", "password": "Password123!"},
        )
        self.assertEqual(r.status_code, 200, r.text)

        rows = self.db.list_audit(limit=50)
        login_rows = [
            row for row in rows if row["path"] == "/api/v1/auth/login"
        ]
        self.assertTrue(
            any(
                row["actor_id"] == "fea_login:ada" and row["status"] == 401
                for row in login_rows
            )
        )
        self.assertTrue(
            any(
                row["actor_id"] == "fea_login:ada" and row["status"] == 429
                for row in login_rows
            )
        )
        self.assertTrue(
            any(
                row["actor_id"] == f"fea_user:{carol['id']}"
                and row["status"] == 200
                for row in login_rows
            )
        )
        dump = json.dumps(rows, ensure_ascii=False)
        self.assertNotIn("wrong", dump)
        self.assertNotIn("Password123!", dump)

    def test_login_ip_rate_limit_across_usernames(self):
        self.app.state.fea.settings.login_rate_limit = 100
        self.app.state.fea.settings.login_ip_rate_limit = 2
        self.app.state.fea.limiter.reset()
        for username in ("u1", "u2"):
            r = self.client.post(
                "/api/v1/auth/login",
                json={"username": username, "password": "wrong"},
            )
            self.assertEqual(r.status_code, 401)
        r = self.client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "198.51.100.7"},
            json={"username": "u3", "password": "wrong"},
        )
        self.assertEqual(r.status_code, 429)
        self.assertIn("retry-after", r.headers)


class TestControlApiRateLimit(FEATestBase):
    rate_limit = 2

    def test_control_api_jwt_and_cookie_rate_limit(self):
        self.db.create_fea_user(
            username="ada",
            password_hash=hash_password("Password123!"),
            role="admin",
            must_change_password=False,
        )
        client = TestClient(self.app)
        try:
            r = client.post(
                "/api/v1/auth/login",
                json={"username": "ada", "password": "Password123!"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            jwt = r.json()["access_token"]
            jwt_headers = {"Authorization": f"Bearer {jwt}"}
            for _ in range(2):
                self.assertEqual(
                    client.get("/api/v1/tokens", headers=jwt_headers).status_code,
                    200,
                )
            r = client.get("/api/v1/tokens", headers=jwt_headers)
            self.assertEqual(r.status_code, 429)
            self.assertGreaterEqual(int(r.headers["retry-after"]), 1)

            # Cookie session shares the same per-user bucket.
            self.app.state.fea.limiter.reset()
            for _ in range(2):
                self.assertEqual(
                    client.get("/api/v1/tokens").status_code, 200
                )
            r = client.get("/api/v1/tokens")
            self.assertEqual(r.status_code, 429)
            self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
