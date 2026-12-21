from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import quote

import httpx

from ..config import Settings
from ..errors import (
    FEAError,
    conflict,
    invalid_request,
    not_found,
    permission_denied,
    upstream_error,
    upstream_unavailable,
)


def seg(value: str | int) -> str:
    text = str(value)
    if not text or text in {".", ".."} or "/" in text or "\\" in text:
        raise invalid_request("Invalid path segment")
    return quote(text, safe="")


class ForgejoAPIClient:
    """Official Forgejo REST API client (PAT of a Forgejo bot account)."""

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.base_url = settings.forgejo_base_url.rstrip("/")
        headers = {
            "Accept": "application/json",
            "User-Agent": "FEA/0.1",
        }
        if settings.forgejo_token:
            headers["Authorization"] = f"token {settings.forgejo_token}"
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=settings.request_timeout,
            follow_redirects=False,
            transport=transport,
        )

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
    ) -> Any:
        if self.settings.forgejo_mode == "web":
            raise not_found("REST API adapter is disabled (forgejo_mode=web)")
        if not path.startswith("/api/v1/"):
            raise RuntimeError("API adapter refuses non-/api/v1 paths")
        attempts = 2 if (method == "GET" and retry_get) else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                with self._client.stream(
                    method, path, params=params, json=json_body, data=data
                ) as response:
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > self.settings.max_response_bytes:
                            raise upstream_error("Upstream response is too large")
                        chunks.append(chunk)
                    status = response.status_code
                    content = b"".join(chunks)
            except FEAError:
                raise
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.05)
                    continue
                raise upstream_unavailable("Upstream Forgejo timed out") from exc
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.05)
                    continue
                raise upstream_unavailable("Upstream Forgejo is unavailable") from exc

            if status >= 500 and method == "GET" and attempt + 1 < attempts:
                time.sleep(0.05)
                continue

            return self._handle_response(status, content)

        raise upstream_unavailable("Upstream Forgejo is unavailable") from last_exc

    @staticmethod
    def _handle_response(status: int, content: bytes) -> Any:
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
        self, owner: str, repo: str, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        data = self._request(
            "GET", f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues", params=params
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def get_issue(self, owner: str, repo: str, index: int) -> dict[str, Any]:
        data = self._request(
            "GET", f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}"
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def create_issue(
        self, owner: str, repo: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        data = self._request(
            "POST",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues",
            json_body=payload,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def update_issue(
        self, owner: str, repo: str, index: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}",
            json_body=payload,
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def delete_issue(self, owner: str, repo: str, index: int) -> None:
        self._request(
            "DELETE", f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}"
        )

    # ---- comments ------------------------------------------------------

    def list_comments(
        self, owner: str, repo: str, index: int, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/comments",
            params=params,
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def get_comment(self, owner: str, repo: str, comment_id: int) -> dict[str, Any]:
        data = self._request(
            "GET",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/comments/{int(comment_id)}",
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def create_comment(
        self, owner: str, repo: str, index: int, body: str
    ) -> dict[str, Any]:
        data = self._request(
            "POST",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/comments",
            json_body={"body": body},
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def update_comment(
        self, owner: str, repo: str, comment_id: int, body: str
    ) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/comments/{int(comment_id)}",
            json_body={"body": body},
        )
        if not isinstance(data, dict):
            raise upstream_error("Unexpected upstream response")
        return data

    def delete_comment(self, owner: str, repo: str, comment_id: int) -> None:
        self._request(
            "DELETE",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/comments/{int(comment_id)}",
        )

    # ---- labels --------------------------------------------------------

    def list_labels(self, owner: str, repo: str) -> list[dict[str, Any]]:
        data = self._request(
            "GET", f"/api/v1/repos/{seg(owner)}/{seg(repo)}/labels"
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def replace_issue_labels(
        self, owner: str, repo: str, index: int, labels: list[Any]
    ) -> list[dict[str, Any]]:
        data = self._request(
            "PUT",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/labels",
            json_body={"labels": labels},
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def add_issue_labels(
        self, owner: str, repo: str, index: int, labels: list[Any]
    ) -> list[dict[str, Any]]:
        data = self._request(
            "POST",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/labels",
            json_body={"labels": labels},
        )
        if not isinstance(data, list):
            raise upstream_error("Unexpected upstream response")
        return data

    def remove_issue_label(self, owner: str, repo: str, index: int, label_id: int) -> None:
        self._request(
            "DELETE",
            f"/api/v1/repos/{seg(owner)}/{seg(repo)}/issues/{int(index)}/labels/{int(label_id)}",
        )
