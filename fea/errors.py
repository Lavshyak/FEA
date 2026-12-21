from __future__ import annotations


class FEAError(Exception):
    """Error rendered in the unified FEA API error format."""

    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


def invalid_request(message: str = "Invalid request") -> FEAError:
    return FEAError(400, "INVALID_REQUEST", message)


def unauthenticated(message: str = "Authentication required") -> FEAError:
    return FEAError(401, "UNAUTHENTICATED", message)


def permission_denied(message: str = "Permission denied") -> FEAError:
    return FEAError(403, "PERMISSION_DENIED", message)


def not_found(message: str = "Not found") -> FEAError:
    return FEAError(404, "NOT_FOUND", message)


def conflict(message: str = "Conflict") -> FEAError:
    return FEAError(409, "CONFLICT", message)


def upstream_error(message: str = "Upstream error") -> FEAError:
    return FEAError(502, "UPSTREAM_ERROR", message)


def session_expired(message: str = "Upstream Forgejo session expired") -> FEAError:
    return FEAError(503, "UPSTREAM_SESSION_EXPIRED", message)


def upstream_unavailable(message: str = "Upstream Forgejo is unavailable") -> FEAError:
    return FEAError(503, "UPSTREAM_UNAVAILABLE", message)
