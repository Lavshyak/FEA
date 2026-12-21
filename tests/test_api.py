from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from fea.app import create_app
from fea.claims import parse_claims
from fea.config import Settings
from fea.crypto import build_token, encrypt_json, generate_secret, hash_secret
from fea.db import Database, iso
from fea.forgejo.web import verify_cookie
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
project.issue.list: r
project.issue.add: w
project.issue.remove: w
project.issue.move: w
"""


class FEATestBase(unittest.TestCase):
    claims_yaml = DEFAULT_CLAIMS
    extra_claims: list[str] = []
    rate_limit = 1000
    max_body_bytes = 1048576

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
            encryption_key="ab" * 32,
            default_rate_limit=self.rate_limit,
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

    def test_expired_session_returns_503_and_marks_user(self):
        self.mock.session_valid = False
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["code"], "UPSTREAM_SESSION_EXPIRED")
        user = self.db.get_forgejo_user(int(self.fj_user["id"]))
        self.assertEqual(user["status"], "expired")
        r2 = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r2.status_code, 503)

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


if __name__ == "__main__":
    unittest.main()
