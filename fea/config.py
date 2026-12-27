from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger("fea")

_ROOT_PATH_RE = re.compile(r"^/[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*$")


def normalize_forgejo_base_url(value: str) -> str:
    """Validate and normalize the Forgejo base URL (without /api/v1)."""
    raw = (value or "").strip().rstrip("/")
    if not (raw.startswith("http://") or raw.startswith("https://")):
        raise ValueError("forgejo_base_url must start with http:// or https://")
    # Accept a mistakenly copied API URL such as https://host/forgejo/api/v1.
    if raw.endswith("/api/v1"):
        raw = raw[: -len("/api/v1")].rstrip("/")
    return raw


def normalize_root_path(value: str | None) -> str:
    """Normalize public URL prefix (root path), e.g. '' or '/fea'."""
    raw = (value or "").strip()
    if not raw or raw == "/":
        return ""
    if not raw.startswith("/"):
        raw = "/" + raw
    raw = raw.rstrip("/")
    if not _ROOT_PATH_RE.match(raw):
        raise ValueError(
            "root_path must be a simple URL path like /fea "
            "(letters, digits, '-', '_', '.', '~', segments separated by '/')"
        )
    if any(segment in {".", ".."} for segment in raw.split("/")):
        raise ValueError("root_path must not contain '.' or '..' segments")
    return raw


@dataclass
class Settings:
    listen_addr: str = "127.0.0.1:8088"
    root_path: str = ""  # публичный URL-префикс, например /fea
    db_path: str = "./fea.db"
    forgejo_base_url: str = "http://127.0.0.1:3000"
    forgejo_token: str | None = None
    forgejo_version: str = "17.0.4"
    forgejo_mode: str = "hybrid"  # api | web | hybrid
    encryption_key_file: str = "./cookie.key"
    encryption_key: str | None = None
    max_body_bytes: int = 1048576
    max_response_bytes: int = 2097152
    default_rate_limit: int = 60  # requests per minute per token
    login_rate_limit: int = 10  # login attempts per minute per IP+username
    login_ip_rate_limit: int = 30  # login attempts per minute per IP
    request_timeout: float = 10.0
    audit_enabled: bool = True
    session_ttl_seconds: int = 604800  # 7 дней, скользящая сессия
    jwt_secret: str | None = None
    cookie_secure: bool = False
    primary_admin_username: str = "admin"

    def __post_init__(self) -> None:
        if self.forgejo_base_url:
            self.forgejo_base_url = normalize_forgejo_base_url(self.forgejo_base_url)
        self.session_ttl_seconds = max(30, int(self.session_ttl_seconds))

    @property
    def listen_host(self) -> str:
        if self.listen_addr.startswith("["):
            host, _, port = self.listen_addr[1:].partition("]:")
            return host
        host, _, port = self.listen_addr.rpartition(":")
        return host or "127.0.0.1"

    @property
    def listen_port(self) -> int:
        if self.listen_addr.startswith("["):
            _, _, port = self.listen_addr[1:].partition("]:")
            return int(port or 8088)
        _, sep, port = self.listen_addr.rpartition(":")
        return int(port) if sep else 8088

    def cookie_key_bytes(self) -> bytes:
        raw: bytes | None = None
        if self.encryption_key:
            raw = self.encryption_key.encode()
        elif self.encryption_key_file and Path(self.encryption_key_file).exists():
            raw = Path(self.encryption_key_file).read_bytes().strip()
        if raw is None:
            raise RuntimeError(
                "Encryption key is not configured: set FEA_ENCRYPTION_KEY or create encryption_key_file"
            )

        # Accept raw 32 bytes, 64-char hex, or base64 (with padding).
        import base64

        text = raw.decode("utf-8", errors="ignore").strip()
        if len(raw) == 32:
            return raw
        if len(text) == 64:
            try:
                return bytes.fromhex(text)
            except ValueError:
                pass
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                decoded = decoder(text)
                if len(decoded) == 32:
                    return decoded
            except Exception:
                continue
        raise RuntimeError("Encryption key must be 32 bytes (raw, hex or base64)")


