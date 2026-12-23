from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import unquote

# Forgejo may be deployed under a URL prefix (ROOT_URL with a path). HTML
# links then start with that prefix, while FEA's base_url may point at the
# same prefix or at the internal root. Match the route tail and allow any
# leading path segments before the owner.
_PROJECT_LINK_RE = re.compile(
    r"^(?:/[^/]+)*?/([^/]+)/-/projects/(\d+)(?:[/?#].*)?$"
)
_ISSUE_HREF_RE = re.compile(
    r"^(?:/[^/]+)*?/([^/]+)/([^/]+)/(?:issues|pulls)/(\d+)(?:[/?#].*)?$"
)
_PROJECT_STATUS_RE = re.compile(
    r"/-/projects/\d+/(open|close)(?:[/?#].*)?$"
)
_COLOR_RE = re.compile(r"background(?:-color)?\s*:\s*(#[0-9A-Fa-f]{3,6})")


def _attrs(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
    return {k: (v or "") for k, v in attrs}


class _ProjectsListParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.projects: dict[int, dict] = {}
        self._current_id: int | None = None
        self._current_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        a = _attrs(attrs)
        href = a.get("href", "")
        m = _PROJECT_LINK_RE.match(href)
        if m:
            pid = int(m.group(2))
            self._current_id = pid
            self._current_parts = []
            if pid not in self.projects:
                self.projects[pid] = {
                    "id": pid,
                    "owner": unquote(m.group(1)),
                    "link_owner": unquote(m.group(1)),
                    "title": "",
                    "url": href,
                }

    def handle_data(self, data: str) -> None:
        if self._current_id is not None:
            self._current_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._current_id is not None:
            title = " ".join("".join(self._current_parts).split())
            project = self.projects[self._current_id]
            # Forgejo renders a second link to the same project with the text
            # "Edit" (button with icon). Keep the first real title.
            if title and not project["title"] and title.lower() != "edit":
                project["title"] = title
            self._current_id = None
            self._current_parts = []


def parse_projects_list(html: str, owner: str, state: str = "open") -> list[dict]:
    parser = _ProjectsListParser()
    parser.feed(html)
    parser.close()
    result = []
    expected_owner = owner.casefold()
    for pid, proj in parser.projects.items():
        if not proj.get("title"):
            continue
        link_owner = proj.get("link_owner") or proj.get("owner") or ""
        if link_owner.casefold() != expected_owner:
            continue
        result.append(
            {
                "id": pid,
                "owner": owner,
                "title": proj["title"],
                "state": state,
                "url": proj["url"],
            }
        )
    return result


class _BoardParser(HTMLParser):
    def __init__(self, expected_owner: str | None = None) -> None:
        super().__init__(convert_charrefs=True)
        self._expected_owner = expected_owner.casefold() if expected_owner else None
        self.title: str | None = None
        self.state: str | None = None
        self.columns: list[dict] = []
        self._div_stack: list[dict | None] = []
        self._column: dict | None = None
        self._card: dict | None = None
        self._title_tag_open = False
        self._title_parts: list[str] = []
        self._column_title_parts: list[str] | None = None
        self._card_title_parts: list[str] | None = None
        self._card_href: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = _attrs(attrs)
        classes = set(a.get("class", "").split())

        if tag == "div":
            marker: dict | None = None
            if "project-column" in classes and a.get("data-id", "").isdigit():
                color_match = _COLOR_RE.search(a.get("style", ""))
                column = {
                    "id": int(a["data-id"]),
                    "title": "",
                    "sorting": int(a.get("data-sorting", "0") or 0),
                    "color": color_match.group(1) if color_match else None,
                    "default": True,
                    "cards": [],
                }
                self.columns.append(column)
                self._column = column
                marker = {"kind": "column", "obj": column}
            elif (
                "issue-card" in classes
                and self._column is not None
                and a.get("data-issue", "").isdigit()
            ):
                card = {
                    "issue_id": int(a["data-issue"]),
                    "repo": None,
                    "repo_owner": None,
                    "issue_index": None,
                    "title": "",
                    "url": None,
                    "column_id": self._column["id"],
                }
                self._column["cards"].append(card)
                self._card = card
                marker = {"kind": "card", "obj": card}
            self._div_stack.append(marker)
            return

        if tag == "h2" and self.title is None and "tw-mb-0" in classes:
            self._title_tag_open = True
            self._title_parts = []
            return

        if tag == "button" and "link-action" in classes and self.state is None:
            m = _PROJECT_STATUS_RE.search(a.get("data-url", ""))
            if m:
                self.state = "open" if m.group(1) == "close" else "closed"
            return

        if tag == "a":
            if "default-project-column-show" in classes and self._column is not None:
                self._column["default"] = False

        if (
            tag == "span"
            and "project-column-title-label" in classes
            and self._column is not None
        ):
            self._column_title_parts = []
            return

        if (
            tag == "a"
            and "issue-card-title" in classes
            and self._card is not None
        ):
            self._card_title_parts = []
            self._card_href = a.get("href", "")
            return

    def handle_data(self, data: str) -> None:
        if self._title_tag_open:
            self._title_parts.append(data)
        if self._column_title_parts is not None:
            self._column_title_parts.append(data)
        if self._card_title_parts is not None:
            self._card_title_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            if self._div_stack:
                marker = self._div_stack.pop()
                if marker:
                    if marker["kind"] == "card":
                        self._card = None
                    elif marker["kind"] == "column":
                        self._column = None
            return

        if tag == "h2" and self._title_tag_open:
            self.title = " ".join("".join(self._title_parts).split())
            self._title_tag_open = False
            return

        if tag == "span" and self._column_title_parts is not None:
            if self._column is not None:
                self._column["title"] = " ".join(
                    "".join(self._column_title_parts).split()
                )
            self._column_title_parts = None
            return

        if tag == "a" and self._card_title_parts is not None and self._card is not None:
            self._card["title"] = " ".join("".join(self._card_title_parts).split())
            href = self._card_href or ""
            m = _ISSUE_HREF_RE.match(href)
            if m:
                repo_owner = unquote(m.group(1))
                if (
                    self._expected_owner is None
                    or repo_owner.casefold() == self._expected_owner
                ):
                    self._card["repo_owner"] = repo_owner
                    self._card["repo"] = unquote(m.group(2))
                    self._card["issue_index"] = int(m.group(3))
                self._card["url"] = href
            else:
                self._card["url"] = href or None
            self._card_title_parts = None
            self._card_href = None


def parse_board(html: str, owner: str | None = None) -> dict:
    parser = _BoardParser(expected_owner=owner)
    parser.feed(html)
    parser.close()
    return {
        "title": parser.title or "",
        "state": parser.state or "open",
        "columns": parser.columns,
    }


class _ProjectEditFormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.content: str | None = None
        self.card_type: str | None = None
        self._in_content = False
        self._content_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = _attrs(attrs)
        if tag == "input":
            name = a.get("name")
            if name == "title" and self.title is None:
                self.title = a.get("value", "")
            elif name == "card_type" and self.card_type is None:
                self.card_type = a.get("value", "")
        elif tag == "textarea" and a.get("name") == "content":
            self._in_content = True
            self._content_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_content:
            self._content_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "textarea" and self._in_content:
            self.content = "".join(self._content_parts)
            self._in_content = False
            self._content_parts = []


def parse_project_edit_form(html: str) -> dict:
    parser = _ProjectEditFormParser()
    parser.feed(html)
    parser.close()
    return {
        "title": parser.title if parser.title is not None else "",
        "content": parser.content if parser.content is not None else "",
        "card_type": parser.card_type or "images_and_text",
    }


def board_all_cards(board: dict) -> list[dict]:
    cards: list[dict] = []
    for column in board.get("columns", []):
        for card in column.get("cards", []):
            cards.append({**card, "column_id": column["id"], "column_title": column["title"]})
    return cards


def find_card(board: dict, issue_id: int) -> dict | None:
    for card in board_all_cards(board):
        if card["issue_id"] == issue_id:
            return card
    return None
