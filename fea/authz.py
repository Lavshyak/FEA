from __future__ import annotations

import re

from .auth import TokenContext
from .errors import invalid_request, permission_denied

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def validate_name(value: str, what: str = "name") -> str:
    if not value or not _NAME_RE.match(value):
        raise invalid_request(f"Invalid {what}")
    return value


def require_claim(ctx: TokenContext, action: str, mode: str) -> None:
    if not ctx.claims.has(action, mode):
        raise permission_denied(f"Token has no {action} permission")


def require_any_claim(ctx: TokenContext, actions: tuple[str, ...], mode: str) -> None:
    if not ctx.claims.has_any(actions, mode):
        raise permission_denied(
            f"Token has no {' or '.join(actions)} permission"
        )


def require_repo(ctx: TokenContext, owner: str, repo: str) -> None:
    if not ctx.claims.allows_repo(owner, repo):
        raise permission_denied(
            f"Token has no permission for repository {owner}/{repo}"
        )


def require_project(
    ctx: TokenContext,
    owner: str,
    project_id: int | str,
    title: str | None = None,
) -> None:
    if not ctx.claims.allows_project(owner, project_id, title):
        raise permission_denied(
            f"Token has no permission for project {owner}/{project_id}"
        )