ENV_MAP: dict[str, tuple[str, type]] = {
    "FEA_LISTEN_ADDR": ("listen_addr", str),
    "FEA_ROOT_PATH": ("root_path", str),
    "FEA_DB_PATH": ("db_path", str),
    "FEA_FORGEJO_BASE_URL": ("forgejo_base_url", str),
    "FEA_FORGEJO_TOKEN": ("forgejo_token", str),
    "FEA_FORGEJO_VERSION": ("forgejo_version", str),
    "FEA_FORGEJO_MODE": ("forgejo_mode", str),
    "FEA_ENCRYPTION_KEY_FILE": ("encryption_key_file", str),
    "FEA_ENCRYPTION_KEY": ("encryption_key", str),
    "FEA_MAX_BODY_BYTES": ("max_body_bytes", int),
    "FEA_MAX_RESPONSE_BYTES": ("max_response_bytes", int),
    "FEA_DEFAULT_RATE_LIMIT": ("default_rate_limit", int),
    "FEA_LOGIN_RATE_LIMIT": ("login_rate_limit", int),
    "FEA_LOGIN_IP_RATE_LIMIT": ("login_ip_rate_limit", int),
    "FEA_REQUEST_TIMEOUT": ("request_timeout", float),
    "FEA_AUDIT_ENABLED": ("audit_enabled", bool),
    "FEA_SESSION_TTL_SECONDS": ("session_ttl_seconds", int),
    "FEA_JWT_SECRET": ("jwt_secret", str),
    "FEA_COOKIE_SECURE": ("cookie_secure", bool),
    "FEA_PRIMARY_ADMIN_USERNAME": ("primary_admin_username", str),
}


def _coerce(value: Any, typ: type) -> Any:
    if typ is bool:
        if isinstance(value, bool):
            return value
        return str(value).lower() in {"1", "true", "yes", "on"}
    if typ is int:
        return int(value)
    if typ is float:
        return float(value)
    return str(value)


def load_settings(config_file: str | None = None) -> Settings:
    """Load settings from YAML (optional) and environment variables.

    Environment variables (FEA_*) override values from the YAML file.
    """
    data: dict[str, Any] = {}
    path = config_file or os.environ.get("FEA_CONFIG")
    if path:
        with open(path, "r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh) or {}
        if not isinstance(loaded, dict):
            raise ValueError("Config file must contain a mapping")
        data.update(loaded)

    settings = Settings()
    for field_name in Settings.__dataclass_fields__:
        if field_name in data and data[field_name] is not None:
            typ = Settings.__dataclass_fields__[field_name].type
            # Resolve string annotations like "str | None"
            if typ is str or typ == "str":
                setattr(settings, field_name, _coerce(data[field_name], str))
            elif typ is int or typ == "int":
                setattr(settings, field_name, _coerce(data[field_name], int))
            elif typ is float or typ == "float":
                setattr(settings, field_name, _coerce(data[field_name], float))
            elif typ is bool or typ == "bool":
                setattr(settings, field_name, _coerce(data[field_name], bool))
            else:
                setattr(settings, field_name, data[field_name])

    for env_name, (field_name, typ) in ENV_MAP.items():
        value = os.environ.get(env_name)
        if value is not None and value != "":
            setattr(settings, field_name, _coerce(value, typ))

    # Normalize base URL: no trailing slash, only http/https, strip /api/v1.
    raw_base = (settings.forgejo_base_url or "").strip()
    base = normalize_forgejo_base_url(raw_base)
    if raw_base.rstrip("/").lower().endswith("/api/v1"):
        logger.warning(
            "forgejo_base_url ends with /api/v1; using base URL without /api/v1"
        )
    settings.forgejo_base_url = base
    if settings.forgejo_mode not in {"api", "web", "hybrid"}:
        raise ValueError("forgejo_mode must be api, web or hybrid")
    settings.root_path = normalize_root_path(settings.root_path)
    return settings
