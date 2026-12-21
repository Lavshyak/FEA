from __future__ import annotations

import unittest

from tests.test_api import FEATestBase


class TestForgejoModeApi(FEATestBase):
    forgejo_mode = "api"

    def test_api_mode_disables_web_adapter_projects_and_cookie_ops(self):
        self.assertIsNone(self.app.state.fea.web)

        # REST API adapter stays available.
        r = self.client.get("/api/v1/repos/Acme/app/issues", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": "API mode issue"},
        )
        self.assertEqual(r.status_code, 201, r.text)

        # Project endpoints (web adapter) are removed.
        for method, path, payload in (
            ("get", "/api/v1/orgs/Acme/projects", None),
            ("get", "/api/v1/orgs/Acme/projects/1", None),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/issues",
                {"repo": "app", "issue_index": 1},
            ),
            (
                "post",
                "/api/v1/orgs/Acme/projects/1/issues/1/move",
                {"repo": "app", "column_id": 2},
            ),
            ("get", "/api/v1/users/alice/projects", None),
        ):
            kwargs = {"headers": self.auth}
            if payload is not None:
                kwargs["json"] = payload
            r = getattr(self.client, method)(path, **kwargs)
            self.assertEqual(r.status_code, 404, (method, path, r.text))

        # Cookie management mutations are removed; listing stays available.
        r = self.client.post(
            "/api/v1/forgejo-users",
            headers=self.auth,
            json={"cookie": "session=valid-session"},
        )
        # GET /api/v1/forgejo-users still exists, so the remaining path
        # answers 405 instead of 404.
        self.assertEqual(r.status_code, 405)
        r = self.client.post(
            f"/api/v1/forgejo-users/{self.fj_user['id']}/cookie",
            headers=self.auth,
            json={"cookie": "session=valid-session"},
        )
        self.assertEqual(r.status_code, 404)
        r = self.client.post(
            f"/api/v1/forgejo-users/{self.fj_user['id']}/check",
            headers=self.auth,
        )
        self.assertEqual(r.status_code, 404)
        r = self.client.get("/api/v1/forgejo-users")
        self.assertEqual(r.status_code, 401)


class TestForgejoModeWeb(FEATestBase):
    forgejo_mode = "web"

    def test_web_mode_disables_rest_and_uses_web_adapter_for_projects(self):
        # REST issue/comment/label endpoints are removed.
        for method, path in (
            ("get", "/api/v1/repos/Acme/app/issues"),
            ("post", "/api/v1/repos/Acme/app/issues"),
            ("get", "/api/v1/repos/Acme/app/issues/1"),
            ("get", "/api/v1/repos/Acme/app/labels"),
            ("get", "/api/v1/repos/Acme/app/issues/1/comments"),
        ):
            r = getattr(self.client, method)(
                path, headers=self.auth, **({"json": {"title": "x"}} if method == "post" else {})
            )
            self.assertEqual(r.status_code, 404, (method, path, r.text))

        # Action token metadata still works.
        self.assertEqual(
            self.client.get("/api/v1/me", headers=self.auth).status_code, 200
        )

        # Project list and board work through the web adapter.
        r = self.client.get("/api/v1/orgs/Acme/projects", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [item["title"] for item in r.json()["items"]], ["Board"]
        )
        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)

        issue = self.mock.add_issue("Acme", "app", "Web issue")
        self.assertEqual(issue["id"], 1000)

        # Internal issue ID is resolved through web /issues/{index}/info.
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "Web issue")
        self.assertIn("/Acme/app/issues/1/info", self.mock.web_paths)
        self.assertIn("/Acme/app/issues/projects", self.mock.web_paths)
        self.assertEqual(
            self.mock.last_bind_form, {"id": ["1"], "issue_ids": ["1000"]}
        )

        r = self.client.get("/api/v1/orgs/Acme/projects/1", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [c["title"] for c in r.json()["columns"][0]["issues"]],
            ["Web issue"],
        )

        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues/1/move",
            headers=self.auth,
            json={"repo": "app", "column_id": 2},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["column_title"], "Doing")

        r = self.client.delete(
            "/api/v1/orgs/Acme/projects/1/issues/1",
            headers=self.auth,
            params={"repo": "app"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])

    def test_web_mode_rejects_pull_request_via_issue_info(self):
        self.mock.add_issue("Acme", "app", "A pull", pull_request=True)
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "INVALID_REQUEST")


class TestForgejoModeHybrid(FEATestBase):
    def test_hybrid_uses_api_for_issues_and_web_only_for_projects(self):
        r = self.client.post(
            "/api/v1/repos/Acme/app/issues",
            headers=self.auth,
            json={"title": "Hybrid issue"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        r = self.client.post(
            "/api/v1/orgs/Acme/projects/1/issues",
            headers=self.auth,
            json={"repo": "app", "issue_index": 1},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("/Acme/app/issues/1/info", self.mock.web_paths)


if __name__ == "__main__":
    unittest.main()
