from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from fea import __version__
from fea.app import create_app
from fea.cli import main as cli_main
from fea.config import load_settings
from tests.mock_forgejo import MockForgejo, start_mock_forgejo


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.mock = MockForgejo(pat="test-pat")
        self.mock.add_repo("Acme", "app")
        self.mock.add_project("Acme", 1, "Board", [(1, "Backlog")])
        self.mock, self.server = start_mock_forgejo(self.mock)
        port = self.server.server_address[1]
        self.key_path = root / "cookie.key"
        self.key_path.write_text("cd" * 32 + "\n", encoding="utf-8")
        self.db_path = root / "fea.db"
        self.config_path = root / "config.yml"
        self.config_path.write_text(
            f"""
listen_addr: 127.0.0.1:18088
db_path: {self.db_path}
forgejo_base_url: http://127.0.0.1:{port}
forgejo_token: test-pat
forgejo_version: "17.0.4"
forgejo_mode: hybrid
encryption_key_file: {self.key_path}
default_rate_limit: 1000
request_timeout: 3
""",
            encoding="utf-8",
        )
        self.claims_path = root / "claims.yml"
        self.claims_path.write_text(
            """
expiresAt: 2099-01-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
repos: ["Acme/app"]
projects: ["Acme/1"]
issue.read: rw
issue.create: w
project.issue.add: w
""",
            encoding="utf-8",
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(["--config", str(self.config_path), *args])
        return code, out.getvalue(), err.getvalue()

    def extract_token(self, output: str) -> str:
        for line in output.splitlines():
            if line.startswith("fea_act_") or line.startswith("fea_ctl_"):
                return line.strip()
        self.fail(f"No token in CLI output: {output!r}")

    def test_add_forgejo_user_create_reissue_revoke_token(self):
        code, out, err = self.run_cli(
            "fj-user", "add", "--cookie", "session=valid-session"
        )
        self.assertEqual(code, 0, err)
        user = json.loads(out)
        self.assertEqual(user["username"], "bot")
        self.assertEqual(user["status"], "active")

        code, out, err = self.run_cli(
            "token",
            "create",
            "--name",
            "agent",
            "--owner",
            "agent-issues",
            "--forgejo-user",
            str(user["id"]),
            "--claims-file",
            str(self.claims_path),
        )
        self.assertEqual(code, 0, err)
        token = self.extract_token(out)
        self.assertNotIn("cookie", out.lower())

        settings = load_settings(str(self.config_path))
        app = create_app(settings)
        client = TestClient(app)
        try:
            h = {"Authorization": f"Bearer {token}"}
            self.assertEqual(client.get("/api/v1/me", headers=h).status_code, 200)
            self.assertEqual(
                client.post(
                    "/api/v1/repos/Acme/app/issues",
                    headers=h,
                    json={"title": "via cli token"},
                ).status_code,
                201,
            )
            # Add created issue to the project via the action token.
            r = client.post(
                "/api/v1/orgs/Acme/projects/1/issues",
                headers=h,
                json={"repo": "app", "issue_index": 1},
            )
            self.assertEqual(r.status_code, 200, r.text)

            # token list must not show the secret.
            code, out_list, _ = self.run_cli("token", "list")
            self.assertEqual(code, 0)
            self.assertIn("agent", out_list)
            self.assertNotIn(token, out_list)

            # Reissue: old secret fails immediately, new one works.
            token_id = int(out.splitlines()[0].split(":", 1)[1])
            code, out2, err = self.run_cli("token", "reissue", str(token_id))
            self.assertEqual(code, 0, err)
            new_token = self.extract_token(out2)
            self.assertNotEqual(token, new_token)
            self.assertEqual(client.get("/api/v1/me", headers=h).status_code, 401)
            h2 = {"Authorization": f"Bearer {new_token}"}
            self.assertEqual(client.get("/api/v1/me", headers=h2).status_code, 200)

            # Revoke: new secret stops working.
            code, _, err = self.run_cli("token", "revoke", str(token_id))
            self.assertEqual(code, 0, err)
            self.assertEqual(client.get("/api/v1/me", headers=h2).status_code, 401)

            code, audit_out, _ = self.run_cli("audit", "list")
            self.assertEqual(code, 0)
            self.assertIn("/api/v1/me", audit_out)
            self.assertNotIn(new_token, audit_out)
        finally:
            client.close()
            app.state.fea.api.close()

    def test_cli_fea_user_and_control_token(self):
        code, out, err = self.run_cli(
            "fea-user", "create", "--username", "alice",
            "--role", "admin", "--password", "InitialPass123!",
        )
        self.assertEqual(code, 0, err)
        created = json.loads(out)
        self.assertEqual(created["username"], "alice")
        self.assertEqual(created["role"], "admin")
        self.assertTrue(created["must_change_password"])
        alice_id = int(created["id"])

        code, out_list, _ = self.run_cli("fea-user", "list")
        self.assertEqual(code, 0)
        self.assertIn("alice", out_list)

        code, out_ctl, err = self.run_cli(
            "token", "create", "--kind", "control", "--name", "ctl-cli",
            "--fea-user", str(alice_id),
            "--claims-file", str(self.claims_path),
        )
        self.assertEqual(code, 0, err)
        control_token = self.extract_token(out_ctl)
        self.assertTrue(control_token.startswith("fea_ctl_"))

        # Control token requires a FEA user reference.
        code, _, err = self.run_cli(
            "token", "create", "--kind", "control", "--name", "bad-ctl",
            "--claims-file", str(self.claims_path),
        )
        self.assertEqual(code, 1)
        self.assertIn("--fea-user", err)

        settings = load_settings(str(self.config_path))
        app = create_app(settings)
        client = TestClient(app)
        try:
            ctl_headers = {"Authorization": f"Bearer {control_token}"}
            # Before changing the temporary password, control API is closed.
            r = client.get("/api/v1/tokens", headers=ctl_headers)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "PASSWORD_CHANGE_REQUIRED")

            r = client.post(
                "/api/v1/auth/login",
                json={"username": "alice", "password": "InitialPass123!"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            csrf = r.json()["csrf_token"]
            r = client.post(
                "/api/v1/auth/password",
                headers={"X-FEA-CSRF": csrf},
                json={
                    "current_password": "InitialPass123!",
                    "new_password": "ChangedPass456!",
                },
            )
            self.assertEqual(r.status_code, 200, r.text)

            r = client.get("/api/v1/tokens", headers=ctl_headers)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(
                [item["name"] for item in r.json()["items"]], ["ctl-cli"]
            )

            code, out_reset, err = self.run_cli(
                "fea-user", "reset-password", str(alice_id)
            )
            self.assertEqual(code, 0, err)
            reset = json.loads(out_reset)
            self.assertEqual(reset["fea_user_id"], alice_id)
            self.assertTrue(reset["temporary_password"])
            self.assertTrue(reset["must_change_password"])
        finally:
            client.close()
            app.state.fea.api.close()

    def test_invalid_cookie_is_rejected(self):
        self.mock.session_valid = False
        code, out, err = self.run_cli(
            "fj-user", "add", "--cookie", "session=wrong"
        )
        self.assertEqual(code, 1)
        self.assertIn("Cookie validation failed", err)

    def test_serve_does_not_trust_forwarded_headers(self):
        with patch("uvicorn.run") as run:
            code, _out, err = self.run_cli("serve")
        self.assertEqual(code, 0, err)
        self.assertTrue(run.called)
        self.assertIn(f"FEA {__version__} starting", err)
        kwargs = run.call_args.kwargs
        self.assertIs(kwargs.get("proxy_headers"), False)
        self.assertIsNone(kwargs.get("forwarded_allow_ips"))

    def test_cookie_operations_disabled_in_api_mode(self):
        api_config = Path(self.tmp.name) / "config-api.yml"
        api_config.write_text(
            self.config_path.read_text(encoding="utf-8").replace(
                "forgejo_mode: hybrid", "forgejo_mode: api"
            ),
            encoding="utf-8",
        )
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(
                [
                    "--config",
                    str(api_config),
                    "fj-user",
                    "add",
                    "--cookie",
                    "session=valid-session",
                ]
            )
        self.assertEqual(code, 1)
        self.assertIn("forgejo_mode=api", err.getvalue())

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(
                ["--config", str(api_config), "fj-user", "check", "1"]
            )
        self.assertEqual(code, 1)
        self.assertIn("forgejo_mode=api", err.getvalue())

    def test_invalid_claims_are_rejected(self):
        code, out, _ = self.run_cli(
            "fj-user", "add", "--cookie", "session=valid-session"
        )
        self.assertEqual(code, 0)
        user = json.loads(out)
        bad = Path(self.tmp.name) / "bad.yml"
        bad.write_text("expiresAt: 2099-01-01T00:00:00Z\nno.such.claim: r\n")
        code, out, err = self.run_cli(
            "token",
            "create",
            "--name",
            "bad",
            "--forgejo-user",
            str(user["id"]),
            "--claims-file",
            str(bad),
        )
        self.assertEqual(code, 1)
        self.assertIn("Invalid claims", err)

    def test_keygen(self):
        path = Path(self.tmp.name) / "new.key"
        code, out, err = self.run_cli("keygen", "--path", str(path))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(path.read_text().strip()), 64)
        code, _, _ = self.run_cli("keygen", "--path", str(path))
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
