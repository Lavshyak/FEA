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
from ..forgejo.parse import (
    board_all_cards,
    find_card,
    parse_board,
    parse_project_edit_form,
    parse_projects_list,
)
from ..schemas import (
    ProjectColumnCreate,
    ProjectColumnUpdate,
    ProjectColumnsMove,
    ProjectCreate,
    ProjectIssueAdd,
    ProjectIssueMove,
    ProjectUpdate,
)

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
    return parse_board(html, owner=owner)


def _get_board_and_check_scope(
    state: AppState, ctx: TokenContext, owner: str, project_id: int
) -> dict[str, Any]:
    board = _board(state, ctx, owner, project_id)
    require_project(ctx, owner, project_id, board.get("title"))
    return board


def _web_json_headers() -> dict[str, str]:
    return {
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json",
    }


def _filter_board_cards(ctx: TokenContext, board: dict[str, Any]) -> dict[str, Any]:
    return {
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


def _board_response(
    ctx: TokenContext, owner: str, project_id: int, board: dict[str, Any]
) -> dict[str, Any]:
    return board_dto(project_id, owner, _filter_board_cards(ctx, board))


def _column_response(
    ctx: TokenContext, project_id: int, column: dict[str, Any]
) -> dict[str, Any]:
    return {
        "id": column["id"],
        "title": column["title"],
        "sorting": column.get("sorting", 0),
        "color": column.get("color"),
        "default": bool(column.get("default", False)),
        "issues": [
            project_card_dto(
                {
                    **card,
                    "column_id": column["id"],
                    "column_title": column["title"],
                },
                project_id,
            )
            for card in column.get("cards", [])
            if _card_allowed(ctx, card)
        ],
    }


def _fetch_project_page(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    *,
    project_state: str,
    q: str | None = None,
    sort: str | None = None,
    page: int = 1,
) -> list[dict[str, Any]]:
    user_id = _forgejo_user(ctx)
    params: dict[str, Any] = {"page": page, "state": project_state}
    if q:
        params["q"] = q
    if sort:
        params["sort"] = sort
    _, html = state.web.request(
        user_id,
        "GET",
        f"/{quote(owner, safe='')}/-/projects",
        params=params,
    )
    return parse_projects_list(html, owner, state=project_state)


def _list_projects_by_title(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    title: str,
    *,
    project_state: str = "open",
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[int] = set()
    for page in range(1, 21):
        batch = _fetch_project_page(
            state,
            ctx,
            owner,
            project_state=project_state,
            q=title,
            page=page,
        )
        fresh = [p for p in batch if p["id"] not in seen]
        if not fresh:
            break
        for project in fresh:
            seen.add(project["id"])
            results.append(project)
    return results


def _project_is_listed(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    title: str,
) -> bool:
    for project_state in ("open", "closed"):
        for project in _list_projects_by_title(
            state, ctx, owner, title, project_state=project_state
        ):
            if project["id"] == project_id:
                return True
    return False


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
    if q:
        if len(q) > 500:
            raise invalid_request("q is too long")
    if sort and sort not in _SORTS:
        raise invalid_request("Unsupported sort value")
    states = ["open", "closed"] if project_state == "all" else [project_state]
    parsed: list[dict[str, Any]] = []
    for st in states:
        parsed.extend(
            _fetch_project_page(
                state,
                ctx,
                owner,
                project_state=st,
                q=q,
                sort=sort,
                page=page,
            )
        )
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
    return _board_response(ctx, owner, project_id, board)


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


def create_project(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    payload: ProjectCreate,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.create", "write")
    _require_web_adapter(state)
    title = payload.title.strip()
    if not title:
        raise invalid_request("title must not be empty")
    # Creation has no project id yet: authorize by the explicit title pattern
    # (owner/Title) or a wildcard owner/* in the projects allowlist.
    require_project(ctx, owner, "", title)
    before = {
        project["id"]
        for project in _list_projects_by_title(state, ctx, owner, title)
    }
    user_id = _forgejo_user(ctx)
    state.web.request(
        user_id,
        "POST",
        f"/{quote(owner, safe='')}/-/projects/new",
        form={
            "title": title,
            "content": payload.description,
            "template_type": payload.template_type,
            "card_type": payload.card_type,
        },
        allow_redirect=True,
    )
    after = _list_projects_by_title(state, ctx, owner, title)
    created = [
        project
        for project in after
        if project["id"] not in before and project["title"] == title
    ]
    if not created:
        raise upstream_error("Forgejo did not create the project")
    if len(created) > 1:
        raise upstream_error("Forgejo created an ambiguous project")
    project = created[0]
    require_project(ctx, owner, project["id"], project["title"])
    return project_dto(project)


def update_project(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    payload: ProjectUpdate,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.update", "write")
    _require_web_adapter(state)
    if project_id < 1:
        raise invalid_request("project_id must be >= 1")
    raw = payload.model_dump(exclude_unset=True)
    title_given = "title" in raw
    if title_given and (
        raw["title"] is None or not str(raw["title"]).strip()
    ):
        raise invalid_request("title cannot be empty")
    description_given = "description" in raw
    description = raw.get("description")
    if description_given and description is None:
        description = ""
    card_type = raw.get("card_type")
    state_target = raw.get("state")
    has_edit = title_given or description_given or card_type is not None
    if not has_edit and state_target is None:
        raise invalid_request("No fields to update")

    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    user_id = _forgejo_user(ctx)
    base = f"/{quote(owner, safe='')}/-/projects/{project_id}"
    if has_edit:
        _, html = state.web.request(user_id, "GET", f"{base}/edit")
        current = parse_project_edit_form(html)
        new_title = (
            str(raw["title"]).strip()
            if title_given
            else (current.get("title") or board.get("title", ""))
        )
        new_content = (
            description if description_given else current.get("content", "")
        )
        new_card_type = (
            card_type
            if card_type is not None
            else current.get("card_type", "images_and_text")
        )
        state.web.request(
            user_id,
            "POST",
            f"{base}/edit",
            form={
                "title": new_title,
                "content": str(new_content),
                "card_type": str(new_card_type),
            },
            allow_redirect=True,
        )
        board = _board(state, ctx, owner, project_id)
        if board.get("title", "") != new_title:
            raise upstream_error("Forgejo did not update the project")
        _, html = state.web.request(user_id, "GET", f"{base}/edit")
        updated_form = parse_project_edit_form(html)
        if (
            updated_form.get("title") != new_title
            or updated_form.get("card_type") != new_card_type
            or str(updated_form.get("content", "")).replace("\r\n", "\n")
            != str(new_content).replace("\r\n", "\n")
        ):
            raise upstream_error("Forgejo did not update the project")

    if state_target is not None:
        if board.get("state", "open") != state_target:
            action = "close" if state_target == "closed" else "open"
            state.web.request(
                user_id,
                "POST",
                f"{base}/{action}",
                extra_headers=_web_json_headers(),
                allow_redirect=True,
            )
            board = _board(state, ctx, owner, project_id)
            if board.get("state", "open") != state_target:
                raise upstream_error(
                    "Forgejo did not change the project state"
                )
    return _board_response(ctx, owner, project_id, board)


def delete_project(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.delete", "write")
    _require_web_adapter(state)
    if project_id < 1:
        raise invalid_request("project_id must be >= 1")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    title = board.get("title", "")
    user_id = _forgejo_user(ctx)
    state.web.request(
        user_id,
        "POST",
        f"/{quote(owner, safe='')}/-/projects/{project_id}/delete",
        extra_headers=_web_json_headers(),
        allow_redirect=True,
    )
    if _project_is_listed(state, ctx, owner, project_id, title):
        raise upstream_error("Forgejo did not delete the project")
    return {"project_id": project_id, "deleted": True}


def create_project_column(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    payload: ProjectColumnCreate,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.column.create", "write")
    _require_web_adapter(state)
    if project_id < 1:
        raise invalid_request("project_id must be >= 1")
    title = payload.title.strip()
    if not title:
        raise invalid_request("title must not be empty")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    before = {column["id"] for column in board.get("columns", [])}
    user_id = _forgejo_user(ctx)
    state.web.request(
        user_id,
        "POST",
        f"/{quote(owner, safe='')}/-/projects/{project_id}",
        form={"title": title, "color": payload.color or ""},
        extra_headers=_web_json_headers(),
        allow_redirect=True,
    )
    board = _board(state, ctx, owner, project_id)
    created = [
        column
        for column in board.get("columns", [])
        if column["id"] not in before
    ]
    if not created:
        raise upstream_error("Forgejo did not create the project column")
    if len(created) > 1:
        raise upstream_error("Forgejo created an ambiguous project column")
    column = created[0]
    expected_color = (payload.color or "").lower() or None
    actual_color = (column.get("color") or "").lower() or None
    if column.get("title") != title or actual_color != expected_color:
        raise upstream_error("Forgejo did not create the project column")
    return _column_response(ctx, project_id, column)


def update_project_column(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    column_id: int,
    payload: ProjectColumnUpdate,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.column.update", "write")
    _require_web_adapter(state)
    if project_id < 1 or column_id < 1:
        raise invalid_request("project_id and column_id must be >= 1")
    raw = payload.model_dump(exclude_unset=True)
    if not raw:
        raise invalid_request("No fields to update")
    if "title" in raw and (
        raw["title"] is None or not str(raw["title"]).strip()
    ):
        raise invalid_request("title cannot be empty")
    if "title" not in raw and "color" not in raw:
        raise invalid_request("No fields to update")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    column = next(
        (c for c in board.get("columns", []) if c["id"] == column_id), None
    )
    if column is None:
        raise not_found("Project column not found")
    title = (
        str(raw["title"]).strip() if "title" in raw else column["title"]
    )
    if "color" in raw:
        color = payload.color or ""
    else:
        color = column.get("color") or ""
    user_id = _forgejo_user(ctx)
    state.web.request(
        user_id,
        "PUT",
        f"/{quote(owner, safe='')}/-/projects/{project_id}/{column_id}",
        form={"title": title, "color": color},
        extra_headers=_web_json_headers(),
        allow_redirect=True,
    )
    board = _board(state, ctx, owner, project_id)
    updated = next(
        (c for c in board.get("columns", []) if c["id"] == column_id), None
    )
    if updated is None:
        raise upstream_error("Forgejo did not update the project column")
    expected_color = (color or "").lower() or None
    actual_color = (updated.get("color") or "").lower() or None
    if updated.get("title") != title or actual_color != expected_color:
        raise upstream_error("Forgejo did not update the project column")
    return _column_response(ctx, project_id, updated)


def delete_project_column(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    column_id: int,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.column.delete", "write")
    _require_web_adapter(state)
    if project_id < 1 or column_id < 1:
        raise invalid_request("project_id and column_id must be >= 1")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    column = next(
        (c for c in board.get("columns", []) if c["id"] == column_id), None
    )
    if column is None:
        raise not_found("Project column not found")
    if column.get("default"):
        raise conflict(
            "Default project column cannot be deleted; set another default column first"
        )
    user_id = _forgejo_user(ctx)
    state.web.request(
        user_id,
        "DELETE",
        f"/{quote(owner, safe='')}/-/projects/{project_id}/{column_id}",
        extra_headers=_web_json_headers(),
        allow_redirect=True,
    )
    board = _board(state, ctx, owner, project_id)
    if any(c["id"] == column_id for c in board.get("columns", [])):
        raise upstream_error("Forgejo did not delete the project column")
    return {"project_id": project_id, "column_id": column_id, "deleted": True}


def set_default_project_column(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    column_id: int,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.column.default", "write")
    _require_web_adapter(state)
    if project_id < 1 or column_id < 1:
        raise invalid_request("project_id and column_id must be >= 1")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    column = next(
        (c for c in board.get("columns", []) if c["id"] == column_id), None
    )
    if column is None:
        raise not_found("Project column not found")
    if not column.get("default"):
        user_id = _forgejo_user(ctx)
        state.web.request(
            user_id,
            "POST",
            f"/{quote(owner, safe='')}/-/projects/{project_id}/{column_id}/default",
            extra_headers=_web_json_headers(),
            allow_redirect=True,
        )
        board = _board(state, ctx, owner, project_id)
        column = next(
            (c for c in board.get("columns", []) if c["id"] == column_id),
            None,
        )
        if column is None or not column.get("default"):
            raise upstream_error(
                "Forgejo did not set the default project column"
            )
    return _column_response(ctx, project_id, column)


def move_project_columns(
    state: AppState,
    ctx: TokenContext,
    owner: str,
    project_id: int,
    payload: ProjectColumnsMove,
) -> dict[str, Any]:
    owner = validate_name(owner, "project owner")
    require_claim(ctx, "project.column.move", "write")
    _require_web_adapter(state)
    if project_id < 1:
        raise invalid_request("project_id must be >= 1")
    board = _get_board_and_check_scope(state, ctx, owner, project_id)
    column_ids = list(payload.column_ids)
    if len(column_ids) != len(set(column_ids)):
        raise invalid_request("column_ids must not contain duplicates")
    existing_ids = [c["id"] for c in board.get("columns", [])]
    if set(column_ids) != set(existing_ids):
        raise invalid_request(
            "column_ids must list every project column exactly once"
        )
    user_id = _forgejo_user(ctx)
    state.web.request(
        user_id,
        "POST",
        f"/{quote(owner, safe='')}/-/projects/{project_id}/move",
        json_body={
            "columns": [
                {"columnID": column_id, "sorting": index}
                for index, column_id in enumerate(column_ids)
            ]
        },
        extra_headers=_web_json_headers(),
        allow_redirect=True,
    )
    board = _board(state, ctx, owner, project_id)
    ordered = [
        column["id"]
        for column in sorted(
            board.get("columns", []),
            key=lambda column: column.get("sorting", 0),
        )
    ]
    if ordered != column_ids:
        raise upstream_error("Forgejo did not reorder the project columns")
    return _board_response(ctx, owner, project_id, board)
