from __future__ import annotations

import logging
from html.parser import HTMLParser
from http.cookies import CookieError, SimpleCookie
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..config import Settings
from ..crypto import decrypt_json, encrypt_json
from ..db import Database
from ..errors import (
    FEAError,
    invalid_request,
    not_found,
    session_expired,
    upstream_error,
    upstream_unavailable,
)

logger = logging.getLogger("fea")


class CookieValidationError(Exception):
    pass


def parse_cookie_header(text: str) -> dict[str, str]:
    text = (text or "").strip()
    if not text:
        raise CookieValidationError("Cookie header is empty")
    if text.lower().startswith("cookie:"):
        text = text[7:].strip()
    jar = SimpleCookie()
    try:
        jar.load(text)
    except CookieError:
        jar = SimpleCookie()
    cookies = {name: morsel.value for name, morsel in jar.items()}
    if cookies:
        return cookies
    # Manual fallback for values SimpleCookie dislikes.
    cookies = {}
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise CookieValidationError("Invalid cookie header")
        name, value = part.split("=", 1)
        name = name.strip()
        if not name:
            raise CookieValidationError("Invalid cookie header")
        cookies[name] = value.strip().strip('"')
    if not cookies:
        raise CookieValidationError("Cookie header has no cookies")
    return cookies


class _SettingsUserParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.login: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "input" or self.login is not None:
            return
        values = {k.lower(): (v or "") for k, v in attrs}
        if values.get("name") != "name":
            return
        candidate = (values.get("value") or values.get("data-name") or "").strip()
        if candidate:
            self.login = candidate


def verify_cookie(
    base_url: str,
    cookies: dict[str, str],
    *,
    timeout: float = 10.0,
    max_response_bytes: int = 2 * 1024 * 1024,
) -> tuple[str, dict[str, str]]:
    """Validate cookies against Forgejo web page GET /user/settings.

    Forgejo 17.0.4 does not accept a session cookie on /api/v1/user, so the
    authenticated profile settings page is used instead. Returns
    (login, updated_cookies). Raises CookieValidationError when invalid.
    """
    if not cookies:
        raise CookieValidationError("Cookie jar is empty")
    base_url = base_url.rstrip("/")
    try:
        with httpx.Client(
            base_url=base_url,
            cookies=cookies,
            timeout=timeout,
            follow_redirects=False,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "User-Agent": "FEA/0.1",
            },
        ) as client:
            response = client.get("/user/settings")
            content = response.content
            if len(content) > max_response_bytes:
                raise CookieValidationError("Upstream response is too large")
            if response.status_code != 200:
                raise CookieValidationError(
                    f"Forgejo rejected the session (HTTP {response.status_code})"
                )
            try:
                html = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise CookieValidationError("Forgejo returned invalid HTML") from exc
            parser = _SettingsUserParser()
            parser.feed(html)
            parser.close()
            if not parser.login:
                raise CookieValidationError(
                    "Forgejo settings page has no username"
                )
            updated = {c.name: c.value for c in client.cookies.jar} or dict(cookies)
            return parser.login, updated
    except httpx.HTTPError as exc:
        raise CookieValidationError("Forgejo is unavailable") from exc


