from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from ..auth import AppState, TokenContext
from ..authz import require_claim, require_project, require_repo, validate_name
from ..dto import board_dto, project_card_dto, project_dto
from ..errors import (
    conflict,
    invalid_request,
    not_found,
    permission_denied,
    upstream_error,
)
from ..forgejo.parse import board_all_cards, find_card, parse_board, parse_projects_list
from ..schemas import ProjectIssueAdd, ProjectIssueMove

_SORTS = {"oldest", "recentupdate", "leastupdate"}


def _forgejo_user(ctx: TokenContext) -> int:
    if ctx.forgejo_user_id is None:
        raise permission_denied("Action token has no Forgejo user assigned")
    return int(ctx.forgejo_user_id)


def _resolve_repo(project_owner: str, repo_arg: str) -> tuple[str, str]:
    value = repo_arg.strip()
    if not value:
        raise invalid_request("repo is required")
    if "/" in value:
        repo_owner, name = value.split("/", 1)
    else:
        repo_owner, name = project_owner, value
    repo_owner = validate_name(repo_owner, "repository owner")
    name = validate_name(name, "repository")
    # Projects belong to a user or an organization; a repository from another
    # owner cannot be bound through /{owner}/-/projects/{id}.
    if repo_owner.lower() != project_owner.lower():
        raise invalid_request("Repository must belong to the project owner")
    return project_owner, name


def _require_web_adapter(state: AppState) -> None:
    if state.settings.forgejo_mode == "api" or state.web is None:
        raise not_found("Projects are disabled (forgejo_mode=api)")


def _issue_info(
    state: AppState,
    ctx: TokenContext,
    repo_owner: str,
    repo_name: str,
    issue_index: int,
) -> dict[str, Any]:
    if state.settings.forgejo_mode == "web":
        _require_web_adapter(state)
        user_id = _forgejo_user(ctx)
        path = (
            f"/{quote(repo_owner, safe='')}/{quote(repo_name, safe='')}"
            f"/issues/{int(issue_index)}/info"
        )
        _, text = state.web.request(user_id, "GET", path)
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise upstream_error("Unexpected issue info response") from exc
        if not isinstance(data, dict):
            raise upstream_error("Unexpected issue info response")
        return data
    return state.api.get_issue(
        repo_owner, repo_name, issue_index, forgejo_user_id=ctx.forgejo_user_id
    )


def _card_allowed(ctx: TokenContext, card: dict[str, Any]) -> bool:
    owner = card.get("repo_owner")
    repo = card.get("repo")
    if not isinstance(owner, str) or not isinstance(repo, str):
        return False
    return ctx.claims.allows_repo(owner, repo)


def _board(
    state: AppState, ctx: TokenContext, owner: str, project_id: int
) -> dict[str, Any]:
    _require_web_adapter(state)
    if project_id < 1:
        raise invalid_request("project_id must be >= 1")
    user_id = _forgejo_user(ctx)
    path = f"/{quote(owner, safe='')}/-/projects/{project_id}"
    _, html = state.web.request(user_id, "GET", path)
    return parse_board(html)


def _get_board_and_check_scope(
    state: AppState, ctx: TokenContext, owner: str, project_id: int
) -> dict[str, Any]:
    board = _board(state, ctx, owner, project_id)
    require_project(ctx, owner, project_id, board.get("title"))
    return board


def list_projects(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    *,
    project_state: str = "open",
    q: str | None = None,
    sort: str | None = None,
    page: int = 1,
) -> dict[str, Any]:
    _require_web_adapter(state)
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.read", "read")
    if project_state not in {"open", "closed", "all"}:
        raise invalid_request("state must be open, closed or all")
    if page < 1:
        raise invalid_request("page must be >= 1")
    base_params: dict[str, Any] = {"page": page}
    if q:
        if len(q) > 500:
            raise invalid_request("q is too long")
        base_params["q"] = q
    if sort:
        if sort not in _SORTS:
            raise invalid_request("Unsupported sort value")
        base_params["sort"] = sort
    user_id = _forgejo_user(ctx)
    states = ["open", "closed"] if project_state == "all" else [project_state]
    parsed: list[dict[str, Any]] = []
    for st in states:
        _, html = state.web.request(
            user_id,
            "GET",
            f"/{quote(owner, safe='')}/-/projects",
            params={**base_params, "state": st},
        )
        parsed.extend(parse_projects_list(html, owner, state=st))
    items = []
    for project in parsed:
        if ctx.claims.allows_project(owner, project["id"], project["title"]):
            items.append(project_dto(project))
    return {"items": items, "page": page, "state": project_state}


def get_project(
    state: AppState, ctx: TokenContext, owner: str, project_id: int
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.read", "read")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    filtered = {
        **board,
        "columns": [
            {
                **column,
                "cards": [
                    card
                    for card in column.get("cards", [])
                    if _card_allowed(ctx, card)
                ],
            }
            for column in board.get("columns", [])
        ],
    }
    return board_dto(project_id, owner, filtered)


