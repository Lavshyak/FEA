from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit


def _path_only(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    parts = urlsplit(url)
    path = parts.path or url
    return path


def _login(user: Any) -> str | None:
    if isinstance(user, dict):
        login = user.get("login") or user.get("username")
        return login if isinstance(login, str) else None
    return None


def label_dto(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "color": raw.get("color"),
        "description": raw.get("description", ""),
    }


def issue_dto(raw: dict[str, Any]) -> dict[str, Any]:
    labels = raw.get("labels")
    assignees = raw.get("assignees")
    milestone = raw.get("milestone")
    return {
        "index": raw.get("number"),
        "title": raw.get("title", ""),
        "body": raw.get("body", ""),
        "state": raw.get("state", "open"),
        "author": _login(raw.get("user")),
        "assignees": [
            login
            for login in (_login(a) for a in (assignees or []))
            if login is not None
        ],
        "labels": [label_dto(l) for l in labels or [] if isinstance(l, dict)],
        "milestone": (
            {"id": milestone.get("id"), "title": milestone.get("title")}
            if isinstance(milestone, dict)
            else None
        ),
        "comments_count": raw.get("comments", 0),
        "is_locked": bool(raw.get("is_locked", False)),
        "is_pull_request": bool(raw.get("pull_request")),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
        "closed_at": raw.get("closed_at"),
        "due_date": raw.get("due_date"),
        "url": _path_only(raw.get("html_url")),
    }


def comment_dto(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": raw.get("id"),
        "body": raw.get("body", ""),
        "author": _login(raw.get("user")),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
        "url": _path_only(raw.get("html_url")),
    }


def project_dto(parsed: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": parsed.get("id"),
        "owner": parsed.get("owner"),
        "title": parsed.get("title", ""),
        "state": parsed.get("state", "open"),
        "url": parsed.get("url"),
    }


def project_card_dto(card: dict[str, Any], project_id: int) -> dict[str, Any]:
    repo = (
        f"{card['repo_owner']}/{card['repo']}"
        if card.get("repo_owner") and card.get("repo")
        else card.get("repo")
    )
    return {
        "project_id": project_id,
        "column_id": card.get("column_id"),
        "column_title": card.get("column_title"),
        "repo": repo,
        "issue_index": card.get("issue_index"),
        "title": card.get("title", ""),
        "url": card.get("url"),
    }


def board_dto(project_id: int, owner: str, parsed: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": project_id,
        "owner": owner,
        "title": parsed.get("title", ""),
        "state": parsed.get("state", "open"),
        "columns": [
            {
                "id": col["id"],
                "title": col["title"],
                "sorting": col.get("sorting", 0),
                "color": col.get("color"),
                "default": bool(col.get("default", False)),
                "issues": [
                    project_card_dto({**card, "column_id": col["id"], "column_title": col["title"]}, project_id)
                    for card in col.get("cards", [])
                ],
            }
            for col in parsed.get("columns", [])
        ],
    }