class WebSessionManager:
    """Fixed-route web adapter using an encrypted Forgejo session cookie."""

    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self.base_url = settings.forgejo_base_url.rstrip("/")
        self._origin = "{0.scheme}://{0.netloc}".format(urlsplit(self.base_url))

    def _key(self) -> bytes:
        return self.settings.cookie_key_bytes()

    def _load_cookies(self, user_id: int) -> dict[str, str]:
        if self.settings.forgejo_mode == "api":
            raise invalid_request(
                "Web adapter is disabled (forgejo_mode=api)"
            )
        row = self.db.get_forgejo_user(user_id)
        if row is None:
            raise session_expired("Forgejo user session is not configured")
        if row["status"] != "active":
            raise session_expired("Forgejo user session expired")
        try:
            cookies = decrypt_json(self._key(), row["session_ciphertext"])
        except Exception as exc:
            self.db.set_forgejo_user_status(user_id, "expired")
            raise session_expired("Forgejo user session cannot be decrypted") from exc
        if not isinstance(cookies, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in cookies.items()
        ):
            self.db.set_forgejo_user_status(user_id, "expired")
            raise session_expired("Forgejo user session is invalid")
        return cookies

    def _save_cookies(self, user_id: int, cookies: dict[str, str]) -> None:
        ciphertext = encrypt_json(self._key(), cookies)
        self.db.update_forgejo_session(user_id, ciphertext)
        self.db.touch_forgejo_user(user_id)

    def mark_expired(self, user_id: int) -> None:
        self.db.set_forgejo_user_status(user_id, "expired")

    def request(
        self,
        forgejo_user_id: int,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        form: dict[str, str] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
        allow_redirect: bool = False,
    ) -> tuple[int, str]:
        method = method.upper()
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise RuntimeError("Web adapter refuses unsafe path")
        if any(part == ".." for part in path.split("/")):
            raise RuntimeError("Web adapter refuses path traversal")
        if method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}:
            raise RuntimeError("Web adapter refuses unsupported method")

        cookies = self._load_cookies(forgejo_user_id)
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/json",
            "User-Agent": "FEA/0.1",
        }
        if extra_headers:
            headers.update(extra_headers)
        if method not in {"GET", "HEAD", "OPTIONS"}:
            headers["Sec-Fetch-Site"] = "same-origin"
            headers["Origin"] = self._origin
        try:
            with httpx.Client(
                base_url=self.base_url,
                cookies=cookies,
                headers=headers,
                timeout=self.settings.request_timeout,
                follow_redirects=False,
            ) as client:
                response = client.request(
                    method, path, params=params, data=form, json=json_body
                )
                content = response.content
                if len(content) > self.settings.max_response_bytes:
                    raise upstream_error("Upstream response is too large")
                updated = {c.name: c.value for c in client.cookies.jar}
                if updated and updated != cookies:
                    self._save_cookies(forgejo_user_id, updated)
        except FEAError:
            raise
        except httpx.TimeoutException as exc:
            raise upstream_unavailable("Upstream Forgejo timed out") from exc
        except httpx.TransportError as exc:
            raise upstream_unavailable("Upstream Forgejo is unavailable") from exc

        status = response.status_code
        if status >= 400:
            logger.warning(
                "Forgejo web %s %s -> HTTP %d (user_id=%s)",
                method,
                str(response.request.url),
                status,
                forgejo_user_id,
            )
        if status in {401, 403}:
            self.mark_expired(forgejo_user_id)
            raise session_expired("Upstream Forgejo session expired or forbidden")
        if 300 <= status < 400:
            location = response.headers.get("location", "")
            if "login" in location.lower():
                self.mark_expired(forgejo_user_id)
                raise session_expired("Upstream Forgejo session expired")
            if allow_redirect:
                return status, location
            raise upstream_error("Unexpected upstream redirect")
        if status == 404:
            # Forgejo hides private pages with 404 when the web session is
            # invalid/expired instead of redirecting to login. Verify the
            # session so the caller gets UPSTREAM_SESSION_EXPIRED (and the
            # stored cookie is marked expired) rather than a misleading
            # "Project not found".
            self.check_session(forgejo_user_id)
            raise not_found("Project not found")
        if status >= 500:
            raise upstream_error(f"Upstream returned HTTP {status}")
        if status >= 400:
            raise upstream_error(f"Upstream returned HTTP {status}")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            text = content.decode("utf-8", errors="replace")
        return status, text

    def check_session(self, user_id: int) -> str:
        cookies = self._load_cookies(user_id)
        try:
            login, updated = verify_cookie(
                self.base_url,
                cookies,
                timeout=self.settings.request_timeout,
                max_response_bytes=self.settings.max_response_bytes,
            )
        except CookieValidationError as exc:
            self.mark_expired(user_id)
            raise session_expired(str(exc)) from exc
        self._save_cookies(user_id, updated)
        self.db.set_forgejo_user_status(user_id, "active")
        return login