def list_project_issues(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    *,
    repo: str | None = None,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.issue.list", "read")
    repo_filter: str | None = None
    if repo:
        repo_owner, repo_name = _resolve_repo(owner, repo)
        require_repo(ctx, repo_owner, repo_name)
        repo_filter = repo_name
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    items = []
    for card in board_all_cards(board):
        if not _card_allowed(ctx, card):
            continue
        if repo_filter is not None and card.get("repo") != repo_filter:
            continue
        if repo_filter is not None and card.get("repo_owner") and (
            card["repo_owner"].lower() != owner.lower()
        ):
            continue
        items.append(project_card_dto(card, project_id))
    return {"project_id": project_id, "owner": owner, "items": items}


def _move_card(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    column_id: int,
    internal_issue_id: int,
    sorting: int = 0,
) -> None:
    user_id = _forgejo_user(ctx)
    path = (
        f"/{quote(owner, safe='')}/-/projects/{project_id}/{column_id}/move"
    )
    state.web.request(
        user_id,
        "POST",
        path,
        json_body={"issues": [{"issueID": internal_issue_id, "sorting": sorting}]},
    )


def add_issue_to_project(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    payload: ProjectIssueAdd,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.issue.add", "write")
    _require_web_adapter(state)
    repo_owner, repo_name = _resolve_repo(owner, payload.repo)
    require_repo(ctx, repo_owner, repo_name)

    raw_issue = _issue_info(state, ctx, repo_owner, repo_name, payload.issue_index)
    if raw_issue.get("pull_request"):
        raise invalid_request("Only issues can be added to a project")
    internal_id = int(raw_issue["id"])

    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    target_column = None
    if payload.column_id is not None:
        target_column = next(
            (c for c in board.get("columns", []) if c["id"] == payload.column_id),
            None,
        )
        if target_column is None:
            raise not_found("Project column not found")

    card = find_card(board, internal_id)
    if card is None:
        user_id = _forgejo_user(ctx)
        path = (
            f"/{quote(repo_owner, safe='')}/{quote(repo_name, safe='')}"
            "/issues/projects"
        )
        state.web.request(
            user_id,
            "POST",
            path,
            form={"id": str(project_id), "issue_ids": str(internal_id)},
            extra_headers={
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json",
            },
        )
        # Forgejo returns 200 {"ok":true} even when the operation was
        # swallowed (e.g. permission denied), so verify against the board.
        board = _get_board_and_check_scope(state, ctx, owner, project_id)
        card = find_card(board, internal_id)
        if card is None:
            raise upstream_error(
                "Forgejo did not add the issue to the project"
            )

    if target_column is not None and card.get("column_id") != target_column["id"]:
        _move_card(
            state,
            ctx,
            owner,
            project_id,
            target_column["id"],
            internal_id,
            0,
        )
        board = _get_board_and_check_scope(state, ctx, owner, project_id)
        card = find_card(board, internal_id)
        if card is None or card.get("column_id") != target_column["id"]:
            raise upstream_error(
                "Forgejo did not move the issue to the requested column"
            )

    dto = project_card_dto(card, project_id)
    # Enrich with the current title if the HTML card title was empty.
    if not dto.get("title"):
        dto["title"] = raw_issue.get("title", "")
    return dto


def remove_issue_from_project(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    issue_index: int,
    *,
    repo: str,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.issue.remove", "write")
    _require_web_adapter(state)
    repo_owner, repo_name = _resolve_repo(owner, repo)
    require_repo(ctx, repo_owner, repo_name)
    if issue_index < 1:
        raise invalid_request("issue_index must be >= 1")

    raw_issue = _issue_info(state, ctx, repo_owner, repo_name, issue_index)
    internal_id = int(raw_issue["id"])
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    card = find_card(board, internal_id)
    if card is None:
        return {
            "project_id": project_id,
            "repo": f"{repo_owner}/{repo_name}",
            "issue_index": issue_index,
            "removed": False,
        }

    user_id = _forgejo_user(ctx)
    path = (
        f"/{quote(repo_owner, safe='')}/{quote(repo_name, safe='')}"
        "/issues/projects"
    )
    state.web.request(
        user_id,
        "POST",
        path,
        form={"id": "0", "issue_ids": str(internal_id)},
        extra_headers={
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json",
        },
    )
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    if find_card(board, internal_id) is not None:
        raise upstream_error("Forgejo did not remove the issue from the project")
    return {
        "project_id": project_id,
        "repo": f"{repo_owner}/{repo_name}",
        "issue_index": issue_index,
        "removed": True,
    }


def move_issue_in_project(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    issue_index: int,
    payload: ProjectIssueMove,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.issue.move", "write")
    _require_web_adapter(state)
    repo_owner, repo_name = _resolve_repo(owner, payload.repo)
    require_repo(ctx, repo_owner, repo_name)
    if issue_index < 1:
        raise invalid_request("issue_index must be >= 1")

    raw_issue = _issue_info(state, ctx, repo_owner, repo_name, issue_index)
    internal_id = int(raw_issue["id"])
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    card = find_card(board, internal_id)
    if card is None:
        raise conflict("Issue is not attached to the project")
    column = next(
        (c for c in board.get("columns", []) if c["id"] == payload.column_id),
        None,
    )
    if column is None:
        raise not_found("Project column not found")

    _move_card(
        state,
        ctx,
        owner,
        project_id,
        payload.column_id,
        internal_id,
        payload.sorting,
    )
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    card = find_card(board, internal_id)
    if card is None or card.get("column_id") != payload.column_id:
        raise upstream_error("Forgejo did not move the issue to the requested column")
    return project_card_dto(card, project_id)
