from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from fea.claims import (
    ClaimsValidationError,
    format_datetime,
    parse_claims,
)


def future(days: int = 365) -> str:
    return format_datetime(datetime.now(timezone.utc) + timedelta(days=days))


BASE = f"""
expiresAt: {future()}
forgejoAPIVersion: "17.0.4"
issue.read: r
issue.create: w
issue.update: rw
project.issue.remove: x
"""


class TestClaims(unittest.TestCase):
    def test_valid_canonical_sparse_yaml(self):
        claims = parse_claims(BASE)
        self.assertEqual(claims.rights, {"issue.read": "r", "issue.create": "w", "issue.update": "rw"})
        canonical = claims.canonical_yaml()
        self.assertNotIn("project.issue.remove", canonical)
        self.assertIn("issue.read: r", canonical)
        self.assertIn("forgejoAPIVersion: 17.0.4", canonical)
        # Re-parsing canonical YAML gives same rights.
        again = parse_claims(canonical)
        self.assertEqual(again.rights, claims.rights)
        self.assertEqual(again.expires_at, claims.expires_at)

    def test_dotnet_seven_digit_fraction_and_offset(self):
        yaml_text = """
expiresAt: 2099-03-01T03:00:00.1234567+03:00
forgejoAPIVersion: "17.0.4"
issue.read: r
"""
        claims = parse_claims(yaml_text)
        self.assertEqual(claims.expires_at, datetime(2099, 3, 1, 0, 0, 0, 123456, tzinfo=timezone.utc))
        self.assertEqual(
            claims.canonical_dict()["expiresAt"], "2099-03-01T00:00:00.123456Z"
        )

    def test_missing_version_defaults(self):
        claims = parse_claims(
            f"expiresAt: {future()}\nissue.read: r\n",
            default_forgejo_version="17.0.4",
        )
        self.assertEqual(claims.forgejo_api_version, "17.0.4")

    def test_errors(self):
        future_ts = future()
        bad_cases = [
            "",
            "not: [a mapping",
            f"issue.read: r\n",  # missing expiresAt
            f"expiresAt: {future_ts}\nunknown.claim: r\n",
            f"expiresAt: {future_ts}\nissue.read: read\n",
            f"expiresAt: {future_ts}\nissue.read: R\n",
            f"expiresAt: {future_ts}\nissue.read: r\nissue.read: w\n",  # duplicate
            f"expiresAt: {future_ts}\nrepos: not-a-list\n",
            f"expiresAt: {future_ts}\nrepos: [1]\n",
            f"expiresAt: {future_ts}\nforgejoAPIVersion: 17\n",
            f"expiresAt: {future_ts}\nforgejoAPIVersion: nope\n",
            "expiresAt: 2020-01-01T00:00:00Z\nissue.read: r\n",  # past
            "expiresAt: 2099-01-01T00:00:00\nissue.read: r\n",  # no timezone
            "expiresAt: 01.01.2099\nissue.read: r\n",
            f"expiresAt: {future_ts}\n1: r\n",
            f"expiresAt: {future_ts}\n- r\n",
            f"base: &base\n  issue.read: r\nexpiresAt: {future_ts}\n",
            f"expiresAt: {future_ts}\nissue.read: *base\n",
        ]
        for text in bad_cases:
            with self.subTest(text=text):
                with self.assertRaises(ClaimsValidationError):
                    parse_claims(text)

    def test_scope_matching(self):
        claims = parse_claims(
            f"""
expiresAt: {future()}
repos: ["Acme/app", "Other/*"]
projects: ["Acme/Board", "Acme/2"]
issue.read: r
project.issue.add: w
"""
        )
        self.assertTrue(claims.allows_repo("Acme", "app"))
        self.assertTrue(claims.allows_repo("other", "anything"))
        self.assertFalse(claims.allows_repo("Acme", "secret"))
        self.assertTrue(claims.allows_project("Acme", 1, "Board"))
        self.assertTrue(claims.allows_project("Acme", 2, "Whatever"))
        self.assertFalse(claims.allows_project("Acme", 3, "Other"))
        self.assertTrue(claims.has("issue.read", "read"))
        self.assertFalse(claims.has("issue.read", "write"))
        self.assertTrue(claims.has("project.issue.add", "write"))

    def test_has_any(self):
        claims = parse_claims(BASE)
        self.assertTrue(claims.has_any(("issue.read", "issue.delete"), "read"))
        self.assertFalse(claims.has_any(("issue.delete", "issue.comment.create"), "write"))


if __name__ == "__main__":
    unittest.main()
