from __future__ import annotations

import sqlite3
import threading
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
        self._memory_lock = threading.RLock()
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
                CREATE TABLE IF NOT EXISTS fea_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
                    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_login_at TEXT
                );

                CREATE TABLE IF NOT EXISTS forgejo_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    base_url TEXT NOT NULL,
                    username TEXT NOT NULL,
                    session_ciphertext TEXT NOT NULL,
                    pat_ciphertext TEXT,
                    pat_checked_at TEXT,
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
                    owner_user_id INTEGER REFERENCES fea_users(id),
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

                CREATE TABLE IF NOT EXISTS fea_sessions (
                    jti TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES fea_users(id),
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_fea_sessions_user
                    ON fea_sessions(user_id);
                """
            )
            token_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(tokens)").fetchall()
            }
            if "owner_user_id" not in token_columns:
                conn.execute(
                    "ALTER TABLE tokens ADD COLUMN owner_user_id INTEGER REFERENCES fea_users(id)"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tokens_owner_user ON tokens(owner_user_id)"
            )
            forgejo_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(forgejo_users)").fetchall()
            }
            if "pat_ciphertext" not in forgejo_columns:
                conn.execute(
                    "ALTER TABLE forgejo_users ADD COLUMN pat_ciphertext TEXT"
                )
            if "pat_checked_at" not in forgejo_columns:
                conn.execute(
                    "ALTER TABLE forgejo_users ADD COLUMN pat_checked_at TEXT"
                )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    # ---- FEA users -----------------------------------------------------

    def create_fea_user(
        self,
        *,
        username: str,
        password_hash: str,
        role: str = "user",
        must_change_password: bool = True,
        status: str = "active",
    ) -> dict[str, Any]:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO fea_users
                    (username, password_hash, role, status, must_change_password,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    password_hash,
                    role,
                    status,
                    1 if must_change_password else 0,
                    now,
                    now,
                ),
            )
            conn.commit()
            return self.get_fea_user(int(cur.lastrowid))  # type: ignore[return-value]
        finally:
            if self.path != ":memory:":
                conn.close()

    def get_fea_user(self, user_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM fea_users WHERE id = ?", (user_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            if self.path != ":memory:":
                conn.close()

    def get_fea_user_by_username(self, username: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM fea_users WHERE username = ? COLLATE NOCASE",
                (username,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            if self.path != ":memory:":
                conn.close()

    def list_fea_users(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM fea_users ORDER BY id").fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.path != ":memory:":
                conn.close()

    def count_fea_users(self) -> int:
        conn = self._connect()
        try:
            row = conn.execute("SELECT COUNT(*) AS n FROM fea_users").fetchone()
            return int(row["n"]) if row else 0
        finally:
            if self.path != ":memory:":
                conn.close()

    def count_active_admins(self) -> int:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM fea_users WHERE role = 'admin' AND status = 'active'"
            ).fetchone()
            return int(row["n"]) if row else 0
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_fea_user(
        self,
        user_id: int,
        *,
        role: str | None = None,
        status: str | None = None,
        must_change_password: bool | None = None,
        password_hash: str | None = None,
        last_login_at: str | None = None,
    ) -> dict[str, Any] | None:
        fields: list[str] = []
        values: list[Any] = []
        if role is not None:
            fields.append("role = ?")
            values.append(role)
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if must_change_password is not None:
            fields.append("must_change_password = ?")
            values.append(1 if must_change_password else 0)
        if password_hash is not None:
            fields.append("password_hash = ?")
            values.append(password_hash)
        if last_login_at is not None:
            fields.append("last_login_at = ?")
            values.append(last_login_at)
        if not fields:
            return self.get_fea_user(user_id)
        fields.append("updated_at = ?")
        values.append(iso(utcnow()))
        values.append(user_id)
        now = iso(utcnow())
        revoke_sessions = (
            password_hash is not None
            or status == "disabled"
            or role is not None
        )
        conn = self._connect()
        try:
            conn.execute(
                f"UPDATE fea_users SET {', '.join(fields)} WHERE id = ?", values
            )
            if revoke_sessions:
                conn.execute(
                    """
                    UPDATE fea_sessions
                    SET revoked_at = COALESCE(revoked_at, ?)
                    WHERE user_id = ? AND revoked_at IS NULL
                    """,
                    (now, user_id),
                )
            conn.commit()
            return self.get_fea_user(user_id)
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_fea_user_protecting_admins(
        self,
        user_id: int,
        *,
        role: str | None = None,
        status: str | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        """Atomically change role/status without removing the last active admin.

        Returns (outcome, user) where outcome is "updated", "not_found" or
        "conflict". The count and the update run in one BEGIN IMMEDIATE
        transaction, so concurrent requests cannot demote/disable both of the
        last two active administrators.
        """
        now = iso(utcnow())
        conn = self._connect()
        memory_guard = self._memory_lock if self.path == ":memory:" else None
        if memory_guard is not None:
            memory_guard.acquire()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM fea_users WHERE id = ?", (user_id,)
            ).fetchone()
            if row is None:
                conn.rollback()
                return "not_found", None
            target = dict(row)
            new_role = target["role"] if role is None else role
            new_status = target["status"] if status is None else status
            removing_active_admin = (
                target["role"] == "admin"
                and target["status"] == "active"
                and (
                    (target["role"] == "admin" and new_role != "admin")
                    or (target["status"] == "active" and new_status != "active")
                )
            )
            if removing_active_admin:
                count_row = conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM fea_users
                    WHERE role = 'admin' AND status = 'active'
                    """
                ).fetchone()
                if count_row is not None and int(count_row["n"]) <= 1:
                    conn.rollback()
                    return "conflict", target
            fields: list[str] = []
            values: list[Any] = []
            if role is not None:
                fields.append("role = ?")
                values.append(role)
            if status is not None:
                fields.append("status = ?")
                values.append(status)
            if fields:
                fields.append("updated_at = ?")
                values.append(now)
                values.append(user_id)
                conn.execute(
                    f"UPDATE fea_users SET {', '.join(fields)} WHERE id = ?",
                    values,
                )
                if role is not None or new_status == "disabled":
                    conn.execute(
                        """
                        UPDATE fea_sessions
                        SET revoked_at = COALESCE(revoked_at, ?)
                        WHERE user_id = ? AND revoked_at IS NULL
                        """,
                        (now, user_id),
                    )
            conn.commit()
            fresh = conn.execute(
                "SELECT * FROM fea_users WHERE id = ?", (user_id,)
            ).fetchone()
            return "updated", (dict(fresh) if fresh else target)
        except Exception:
            conn.rollback()
            raise
        finally:
            if memory_guard is not None:
                memory_guard.release()
            if self.path != ":memory:":
                conn.close()

    # ---- FEA user sessions (JWT jti) -----------------------------------

    def create_fea_session(
        self, jti: str, user_id: int, expires_at: str
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO fea_sessions (jti, user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (jti, user_id, iso(utcnow()), expires_at),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def get_fea_session(self, jti: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM fea_sessions WHERE jti = ?", (jti,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            if self.path != ":memory:":
                conn.close()

    def extend_fea_session(self, jti: str, expires_at: str) -> bool:
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                UPDATE fea_sessions
                SET expires_at = ?
                WHERE jti = ? AND revoked_at IS NULL
                """,
                (expires_at, jti),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            if self.path != ":memory:":
                conn.close()

    def revoke_fea_session(self, jti: str) -> bool:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                UPDATE fea_sessions
                SET revoked_at = COALESCE(revoked_at, ?)
                WHERE jti = ? AND revoked_at IS NULL
                """,
                (now, jti),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            if self.path != ":memory:":
                conn.close()

    def revoke_fea_sessions_for_user(self, user_id: int) -> int:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                UPDATE fea_sessions
                SET revoked_at = COALESCE(revoked_at, ?)
                WHERE user_id = ? AND revoked_at IS NULL
                """,
                (now, user_id),
            )
            conn.commit()
            return cur.rowcount
        finally:
            if self.path != ":memory:":
                conn.close()

    def count_tokens_for_owner(self, owner_user_id: int) -> int:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM tokens WHERE owner_user_id = ?",
                (owner_user_id,),
            ).fetchone()
            return int(row["n"]) if row else 0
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

    def update_forgejo_credentials(
        self, user_id: int, username: str, session_ciphertext: str
    ) -> None:
        now = iso(utcnow())
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT username FROM forgejo_users WHERE id = ?", (user_id,)
            ).fetchone()
            username_changed = (
                existing is None
                or str(existing["username"]).lower() != username.lower()
            )
            if username_changed:
                conn.execute(
                    """
                    UPDATE forgejo_users
                    SET username = ?, session_ciphertext = ?, status = 'active',
                        pat_ciphertext = NULL, pat_checked_at = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (username, session_ciphertext, now, user_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE forgejo_users
                    SET username = ?, session_ciphertext = ?, status = 'active', updated_at = ?
                    WHERE id = ?
                    """,
                    (username, session_ciphertext, now, user_id),
                )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_forgejo_pat(
        self, user_id: int, pat_ciphertext: str, checked_at: str | None = None
    ) -> None:
        now = iso(utcnow())
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE forgejo_users
                SET pat_ciphertext = ?, pat_checked_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (pat_ciphertext, checked_at or now, now, user_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def clear_forgejo_pat(self, user_id: int) -> None:
        now = iso(utcnow())
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE forgejo_users
                SET pat_ciphertext = NULL, pat_checked_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (now, user_id),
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
        owner_user_id: int | None = None,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO tokens
                    (kind, name, description, claims_yaml, owner, forgejo_user_id,
                     owner_user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    kind,
                    name,
                    description,
                    claims_yaml,
                    owner,
                    forgejo_user_id,
                    owner_user_id,
                    now,
                    expires_at,
                ),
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

    def list_tokens(
        self,
        *,
        owner_user_id: int | None = None,
        kind: str | None = None,
        forgejo_user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        values: list[Any] = []
        if owner_user_id is not None:
            clauses.append("owner_user_id = ?")
            values.append(owner_user_id)
        if kind is not None:
            clauses.append("kind = ?")
            values.append(kind)
        if forgejo_user_id is not None:
            clauses.append("forgejo_user_id = ?")
            values.append(forgejo_user_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM tokens{where} ORDER BY id", values
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_token_claims(
        self, token_id: int, *, claims_yaml: str, expires_at: str
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE tokens SET claims_yaml = ?, expires_at = ? WHERE id = ?",
                (claims_yaml, expires_at, token_id),
            )
            conn.commit()
        finally:
            if self.path != ":memory:":
                conn.close()

    def update_token_meta(
        self,
        token_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        forgejo_user_id: int | None = None,
        update_forgejo_user: bool = False,
    ) -> None:
        fields: list[str] = []
        values: list[Any] = []
        if name is not None:
            fields.append("name = ?")
            values.append(name)
        if description is not None:
            fields.append("description = ?")
            values.append(description)
        if update_forgejo_user:
            fields.append("forgejo_user_id = ?")
            values.append(forgejo_user_id)
        if not fields:
            return
        values.append(token_id)
        conn = self._connect()
        try:
            conn.execute(
                f"UPDATE tokens SET {', '.join(fields)} WHERE id = ?", values
            )
            conn.commit()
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

    def delete_token(self, token_id: int) -> bool:
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM tokens WHERE id = ?", (token_id,))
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
