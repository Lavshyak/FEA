from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from fea.claims import (
    ACTION_KINDS,
    Claims,
    ClaimsValidationError,
    format_datetime,
    normalize_right_value,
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
        self.assertEqual(claims.rights, {"issue.read": "r", "issue.create": "w", "issue.update": "w"})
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

    def test_empty_resource_scopes_deny_all(self):
        claims = parse_claims(BASE)
        self.assertEqual(claims.repos, [])
        self.assertEqual(claims.projects, [])
        self.assertFalse(claims.allows_repo("Acme", "app"))
        self.assertFalse(claims.allows_project("Acme", 1, "Board"))
        self.assertFalse(claims.allows_project("Acme", 1))

    def test_bare_resource_patterns_are_rejected(self):
        future_ts = future()
        for key, value in (
            ("repos", '["app"]'),
            ("repos", '["/app"]'),
            ("repos", '["Acme/"]'),
            ("repos", '["Acme/ "]'),
            ("projects", '["Board"]'),
            ("projects", '["1"]'),
            ("projects", '["/1"]'),
            ("projects", '["Acme/"]'),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(ClaimsValidationError):
                    parse_claims(
                        f"expiresAt: {future_ts}\n{key}: {value}\nissue.read: r\n"
                    )

    def test_manually_constructed_bare_patterns_do_not_match(self):
        claims = Claims(
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            forgejo_api_version="17.0.4",
            repos=["app", "*"],
            projects=["Board", "1", "*"],
        )
        self.assertFalse(claims.allows_repo("Acme", "app"))
        self.assertFalse(claims.allows_project("Acme", 1, "Board"))
        # Явные шаблоны с owner/ работают как раньше.
        explicit = Claims(
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            forgejo_api_version="17.0.4",
            repos=["Acme/*"],
            projects=["Acme/*"],
        )
        self.assertTrue(explicit.allows_repo("Acme", "app"))
        self.assertTrue(explicit.allows_project("Acme", 1, "Board"))

    def test_has_any(self):
        claims = parse_claims(BASE)
        self.assertTrue(claims.has_any(("issue.read", "issue.delete"), "read"))
        self.assertFalse(claims.has_any(("issue.delete", "issue.comment.create"), "write"))

    def test_read_only_and_write_only_normalization(self):
        claims = parse_claims(
            f"""
expiresAt: {future()}
issue.read: w
issue.comment.read: rw
issue.label.read: r
project.read: w
project.issue.list: rw
issue.create: r
issue.delete: rw
issue.comment.create: x
issue.label.write: r
project.issue.add: rw
project.issue.remove: r
project.issue.move: w
issue.update: rw
"""
        )
        self.assertEqual(
            claims.rights,
            {
                "issue.comment.read": "r",
                "issue.label.read": "r",
                "project.issue.list": "r",
                "issue.delete": "w",
                "project.issue.add": "w",
                "project.issue.move": "w",
                "issue.update": "w",
            },
        )
        canonical = claims.canonical_yaml()
        self.assertNotIn("issue.read", canonical)
        self.assertNotIn("project.read", canonical)
        self.assertNotIn("issue.create", canonical)
        self.assertNotIn("project.issue.remove", canonical)
        self.assertIn("issue.comment.read: r", canonical)
        self.assertIn("issue.delete: w", canonical)
        self.assertIn("issue.update: w", canonical)
        # Повторный разбор канонического YAML стабилен.
        again = parse_claims(canonical)
        self.assertEqual(again.rights, claims.rights)

    def test_action_kinds_and_has_semantics(self):
        self.assertEqual(ACTION_KINDS["issue.read"], "read")
        self.assertEqual(ACTION_KINDS["issue.create"], "write")
        self.assertEqual(ACTION_KINDS["issue.update"], "write")
        # Даже при ручном конструировании claims бессмысленные права не действуют.
        claims = Claims(
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            forgejo_api_version="17.0.4",
            rights={
                "issue.read": "w",
                "issue.create": "r",
                "issue.delete": "rw",
                "issue.update": "rw",
            },
        )
        self.assertFalse(claims.has("issue.read", "read"))
        self.assertFalse(claims.has("issue.read", "write"))
        self.assertFalse(claims.has("issue.create", "read"))
        self.assertFalse(claims.has("issue.create", "write"))
        self.assertTrue(claims.has("issue.delete", "write"))
        self.assertFalse(claims.has("issue.delete", "read"))
        self.assertTrue(claims.has("issue.update", "write"))
        self.assertFalse(claims.has("issue.update", "read"))
        with self.assertRaises(ValueError):
            claims.has("issue.read", "execute")

    def test_project_management_claim_categories(self):
        for action in (
            "project.create",
            "project.update",
            "project.delete",
            "project.column.create",
            "project.column.update",
            "project.column.delete",
            "project.column.move",
            "project.column.default",
        ):
            self.assertEqual(ACTION_KINDS[action], "write")
            self.assertEqual(normalize_right_value(action, "w"), "w")
            self.assertEqual(normalize_right_value(action, "rw"), "w")
            self.assertIsNone(normalize_right_value(action, "r"))
            self.assertIsNone(normalize_right_value(action, "x"))
        self.assertEqual(ACTION_KINDS["project.read"], "read")
        claims = parse_claims(
            f"""
expiresAt: {future()}
project.create: r
project.update: rw
project.column.move: x
project.column.default: w
"""
        )
        self.assertEqual(
            claims.rights,
            {
                "project.update": "w",
                "project.column.default": "w",
            },
        )

    def test_normalize_right_value(self):
        self.assertEqual(normalize_right_value("issue.read", "r"), "r")
        self.assertEqual(normalize_right_value("issue.read", "rw"), "r")
        self.assertIsNone(normalize_right_value("issue.read", "w"))
        self.assertIsNone(normalize_right_value("issue.read", "x"))
        self.assertEqual(normalize_right_value("issue.create", "w"), "w")
        self.assertEqual(normalize_right_value("issue.create", "rw"), "w")
        self.assertIsNone(normalize_right_value("issue.create", "r"))
        self.assertEqual(normalize_right_value("issue.update", "w"), "w")
        self.assertEqual(normalize_right_value("issue.update", "rw"), "w")
        self.assertIsNone(normalize_right_value("issue.update", "r"))
        self.assertIsNone(normalize_right_value("issue.update", "x"))


if __name__ == "__main__":
    unittest.main()
