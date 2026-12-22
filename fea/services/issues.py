from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from ..auth import AppState, TokenContext
from ..authz import require_any_claim, require_claim, require_repo, validate_name
from ..dto import comment_dto, issue_dto, label_dto
from ..errors import invalid_request, not_found
from ..schemas import CommentCreate, CommentUpdate, IssueCreate, IssueUpdate, LabelsRequest

MAX_LIMIT = 100
_SORTS = {
    "relevance",
    "latest",
    "oldest",
    "recentupdate",
    "leastupdate",
    "mostcomment",
    "leastcomment",
    "nearduedate",
    "farduedate",
}


def _repo(owner: str, repo: str) -> tuple[str, str]:
    return validate_name(owner, "owner"), validate_name(repo, "repository")


def _page_params(page: int, limit: int) -> dict[str, Any]:
    if page < 1:
        raise invalid_request("page must be >= 1")
    if limit < 1 or limit > MAX_LIMIT:
        raise invalid_request(f"limit must be between 1 and {MAX_LIMIT}")
    return {"page": page, "limit": limit}


def list_issues(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    *,
    issue_state: str = "open",
    page: int = 1,
    limit: int = 30,
    q: str | None = None,
    sort: str | None = None,
    labels: str | None = None,
    milestones: str | None = None,
    since: str | None = None,
    before: str | None = None,
    created_by: str | None = None,
    assigned_by: str | None = None,
    mentioned_by: str | None = None,
    issue_type: str | None = None,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.read", "read")
    require_repo(ctx, owner, repo)
    if issue_state not in {"open", "closed", "all"}:
        raise invalid_request("state must be open, closed or all")
    params: dict[str, Any] = {"state": issue_state, **_page_params(page, limit)}
    if q:
        if len(q) > 500:
            raise invalid_request("q is too long")
        params["q"] = q
    if sort:
        if sort not in _SORTS:
            raise invalid_request("Unsupported sort value")
        params["sort"] = sort
    if labels:
        params["labels"] = labels
    if milestones:
        params["milestones"] = milestones
    if since:
        params["since"] = since
    if before:
        params["before"] = before
    if created_by:
        params["created_by"] = created_by
    if assigned_by:
        params["assigned_by"] = assigned_by
    if mentioned_by:
        params["mentioned_by"] = mentioned_by
    if issue_type:
        if issue_type not in {"issues", "pulls"}:
            raise invalid_request("type must be issues or pulls")
        params["type"] = issue_type

    raw_items = state.api.list_issues(
        owner, repo, params, forgejo_user_id=ctx.forgejo_user_id
    )
    return {
        "items": [issue_dto(item) for item in raw_items if isinstance(item, dict)],
        "page": page,
        "limit": limit,
    }


def get_issue(
    state: AppState, ctx: TokenContext, owner: str, repo: str, index: int
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.read", "read")
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    return issue_dto(state.api.get_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    ))


def create_issue(
    state: AppState, ctx: TokenContext, owner: str, repo: str, payload: IssueCreate
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.create", "write")
    require_repo(ctx, owner, repo)
    body: dict[str, Any] = {"title": payload.title, "body": payload.body}
    for field in ("labels", "assignees", "milestone", "due_date", "closed"):
        value = getattr(payload, field)
        if value is not None:
            body[field] = value
    raw = state.api.create_issue(
        owner, repo, body, forgejo_user_id=ctx.forgejo_user_id
    )
    return issue_dto(raw)


def _apply_labels(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    labels: list[Any],
) -> None:
    for label in labels:
        if not isinstance(label, (int, str)) or (isinstance(label, int) and label <= 0):
            raise invalid_request("labels must be label IDs or names")
    state.api.replace_issue_labels(
        owner, repo, index, labels, forgejo_user_id=ctx.forgejo_user_id
    )


def update_issue(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    payload: IssueUpdate,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise invalid_request("No fields to update")
    labels = fields.pop("labels", None)
    if "title" in fields and (fields["title"] is None or not fields["title"]):
        raise invalid_request("title cannot be empty")
    if "body" in fields and fields["body"] is None:
        fields["body"] = ""
    # Remove explicit None values except unset_due_date (bool).
    fields = {k: v for k, v in fields.items() if v is not None}

    if labels is not None:
        require_claim(ctx, "issue.label.write", "write")
    if fields:
        require_claim(ctx, "issue.update", "write")
    if labels is None and not fields:
        raise invalid_request("No fields to update")

    result: dict[str, Any] | None = None
    if fields:
        result = state.api.update_issue(
            owner, repo, index, fields, forgejo_user_id=ctx.forgejo_user_id
        )
    if labels is not None:
        _apply_labels(state, ctx, owner, repo, index, labels)
        result = state.api.get_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    )
    if result is None:
        result = state.api.get_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    )
    return issue_dto(result)


def delete_issue(
    state: AppState, ctx: TokenContext, owner: str, repo: str, index: int
) -> None:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.delete", "write")
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    state.api.delete_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    )


