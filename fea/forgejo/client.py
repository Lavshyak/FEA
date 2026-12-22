from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import quote

import httpx

from ..config import Settings
from ..crypto import decrypt_pat
from ..errors import (
    FEAError,
    conflict,
    invalid_request,
    not_found,
    permission_denied,
    upstream_error,
    upstream_unavailable,
)

logger = logging.getLogger("fea")


class PatValidationError(Exception):
    pass


def verify_pat(
    base_url: str,
    pat: str,
    *,
    timeout: float = 10.0,
    max_response_bytes: int = 2 * 1024 * 1024,
) -> str:
    """Validate a Forgejo PAT via GET /api/v1/user and return its login.

    The PAT itself must never appear in errors or logs.
    """
    value = (pat or "").strip()
    if not value:
        raise PatValidationError("PAT is empty")
    if any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in value):
        raise PatValidationError("PAT contains invalid characters")
    base = base_url.rstrip("/")
    try:
        with httpx.Client(
            base_url=base,
            timeout=timeout,
            follow_redirects=False,
            headers={
                "Accept": "application/json",
                "User-Agent": "FEA/0.1",
            },
        ) as client:
            with client.stream(
                "GET",
                "/api/v1/user",
                headers={"Authorization": f"token {value}"},
            ) as response:
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > max_response_bytes:
                        raise PatValidationError("Upstream response is too large")
                    chunks.append(chunk)
                content = b"".join(chunks)
                status = response.status_code
            if status != 200:
                raise PatValidationError(
                    f"Forgejo rejected the PAT (HTTP {status})"
                )
            try:
                data = json.loads(content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PatValidationError(
                    "Forgejo returned an invalid user response"
                ) from exc
            login = data.get("login") if isinstance(data, dict) else None
            if not isinstance(login, str) or not login.strip():
                raise PatValidationError("Forgejo user response has no login")
            return login.strip()
    except PatValidationError:
        raise
    except httpx.HTTPError as exc:
        raise PatValidationError("Forgejo is unavailable") from exc


def seg(value: str | int) -> str:
    text = str(value)
    if not text or text in {".", ".."} or "/" in text or "\\" in text:
        raise invalid_request("Invalid path segment")
    return quote(text, safe="")


class ForgejoAPIClient:
    """Official Forgejo REST API client (per-user PAT with global fallback)."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        db: Any | None = None,
    ):
        self.settings = settings
        self.db = db
        self.base_url = settings.forgejo_base_url.rstrip("/")
        headers = {
            "Accept": "application/json",
            "User-Agent": "FEA/0.1",
        }
        if not settings.forgejo_token:
            logger.warning(
                "Global Forgejo API token is not configured "
                "(forgejo_token/FEA_FORGEJO_TOKEN); per-user PATs can be set in "
                "the FEA web-UI, otherwise private repositories and write "
                "operations will fail"
            )
        logger.info(
            "Forgejo API client configured: base_url=%s mode=%s global_token_configured=%s",
            self.base_url,
            settings.forgejo_mode,
            bool(settings.forgejo_token),
        )
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=settings.request_timeout,
            follow_redirects=False,
            transport=transport,
        )

    def _resolve_token(self, forgejo_user_id: int | None) -> str | None:
        """Pick the PAT of the bound Forgejo user, falling back to config."""
        if forgejo_user_id is not None and self.db is not None:
            row = self.db.get_forgejo_user(int(forgejo_user_id))
            if row and row.get("pat_ciphertext"):
                try:
                    pat = decrypt_pat(
                        self.settings.cookie_key_bytes(), row["pat_ciphertext"]
                    )
                    if pat:
                        return pat
                except Exception:
                    logger.warning(
                        "Forgejo PAT for user_id=%s cannot be decrypted; "
                        "falling back to global token",
                        forgejo_user_id,
                    )
        if self.settings.forgejo_token:
            return self.settings.forgejo_token
        return None

    def close(self) -> None:
        self._client.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        data: dict[str, Any] | None = None,
        retry_get: bool = True,
        forgejo_user_id: int | None = None,
    ) -> Any:
        if self.settings.forgejo_mode == "web":
            raise not_found("REST API adapter is disabled (forgejo_mode=web)")
        if not path.startswith("/api/v1/"):
            raise RuntimeError("API adapter refuses non-/api/v1 paths")
        token = self._resolve_token(forgejo_user_id)
        token_configured = bool(token)
        request_headers = (
            {"Authorization": f"token {token}"} if token else {}
        )
        attempts = 2 if (method == "GET" and retry_get) else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                with self._client.stream(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    data=data,
                    headers=request_headers,
                ) as response:
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > self.settings.max_response_bytes:
                            raise upstream_error("Upstream response is too large")
                        chunks.append(chunk)
                    status = response.status_code
                    content_type = response.headers.get("content-type", "")
                    content = b"".join(chunks)
                    request_url = str(response.request.url)
            except FEAError:
                raise
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.05)
                    continue
                logger.warning(
                    "Forgejo API request failed: %s %s%s (%s)",
                    method,
                    self.base_url,
                    path,
                    type(exc).__name__,
                )
                raise upstream_unavailable("Upstream Forgejo timed out") from exc
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.05)
                    continue
                logger.warning(
                    "Forgejo API request failed: %s %s%s (%s)",
                    method,
                    self.base_url,
                    path,
                    type(exc).__name__,
                )
                raise upstream_unavailable("Upstream Forgejo is unavailable") from exc

            if status >= 500 and method == "GET" and attempt + 1 < attempts:
                time.sleep(0.05)
                continue

            return self._handle_response(
                status,
                content,
                method=method,
                request_url=request_url,
                content_type=content_type,
                token_configured=token_configured,
            )

        raise upstream_unavailable("Upstream Forgejo is unavailable") from last_exc

    def _log_upstream_error(
        self,
        method: str,
        request_url: str,
        status: int,
        content: bytes,
        content_type: str,
        token_configured: bool,
    ) -> None:
        snippet = content[:300].decode("utf-8", errors="replace").strip()
        snippet = " ".join(snippet.split())
        logger.warning(
            "Forgejo API %s %s -> HTTP %d (token_configured=%s, content-type=%s, body=%r)",
            method,
            request_url,
            status,
            token_configured,
            content_type,
            snippet,
        )

    def _handle_response(
        self,
        status: int,
        content: bytes,
        *,
        method: str,
        request_url: str,
        content_type: str = "",
        token_configured: bool = False,
    ) -> Any:
        if status == 204 or not content:
            if 200 <= status < 300:
                return None
        if 200 <= status < 300:
            if not content:
                return None
            try:
                return json.loads(content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise upstream_error("Upstream returned invalid JSON") from exc
        self._log_upstream_error(
            method, request_url, status, content, content_type, token_configured
        )
        if status == 404:
            raise not_found("Upstream resource not found")
        if status == 403:
            raise permission_denied("Upstream denied the request")
        if status == 401:
            raise upstream_error("Upstream authentication failed")
        if status in {400, 422}:
            raise invalid_request("Upstream rejected the request")
        if status == 409:
            raise conflict("Upstream conflict")
        if status == 429:
            raise upstream_error("Upstream rate limit exceeded")
        raise upstream_error(f"Upstream returned HTTP {status}")

    # ---- issues --------------------------------------------------------

    def list_issues(
        self,
        owner: str,
        repo: str,
        params: dict[str, Any] | None = None,
        *,
        forgejo_user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues",
            params=params,
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def get_issue(
        self,
        owner: str,
        repo: str,
        index: int,
        *,
        forgejo_user_id: int | None = None,
    ) -> dict[str, Any]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}",
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def create_issue(
        self,
        owner: str,
        repo: str,
        payload: dict[str, Any],
        *,
        forgejo_user_id: int | None = None,
    ) -> dict[str, Any]:
        data = self._request(
            "POST",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues",
            json_body=payload,
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def update_issue(
        self,
        owner: str,
        repo: str,
        index: int,
        payload: dict[str, Any],
        *,
        forgejo_user_id: int | None = None,
    ) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}",
            json_body=payload,
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def delete_issue(
        self,
        owner: str,
        repo: str,
        index: int,
        *,
        forgejo_user_id: int | None = None,
    ) -> None:
        self._request(
            "DELETE",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}",
            forgejo_user_id=forgejo_user_id,
        )

    # ---- comments ------------------------------------------------------

    def list_comments(
        self,
        owner: str,
        repo: str,
        index: int,
        params: dict[str, Any] | None = None,
        *,
        forgejo_user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/comments",
            params=params,
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def get_comment(
        self,
        owner: str,
        repo: str,
        comment_id: int,
        *,
        forgejo_user_id: int | None = None,
    ) -> dict[str, Any]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/comments/{int(comment_id)}",
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def create_comment(
        self,
        owner: str,
        repo: str,
        index: int,
        body: str,
        *,
        forgejo_user_id: int | None = None,
    ) -> dict[str, Any]:
        data = self._request(
            "POST",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/comments",
            json_body={"body": body},
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def update_comment(
        self,
        owner: str,
        repo: str,
        comment_id: int,
        body: str,
        *,
        forgejo_user_id: int | None = None,
    ) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/comments/{int(comment_id)}",
            json_body={"body": body},
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def delete_comment(
        self,
        owner: str,
        repo: str,
        comment_id: int,
        *,
        forgejo_user_id: int | None = None,
    ) -> None:
        self._request(
            "DELETE",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/comments/{int(comment_id)}",
            forgejo_user_id=forgejo_user_id,
        )

    # ---- labels --------------------------------------------------------

    def list_labels(
        self,
        owner: str,
        repo: str,
        *,
        forgejo_user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/labels",
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def replace_issue_labels(
        self,
        owner: str,
        repo: str,
        index: int,
        labels: list[Any],
        *,
        forgejo_user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        data = self._request(
            "PUT",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/labels",
            json_body={"labels": labels},
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def add_issue_labels(
        self,
        owner: str,
        repo: str,
        index: int,
        labels: list[Any],
        *,
        forgejo_user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        data = self._request(
            "POST",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/labels",
            json_body={"labels": labels},
            forgejo_user_id=forgejo_user_id,
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def remove_issue_label(
        self,
        owner: str,
        repo: str,
        index: int,
        label_id: int,
        *,
        forgejo_user_id: int | None = None,
    ) -> None:
        self._request(
            "DELETE",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/labels/{int(label_id)}",
            forgejo_user_id=forgejo_user_id,
        )
