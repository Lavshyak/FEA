from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._memory_conn: sqlite3.Connection | None = None
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self.path == ":memory:":
            if self._memory_conn is None:
                self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._memory_conn.row_factory = sqlite3.Row
            return self._memory_conn
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS forgejo_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    base_url TEXT NOT NULL,
                    username TEXT NOT NULL,
                    session_ciphertext TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tokens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL CHECK (kind IN ('action', 'control')),
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    token_prefix TEXT NOT NULL DEFAULT '',
                    token_hash TEXT NOT NULL DEFAULT '',
                    claims_yaml TEXT NOT NULL,
                    owner TEXT NOT NULL DEFAULT 'cli',
                    forgejo_user_id INTEGER REFERENCES forgejo_users(id),
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    last_used_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_tokens_kind ON tokens(kind);

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    token_id INTEGER,
                    actor_id TEXT,
                    action TEXT,
                    resource TEXT,
                    method TEXT,
                    path TEXT,
                    outcome TEXT,
                    status INTEGER,
                    error_code TEXT,
                    latency_ms INTEGER,
                    ip TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
                """
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    # ---- forgejo users -------------------------------------------------

    def create_forgejo_user(
        self,
        base_url: str,
        username: str,
        session_ciphertext: str,
        expires_at: str | None = None,
        status: str = "active",
    ) -> dict[str, Any]:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO forgejo_users
                    (base_url, username, session_ciphertext, status, expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (base_url, username, session_ciphertext, status, expires_at, now, now),
            )
            conn.commit()
            return self.get_forgejo_user(int(cur.lastrowid))  # type: ignore[return-value]
        finally:
            if self.path != ":memory:":
                conn.close()

    def get_forgejo_user(self, user_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM forgejo_users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None
        finally:
            if self.path != ":memory:":
                conn.close()

    def list_forgejo_users(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM forgejo_users ORDER BY id").fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_forgejo_session(self, user_id: int, session_ciphertext: str) -> None:
        now = iso(utcnow())
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE forgejo_users SET session_ciphertext = ?, updated_at = ? WHERE id = ?",
                (session_ciphertext, now, user_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def set_forgejo_user_status(self, user_id: int, status: str) -> None:
        now = iso(utcnow())
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE forgejo_users SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, user_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def touch_forgejo_user(self, user_id: int) -> None:
        now = iso(utcnow())
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE forgejo_users SET updated_at = ? WHERE id = ?",
                (now, user_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    # ---- tokens --------------------------------------------------------

    def create_token(
        self,
        *,
        kind: str,
        name: str,
        description: str,
        claims_yaml: str,
        owner: str,
        forgejo_user_id: int | None,
        expires_at: str,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO tokens
                    (kind, name, description, claims_yaml, owner, forgejo_user_id,
                     created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (kind, name, description, claims_yaml, owner, forgejo_user_id, now, expires_at),
            )
            conn.commit()
            return self.get_token(int(cur.lastrowid))  # type: ignore[return-value]
        finally:
            if self.path != ":memory:":
                conn.close()

    def set_token_secret(self, token_id: int, token_prefix: str, token_hash: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE tokens SET token_prefix = ?, token_hash = ? WHERE id = ?",
                (token_prefix, token_hash, token_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def get_token(self, token_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
            return dict(row) if row else None
        finally:
            if self.path != ":memory:":
                conn.close()

    def list_tokens(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM tokens ORDER BY id").fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.path != ":memory:":
                conn.close()

    def revoke_token(self, token_id: int) -> bool:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (now, token_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            if self.path != ":memory:":
                conn.close()

    def reissue_token_secret(self, token_id: int, token_prefix: str, token_hash: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE tokens
                SET token_prefix = ?, token_hash = ?, revoked_at = NULL, last_used_at = NULL
                WHERE id = ?
                """,
                (token_prefix, token_hash, token_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_token_secret_and_claims(
        self,
        token_id: int,
        *,
        claims_yaml: str,
        expires_at: str,
        token_prefix: str,
        token_hash: str,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE tokens
                SET claims_yaml = ?, expires_at = ?, token_prefix = ?, token_hash = ?,
                    revoked_at = NULL, last_used_at = NULL
                WHERE id = ?
                """,
                (claims_yaml, expires_at, token_prefix, token_hash, token_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def touch_token_last_used(self, token_id: int) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE tokens SET last_used_at = ? WHERE id = ?",
                (iso(utcnow()), token_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    # ---- audit ---------------------------------------------------------

    def add_audit(
        self,
        *,
        token_id: int | None,
        actor_id: str | None,
        action: str | None,
        resource: str | None,
        method: str,
        path: str,
        outcome: str,
        status: int,
        error_code: str | None,
        latency_ms: int,
        ip: str | None,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO audit_log
                    (ts, token_id, actor_id, action, resource, method, path,
                     outcome, status, error_code, latency_ms, ip)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    iso(utcnow()),
                    token_id,
                    actor_id,
                    action,
                    resource,
                    method,
                    path,
                    outcome,
                    status,
                    error_code,
                    latency_ms,
                    ip,
                ),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.path != ":memory:":
                conn.close()