# ---- comments ----------------------------------------------------------


def list_comments(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    *,
    page: int = 1,
    limit: int = 30,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_any_claim(ctx, ("issue.comment.read", "issue.read"), "read")
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    params = _page_params(page, limit)
    raw_items = state.api.list_comments(
        owner, repo, index, params, forgejo_user_id=ctx.forgejo_user_id
    )
    return {
        "items": [comment_dto(c) for c in raw_items if isinstance(c, dict)],
        "page": page,
        "limit": limit,
    }


def create_comment(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    payload: CommentCreate,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.comment.create", "write")
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    raw = state.api.create_comment(
        owner, repo, index, payload.body, forgejo_user_id=ctx.forgejo_user_id
    )
    return comment_dto(raw)


def _comment_belongs_to_issue(raw: dict[str, Any], index: int) -> bool:
    issue_url = raw.get("issue_url")
    if not isinstance(issue_url, str) or not issue_url:
        return False
    path = urlsplit(issue_url).path.rstrip("/")
    return path.endswith(f"/issues/{index}") or path.endswith(f"/pulls/{index}")


def _get_comment_for_issue(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    comment_id: int,
) -> dict[str, Any]:
    raw = state.api.get_comment(
        owner, repo, comment_id, forgejo_user_id=ctx.forgejo_user_id
    )
    if not _comment_belongs_to_issue(raw, index):
        raise not_found("Comment not found")
    return raw


def update_comment(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    comment_id: int,
    payload: CommentUpdate,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.comment.update", "write")
    require_repo(ctx, owner, repo)
    _get_comment_for_issue(state, ctx, owner, repo, index, comment_id)
    raw = state.api.update_comment(
        owner, repo, comment_id, payload.body, forgejo_user_id=ctx.forgejo_user_id
    )
    return comment_dto(raw)


def delete_comment(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    comment_id: int,
) -> None:
    owner, repo = _repo(owner, repo)
    require_claim(ctx, "issue.comment.delete", "write")
    require_repo(ctx, owner, repo)
    _get_comment_for_issue(state, ctx, owner, repo, index, comment_id)
    state.api.delete_comment(
        owner, repo, comment_id, forgejo_user_id=ctx.forgejo_user_id
    )


# ---- labels ------------------------------------------------------------


def list_labels(
    state: AppState, ctx: TokenContext, owner: str, repo: str
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_any_claim(ctx, ("issue.label.read", "issue.read"), "read")
    require_repo(ctx, owner, repo)
    raw = state.api.list_labels(
        owner, repo, forgejo_user_id=ctx.forgejo_user_id
    )
    return {"items": [label_dto(l) for l in raw if isinstance(l, dict)]}


def replace_labels(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    payload: LabelsRequest,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_any_claim(ctx, ("issue.label.write", "issue.update"), "write")
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    _apply_labels(state, ctx, owner, repo, index, payload.labels)
    raw = state.api.get_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    )
    return issue_dto(raw)


def add_labels(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    payload: LabelsRequest,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_any_claim(ctx, ("issue.label.write", "issue.update"), "write")
    require_repo(ctx, owner, repo)
    if index < 1:
        raise invalid_request("index must be >= 1")
    for label in payload.labels:
        if not isinstance(label, (int, str)) or (isinstance(label, int) and label <= 0):
            raise invalid_request("labels must be label IDs or names")
    state.api.add_issue_labels(
        owner, repo, index, payload.labels, forgejo_user_id=ctx.forgejo_user_id
    )
    raw = state.api.get_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    )
    return issue_dto(raw)


def remove_label(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    repo: str,
    index: int,
    label_id: int,
) -> dict[str, Any]:
    owner, repo = _repo(owner, repo)
    require_any_claim(ctx, ("issue.label.write", "issue.update"), "write")
    require_repo(ctx, owner, repo)
    if index < 1 or label_id < 1:
        raise invalid_request("Invalid issue or label id")
    state.api.remove_issue_label(
        owner, repo, index, label_id, forgejo_user_id=ctx.forgejo_user_id
    )
    raw = state.api.get_issue(
        owner, repo, index, forgejo_user_id=ctx.forgejo_user_id
    )
    return issue_dto(raw)
