from __future__ import annotations

import html
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class MockForgejo:
    """Small in-memory Forgejo 17.0.4 lookalike for tests."""

    def __init__(self, pat: str = "test-pat"):
        self.lock = threading.RLock()
        self.pat = pat
        self.pat_users: dict[str, str] = {pat: "bot"}
        self.api_tokens_seen: list[str] = []
        self.session_cookie = "valid-session"
        self.session_valid = True
        # Simulate Forgejo deployed under ROOT_URL with a path prefix: FEA
        # still talks to the internal root, but rendered HTML links carry the
        # public prefix.
        self.href_prefix = ""
        # Private Forgejo pages answer 404 instead of redirecting to login
        # when the web session is invalid (hides resource existence).
        self.web_hide_unauthorized = False
        self.fail_bind_silently = False
        self.fail_unbind_silently = False
        self.last_web_headers: dict[str, str] = {}
        self.last_bind_headers: dict[str, str] = {}
        self.last_bind_form: dict[str, list[str]] | None = None
        self.last_project_create_form: dict | None = None
        self.last_project_edit_form: dict | None = None
        self.last_column_form: dict | None = None
        self.last_columns_move: dict | None = None
        self.fail_project_create_silently = False
        self.fail_project_edit_silently = False
        self.fail_project_status_silently = False
        self.fail_project_delete_silently = False
        self.fail_column_create_silently = False
        self.fail_column_edit_silently = False
        self.fail_column_delete_silently = False
        self.fail_column_default_silently = False
        self.fail_columns_move_silently = False
        self.web_paths: list[str] = []
        self._next_issue_id = 1000
        self._next_comment_id = 500
        self._next_label_id = 100
        self._next_project_id = 1
        self._next_column_id = 1
        self.repos: dict[tuple[str, str], dict] = {}
        self.issues: dict[tuple[str, str, int], dict] = {}
        self.comments: dict[int, dict] = {}
        self.labels: dict[tuple[str, str], list[dict]] = {}
        self.projects: dict[int, dict] = {}
        self.repo_issues: dict[tuple[str, str], int] = {}

    # ---- seed helpers ---------------------------------------------------

    def add_repo(self, owner: str, name: str, labels: list[tuple[str, str]] | None = None):
        key = (owner, name)
        self.repos[key] = {"owner": owner, "name": name}
        self.repo_issues[key] = 0
        self.labels[key] = []
        for i, (lname, color) in enumerate(labels or []):
            self.labels[key].append(
                {
                    "id": 1 + i,
                    "name": lname,
                    "color": color,
                    "description": f"label {lname}",
                }
            )

    def add_project(
        self,
        org: str,
        project_id: int,
        title: str,
        columns: list[tuple],
        state: str = "open",
        *,
        description: str = "",
        card_type: str = "images_and_text",
    ):
        parsed_columns = []
        for idx, item in enumerate(columns):
            cid = int(item[0])
            ctitle = str(item[1])
            color = item[2] if len(item) > 2 else None
            self._next_column_id = max(self._next_column_id, cid + 1)
            parsed_columns.append(
                {
                    "id": cid,
                    "title": ctitle,
                    "sorting": idx,
                    "color": color,
                    "cards": [],
                    "default": idx == 0,
                }
            )
        self._next_project_id = max(self._next_project_id, project_id + 1)
        self.projects[project_id] = {
            "id": project_id,
            "owner": org,
            "title": title,
            "description": description,
            "card_type": card_type,
            "state": state,
            "columns": parsed_columns,
        }

    def add_issue(
        self,
        owner: str,
        repo: str,
        title: str,
        *,
        index: int | None = None,
        body: str = "",
        state: str = "open",
        pull_request: bool = False,
    ) -> dict:
        key = (owner, repo)
        if key not in self.repos:
            self.add_repo(owner, repo)
        if index is None:
            index = self.repo_issues.get(key, 0) + 1
        self.repo_issues[key] = max(self.repo_issues.get(key, 0), index)
        iid = self._next_issue_id
        self._next_issue_id += 1
        issue = {
            "id": iid,
            "key": (owner, repo, index),
            "owner": owner,
            "repo": repo,
            "index": index,
            "title": title,
            "body": body,
            "state": state,
            "author": "bot",
            "assignees": [],
            "label_ids": [],
            "milestone": None,
            "due_date": None,
            "created_at": "2026-12-20T09:00:00Z",
            "updated_at": "2026-12-20T09:00:00Z",
            "closed_at": "2026-12-20T09:05:00Z" if state == "closed" else None,
        }
        if pull_request:
            issue["pull_request"] = {"merged": False}
        self.issues[(owner, repo, index)] = issue
        return issue

    # ---- helpers --------------------------------------------------------

    def _find_label(self, owner: str, repo: str, value) -> dict | None:
        for label in self.labels.get((owner, repo), []):
            if isinstance(value, int) and label["id"] == value:
                return label
            if isinstance(value, str) and label["name"] == value:
                return label
        return None

    def _issue_public(self, issue: dict) -> dict:
        key = (issue["owner"], issue["repo"])
        labels = [
            dict(l) for lid in issue["label_ids"] for l in self.labels.get(key, []) if l["id"] == lid
        ]
        assignees = [{"login": a, "username": a} for a in issue["assignees"]]
        milestone = {"id": issue["milestone"], "title": f"milestone-{issue['milestone']}"} if issue.get("milestone") else None
        out = {
            "id": issue["id"],
            "number": issue["index"],
            "title": issue["title"],
            "body": issue["body"],
            "state": issue["state"],
            "user": {"login": issue["author"]},
            "assignees": assignees,
            "labels": labels,
            "milestone": milestone,
            "comments": sum(1 for c in self.comments.values() if c["issue_key"] == issue["key"]),
            "is_locked": False,
            "created_at": issue["created_at"],
            "updated_at": issue["updated_at"],
            "closed_at": issue.get("closed_at"),
            "due_date": issue.get("due_date"),
            "html_url": f"/{issue['owner']}/{issue['repo']}/issues/{issue['index']}",
            "url": f"/api/v1/repos/{issue['owner']}/{issue['repo']}/issues/{issue['index']}",
            "repository": {"full_name": f"{issue['owner']}/{issue['repo']}"},
            "original_author": "should-not-leak",
            "assets": [{"secret": "should-not-leak"}],
        }
        if issue.get("pull_request"):
            out["pull_request"] = {"merged": False}
        return out

    def _comment_public(self, comment: dict) -> dict:
        issue = self.issues.get(comment["issue_key"])
        if issue:
            issue_url = f"/{issue['owner']}/{issue['repo']}/issues/{issue['index']}"
        else:
            issue_url = ""
        return {
            "id": comment["id"],
            "body": comment["body"],
            "user": {"login": comment["author"]},
            "created_at": comment["created_at"],
            "updated_at": comment["updated_at"],
            "html_url": f"{issue_url}#issuecomment-{comment['id']}",
            "issue_url": issue_url,
            "original_author": "should-not-leak",
        }

    def _find_issue(self, owner: str, repo: str, index: int) -> dict | None:
        return self.issues.get((owner, repo, index))

    def _find_issue_by_internal(self, internal_id: int) -> dict | None:
        for issue in self.issues.values():
            if issue["id"] == internal_id:
                return issue
        return None

    def _cards_html(self, project: dict) -> str:
        status_action = "close" if project["state"] == "open" else "open"
        parts = [
            f'<h2 class="tw-mb-0 tw-flex-1 tw-break-anywhere">{html.escape(project["title"])}</h2>',
            f'<button class="item btn link-action" data-url="{self.href_prefix}/{project["owner"]}/-/projects/{project["id"]}/{status_action}">{status_action}</button>',
            '<div id="project-board"><div class="board sortable">',
        ]
        for col in sorted(project["columns"], key=lambda c: c.get("sorting", 0)):
            style = ""
            if col.get("color"):
                style = (
                    f' style="background: {html.escape(col["color"])} !important; '
                    'color: #fff !important"'
                )
            parts.append(
                f'<div class="project-column"{style} data-id="{col["id"]}" data-sorting="{col["sorting"]}">'
                f'<span class="project-column-title-label">{html.escape(col["title"])}</span>'
            )
            if not col.get("default"):
                parts.append(
                    f'<a class="item show-modal button default-project-column-show" '
                    f'data-url="{self.href_prefix}/{project["owner"]}/-/projects/{project["id"]}/{col["id"]}/default">Set default</a>'
                )
            parts.append(
                f'<div class="ui cards" data-project="{project["id"]}" data-board="{col["id"]}">'
            )
            for issue_key in col["cards"]:
                issue = self.issues.get(issue_key)
                if not issue:
                    continue
                href = (
                    f'{self.href_prefix}/{issue["owner"]}/{issue["repo"]}'
                    f'/issues/{issue["index"]}'
                )
                parts.append(
                    f'<div class="issue-card tw-break-anywhere tw-cursor-grab" data-issue="{issue["id"]}">'
                    f'<a class="issue-card-title muted issue-title tw-break-anywhere" href="{href}">'
                    f'{html.escape(issue["title"])}</a>'
                    f'<div class="meta">{issue["owner"]}/{issue["repo"]}#{issue["index"]}</div>'
                    f"</div>"
                )
            parts.append("</div></div>")
        parts.append("</div></div>")
        parts.append(
            '<div class="ui g-modal-confirm delete modal" id="delete-project">'
            '<div class="content"><p>Delete project?</p></div></div>'
        )
        return "".join(parts)

    def _projects_list_html(self, org: str, state: str, q: str | None = None) -> str:
        items = []
        needle = (q or "").strip().casefold()
        for p in sorted(self.projects.values(), key=lambda item: item["id"]):
            if p["owner"] != org or p["state"] != state:
                continue
            if needle and needle not in p["title"].casefold() and needle not in p.get("description", "").casefold():
                continue
            items.append(
                f'<li class="milestone-card"><h3><a class="muted tw-break-anywhere" '
                f'href="{self.href_prefix}/{org}/-/projects/{p["id"]}">{html.escape(p["title"])}</a></h3>'
                f'<div class="content markup">{html.escape(p.get("description", ""))}</div>'
                f'<a class="ui tiny button" href="{self.href_prefix}/{org}/-/projects/{p["id"]}">'
                f'<svg></svg>Edit</a></li>'
            )
        return (
            f'<html><body><div class="list-header"></div><div class="milestone-list">'
            + "".join(items)
            + "</div></body></html>"
        )

    def _project_edit_html(self, project: dict) -> str:
        title = html.escape(project["title"], quote=True)
        content = html.escape(project.get("description", ""))
        card_type = html.escape(project.get("card_type", "images_and_text"), quote=True)
        return (
            '<html><body><form method="post">'
            f'<input name="title" placeholder="Title" value="{title}" autofocus required>'
            f'<textarea name="content" placeholder="Description">{content}</textarea>'
            f'<input type="hidden" name="card_type" value="{card_type}">'
            "</form></body></html>"
        )

    def create_project_in_memory(
        self,
        owner: str,
        title: str,
        description: str,
        template_type: str,
        card_type: str,
    ) -> dict:
        templates = {
            "none": [],
            "basic_kanban": ["Backlog", "To do", "In progress", "Done"],
            "bug_triage": [
                "Backlog",
                "Needs triage",
                "High priority",
                "Low priority",
                "Closed",
            ],
        }
        pid = self._next_project_id
        self._next_project_id += 1
        columns = []
        for idx, column_title in enumerate(templates.get(template_type, [])):
            cid = self._next_column_id
            self._next_column_id += 1
            columns.append(
                {
                    "id": cid,
                    "title": column_title,
                    "sorting": idx,
                    "color": None,
                    "cards": [],
                    "default": idx == 0,
                }
            )
        project = {
            "id": pid,
            "owner": owner,
            "title": title,
            "description": description,
            "card_type": card_type,
            "state": "open",
            "columns": columns,
        }
        self.projects[pid] = project
        return project

    # ---- web actions ----------------------------------------------------

    def bind_issue(self, owner: str, repo: str, project_id: int, internal_ids: list[int]) -> None:
        issue = None
        for iid in internal_ids:
            candidate = self._find_issue_by_internal(iid)
            if candidate and candidate["owner"] == owner and candidate["repo"] == repo:
                issue = candidate
        if issue is None:
            return
        # Remove from all projects first (Forgejo keeps a single project).
        for p in self.projects.values():
            for col in p["columns"]:
                if issue["key"] in col["cards"]:
                    col["cards"].remove(issue["key"])
        if project_id > 0:
            project = self.projects.get(project_id)
            if not project:
                return
            col = next((c for c in project["columns"] if c["default"]), project["columns"][0])
            col["cards"].append(issue["key"])

    def move_issue(self, project_id: int, column_id: int, internal_id: int, sorting: int) -> None:
        project = self.projects.get(project_id)
        if not project:
            return
        issue = self._find_issue_by_internal(internal_id)
        if not issue:
            return
        target = next((c for c in project["columns"] if c["id"] == column_id), None)
        if not target:
            return
        for col in project["columns"]:
            if issue["key"] in col["cards"]:
                col["cards"].remove(issue["key"])
        if sorting < len(target["cards"]):
            target["cards"].insert(sorting, issue["key"])
        else:
            target["cards"].append(issue["key"])


class _Handler(BaseHTTPRequestHandler):
    mock: MockForgejo

    def log_message(self, format, *args):  # noqa: A002
        return

    def _send(self, status: int, body: bytes = b"", content_type: str = "application/json", headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, data, headers: dict | None = None):
        self._send(status, json.dumps(data).encode(), "application/json", headers)

    def _error(self, status: int, message: str):
        self._json(status, {"message": message})

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def _payload(self) -> dict:
        raw = self._read_body()
        content_type = self.headers.get("Content-Type", "")
        if "application/json" in content_type:
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}
        form = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
        return {key: values[0] if values else "" for key, values in form.items()}

    def _cookies(self) -> dict[str, str]:
        header = self.headers.get("Cookie", "")
        out = {}
        for part in header.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    def _web_session_ok(self) -> bool:
        return self.mock.session_valid and self._cookies().get("session") == self.mock.session_cookie

    def _same_origin_ok(self) -> bool:
        sec = self.headers.get("Sec-Fetch-Site", "")
        origin = self.headers.get("Origin", "")
        return sec == "same-origin" or origin == self._server_origin

    @property
    def _server_origin(self) -> str:
        host = self.headers.get("Host", "")
        return f"http://{host}"

    def _api_login(self) -> str | None:
        header = self.headers.get("Authorization", "")
        if not header.startswith("token "):
            return None
        token = header[len("token "):].strip()
        if token not in self.mock.pat_users:
            return None
        self.mock.api_tokens_seen.append(token)
        return self.mock.pat_users[token]

    def _require_api_auth(self) -> bool:
        # Forgejo 17.0.4 accepts only PAT/OAuth/etc. on /api/v1; session
        # cookies are not a valid API authentication method.
        if self._api_login() is None:
            self._error(401, "token is required")
            return False
        return True

    def _require_web_auth(self) -> bool:
        if not self._web_session_ok():
            if self.mock.web_hide_unauthorized:
                self._send(404, b"Not found", "text/plain")
            else:
                self._send(302, b"", "text/plain", {"Location": "/user/login"})
            return False
        return True

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str):
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        mock = self.mock

        with mock.lock:
            if path == "/api/v1/user" and method == "GET":
                login = self._api_login()
                if login is None:
                    self._error(401, "token is required")
                    return
                self._json(200, {"id": 2, "login": login, "is_admin": False})
                return

            if path.startswith("/api/v1/"):
                if not self._require_api_auth():
                    return
                self._dispatch_api(method, path, query)
                return

            self._dispatch_web(method, path, query)

    def _dispatch_api(self, method: str, path: str, query: dict):
        mock = self.mock
        # labels
        m = re.match(r"^/api/v1/repos/([^/]+)/([^/]+)/labels$", path)
        if m and method == "GET":
            owner, repo = m.groups()
            if (owner, repo) not in mock.repos:
                self._error(404, "repo not found")
                return
            self._json(200, [dict(l) for l in mock.labels.get((owner, repo), [])])
            return

        # issue labels
        m = re.match(r"^/api/v1/repos/([^/]+)/([^/]+)/issues/(\d+)/labels(?:/(\d+))?$", path)
        if m:
            owner, repo, index_s, label_id_s = m.groups()
            issue = mock._find_issue(owner, repo, int(index_s))
            if issue is None:
                self._error(404, "issue not found")
                return
            if method in {"PUT", "POST"}:
                body = json.loads(self._read_body() or b"{}")
                values = body.get("labels", [])
                resolved = []
                for v in values:
                    label = mock._find_label(owner, repo, v)
                    if not label:
                        self._error(422, "label not found")
                        return
                    resolved.append(label["id"])
                if method == "PUT":
                    issue["label_ids"] = resolved
                else:
                    issue["label_ids"] = list(dict.fromkeys(issue["label_ids"] + resolved))
                self._json(200, [dict(l) for l in mock.labels.get((owner, repo), []) if l["id"] in issue["label_ids"]])
                return
            if method == "DELETE" and label_id_s:
                issue["label_ids"] = [x for x in issue["label_ids"] if x != int(label_id_s)]
                self._send(204)
                return

        # issue comments collection
        m = re.match(r"^/api/v1/repos/([^/]+)/([^/]+)/issues/(\d+)/comments$", path)
        if m:
            owner, repo, index_s = m.groups()
            index = int(index_s)
            issue = mock._find_issue(owner, repo, index)
            if issue is None:
                self._error(404, "issue not found")
                return
            if method == "GET":
                items = [mock._comment_public(c) for c in mock.comments.values() if c["issue_key"] == issue["key"]]
                page = int(query.get("page", ["1"])[0])
                limit = int(query.get("limit", ["30"])[0])
                start = (page - 1) * limit
                self._json(200, items[start : start + limit])
                return
            if method == "POST":
                body = json.loads(self._read_body() or b"{}")
                cid = mock._next_comment_id
                mock._next_comment_id += 1
                comment = {
                    "id": cid,
                    "issue_key": issue["key"],
                    "body": body.get("body", ""),
                    "author": "bot",
                    "created_at": "2026-12-20T10:00:00Z",
                    "updated_at": "2026-12-20T10:00:00Z",
                }
                mock.comments[cid] = comment
                self._json(201, mock._comment_public(comment))
                return

        # single comment endpoint
        m = re.match(r"^/api/v1/repos/([^/]+)/([^/]+)/issues/comments/(\d+)$", path)
        if m:
            owner, repo, cid_s = m.groups()
            cid = int(cid_s)
            comment = mock.comments.get(cid)
            if comment is None:
                self._error(404, "comment not found")
                return
            if method == "GET":
                self._json(200, mock._comment_public(comment))
                return
            if method == "PATCH":
                body = json.loads(self._read_body() or b"{}")
                comment["body"] = body.get("body", comment["body"])
                comment["updated_at"] = "2026-12-20T11:00:00Z"
                self._json(200, mock._comment_public(comment))
                return
            if method == "DELETE":
                mock.comments.pop(cid, None)
                self._send(204)
                return

        # issues collection
        m = re.match(r"^/api/v1/repos/([^/]+)/([^/]+)/issues$", path)
        if m:
            owner, repo = m.groups()
            if (owner, repo) not in mock.repos:
                self._error(404, "repo not found")
                return
            if method == "GET":
                state = query.get("state", ["open"])[0]
                itype = query.get("type", [None])[0]
                items = []
                for issue in mock.issues.values():
                    if issue["owner"] != owner or issue["repo"] != repo:
                        continue
                    if state != "all" and issue["state"] != state:
                        continue
                    if itype == "issues" and issue.get("pull_request"):
                        continue
                    if itype == "pulls" and not issue.get("pull_request"):
                        continue
                    items.append(mock._issue_public(issue))
                items.sort(key=lambda x: x["number"])
                page = int(query.get("page", ["1"])[0])
                limit = int(query.get("limit", ["30"])[0])
                start = (page - 1) * limit
                self._json(200, items[start : start + limit])
                return
            if method == "POST":
                body = json.loads(self._read_body() or b"{}")
                if not body.get("title"):
                    self._error(422, "title required")
                    return
                index = mock.repo_issues.get((owner, repo), 0) + 1
                mock.repo_issues[(owner, repo)] = index
                iid = mock._next_issue_id
                mock._next_issue_id += 1
                issue = {
                    "id": iid,
                    "key": (owner, repo, index),
                    "owner": owner,
                    "repo": repo,
                    "index": index,
                    "title": body["title"],
                    "body": body.get("body", ""),
                    "state": "closed" if body.get("closed") else "open",
                    "author": "bot",
                    "assignees": list(body.get("assignees") or []),
                    "label_ids": list(body.get("labels") or []),
                    "milestone": body.get("milestone"),
                    "due_date": body.get("due_date"),
                    "created_at": "2026-12-20T09:00:00Z",
                    "updated_at": "2026-12-20T09:00:00Z",
                    "closed_at": "2026-12-20T09:05:00Z" if body.get("closed") else None,
                }
                mock.issues[issue["key"]] = issue
                self._json(201, mock._issue_public(issue))
                return

        # issue by index
        m = re.match(r"^/api/v1/repos/([^/]+)/([^/]+)/issues/(\d+)$", path)
        if m:
            owner, repo, index_s = m.groups()
            index = int(index_s)
            issue = mock._find_issue(owner, repo, index)
            if issue is None:
                self._error(404, "issue not found")
                return
            if method == "GET":
                self._json(200, mock._issue_public(issue))
                return
            if method == "PATCH":
                body = json.loads(self._read_body() or b"{}")
                for field in ("title", "body", "assignees", "milestone", "due_date"):
                    if field in body:
                        issue[field] = body[field]
                if "state" in body:
                    issue["state"] = body["state"]
                    issue["closed_at"] = (
                        "2026-12-20T09:30:00Z" if body["state"] == "closed" else None
                    )
                if body.get("unset_due_date"):
                    issue["due_date"] = None
                issue["updated_at"] = "2026-12-20T09:20:00Z"
                self._json(200, mock._issue_public(issue))
                return
            if method == "DELETE":
                mock.issues.pop(issue["key"], None)
                for p in mock.projects.values():
                    for col in p["columns"]:
                        if issue["key"] in col["cards"]:
                            col["cards"].remove(issue["key"])
                self._send(204)
                return

        self._error(404, "not found")

    def _dispatch_web(self, method: str, path: str, query: dict):
        mock = self.mock
        mock.web_paths.append(path)
        if not path.startswith("/api/"):
            mock.last_web_headers = {k.lower(): v for k, v in self.headers.items()}

        # User settings page (cookie validation route)
        m = re.match(r"^/user/settings$", path)
        if m and method == "GET":
            if not self._web_session_ok():
                self._send(303, b"", "text/plain", {"Location": "/user/login"})
                return
            body = (
                '<html><body><form><input name="name" value="bot" '
                'data-name="bot" autofocus required maxlength="40"></form>'
                "</body></html>"
            ).encode()
            self._send(200, body, "text/html; charset=utf-8")
            return

        # projects list
        m = re.match(r"^/([^/]+)/-/projects$", path)
        if m and method == "GET":
            if not self._require_web_auth():
                return
            org = m.group(1)
            state = query.get("state", ["open"])[0]
            q = query.get("q", [None])[0]
            self._send(
                200,
                mock._projects_list_html(org, state, q=q).encode(),
                "text/html; charset=utf-8",
            )
            return

        # project board
        m = re.match(r"^/([^/]+)/-/projects/(\d+)$", path)
        if m and method == "GET":
            if not self._require_web_auth():
                return
            org, pid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != org:
                self._error(404, "project not found")
                return
            self._send(200, f'<html><body>{mock._cards_html(project)}</body></html>'.encode(), "text/html; charset=utf-8")
            return

        # create project
        m = re.match(r"^/([^/]+)/-/projects/new$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner = m.group(1)
            payload = self._payload()
            mock.last_project_create_form = payload
            if not payload.get("title"):
                self._error(422, "title required")
                return
            if not mock.fail_project_create_silently:
                mock.create_project_in_memory(
                    owner,
                    str(payload.get("title", "")),
                    str(payload.get("content", "")),
                    str(payload.get("template_type", "none")),
                    str(payload.get("card_type", "images_and_text")),
                )
            self._send(
                303,
                b"",
                "text/plain",
                {"Location": f"/{owner}/-/projects"},
            )
            return

        # project edit form
        m = re.match(r"^/([^/]+)/-/projects/(\d+)/edit$", path)
        if m:
            if not self._require_web_auth():
                return
            owner, pid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            if method == "GET":
                self._send(
                    200,
                    mock._project_edit_html(project).encode(),
                    "text/html; charset=utf-8",
                )
                return
            if method == "POST":
                if not self._same_origin_ok():
                    self._error(403, "cross-origin request detected")
                    return
                payload = self._payload()
                mock.last_project_edit_form = payload
                if not payload.get("title"):
                    self._error(422, "title required")
                    return
                if not mock.fail_project_edit_silently:
                    project["title"] = str(payload.get("title", project["title"]))
                    if "content" in payload:
                        project["description"] = str(payload["content"])
                    if payload.get("card_type"):
                        project["card_type"] = str(payload["card_type"])
                self._send(
                    303,
                    b"",
                    "text/plain",
                    {"Location": f"/{owner}/-/projects"},
                )
                return

        # project open/close
        m = re.match(r"^/([^/]+)/-/projects/(\d+)/(open|close)$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, pid_s, action = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            if not mock.fail_project_status_silently:
                project["state"] = "open" if action == "open" else "closed"
            self._json(
                200,
                {"redirect": f"/{owner}/-/projects/{project['id']}"},
            )
            return

        # project delete
        m = re.match(r"^/([^/]+)/-/projects/(\d+)/delete$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, pid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            if not mock.fail_project_delete_silently:
                mock.projects.pop(int(pid_s), None)
            self._json(200, {"redirect": f"/{owner}/-/projects"})
            return

        # move columns (project reorder)
        m = re.match(r"^/([^/]+)/-/projects/(\d+)/move$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, pid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            try:
                body = json.loads(self._read_body() or b"{}")
            except ValueError:
                body = {}
            mock.last_columns_move = body
            if not mock.fail_columns_move_silently:
                sorting = {
                    int(item["columnID"]): int(item.get("sorting", 0))
                    for item in body.get("columns", [])
                }
                for column in project["columns"]:
                    if column["id"] in sorting:
                        column["sorting"] = sorting[column["id"]]
                project["columns"].sort(key=lambda c: c["sorting"])
            self._json(200, {"ok": True})
            return

        # create column
        m = re.match(r"^/([^/]+)/-/projects/(\d+)$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, pid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            payload = self._payload()
            mock.last_column_form = payload
            if not payload.get("title"):
                self._error(422, "title required")
                return
            if not mock.fail_column_create_silently:
                cid = mock._next_column_id
                mock._next_column_id += 1
                color = str(payload.get("color") or "") or None
                max_sorting = max(
                    (c.get("sorting", 0) for c in project["columns"]),
                    default=-1,
                )
                project["columns"].append(
                    {
                        "id": cid,
                        "title": str(payload.get("title", "")),
                        "sorting": max_sorting + 1,
                        "color": color,
                        "cards": [],
                        "default": not project["columns"],
                    }
                )
            self._json(200, {"ok": True})
            return

        # edit/delete column and set default
        m = re.match(r"^/([^/]+)/-/projects/(\d+)/(\d+)$", path)
        if m and method in {"PUT", "DELETE"}:
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, pid_s, cid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            column = next(
                (c for c in project["columns"] if c["id"] == int(cid_s)), None
            )
            if column is None:
                self._error(404, "column not found")
                return
            if method == "PUT":
                payload = self._payload()
                mock.last_column_form = payload
                if not mock.fail_column_edit_silently:
                    if payload.get("title") is not None:
                        column["title"] = str(payload.get("title"))
                    if "color" in payload:
                        column["color"] = str(payload.get("color") or "") or None
                self._json(200, {"ok": True})
                return
            if not mock.fail_column_delete_silently:
                project["columns"] = [
                    c for c in project["columns"] if c["id"] != int(cid_s)
                ]
                if column.get("default") and project["columns"]:
                    project["columns"][0]["default"] = True
            self._json(200, {"ok": True})
            return

        m = re.match(r"^/([^/]+)/-/projects/(\d+)/(\d+)/default$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, pid_s, cid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != owner:
                self._error(404, "project not found")
                return
            column = next(
                (c for c in project["columns"] if c["id"] == int(cid_s)), None
            )
            if column is None:
                self._error(404, "column not found")
                return
            if not mock.fail_column_default_silently:
                for item in project["columns"]:
                    item["default"] = item["id"] == int(cid_s)
            self._json(200, {"ok": True})
            return

        # move issue in column
        m = re.match(r"^/([^/]+)/-/projects/(\d+)/(\d+)/move$", path)
        if m and method == "POST":
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            org, pid_s, cid_s = m.groups()
            project = mock.projects.get(int(pid_s))
            if not project or project["owner"] != org:
                self._error(404, "project not found")
                return
            body = json.loads(self._read_body() or b"{}")
            for item in body.get("issues", []):
                mock.move_issue(int(pid_s), int(cid_s), int(item["issueID"]), int(item.get("sorting", 0)))
            self._json(200, {"ok": True})
            return

        # issue <-> project binding
        m = re.match(r"^/([^/]+)/([^/]+)/issues/(\d+)/info$", path)
        if m and method == "GET":
            if not self._require_web_auth():
                return
            owner, repo, index_s = m.groups()
            issue = mock._find_issue(owner, repo, int(index_s))
            if issue is None:
                self._error(404, "issue not found")
                return
            self._json(200, mock._issue_public(issue))
            return

        # issue <-> project binding
        m = re.match(r"^/([^/]+)/([^/]+)/issues/projects$", path)
        if m and method == "POST":
            mock.last_bind_headers = {k.lower(): v for k, v in self.headers.items()}
            if not self._require_web_auth():
                return
            if not self._same_origin_ok():
                self._error(403, "cross-origin request detected")
                return
            owner, repo = m.groups()
            if (owner, repo) not in mock.repos:
                self._error(404, "repo not found")
                return
            form = parse_qs(self._read_body().decode("utf-8"), keep_blank_values=True)
            mock.last_bind_form = form
            try:
                pid = int(form.get("id", ["0"])[0])
            except ValueError:
                pid = 0
            ids_raw = form.get("issue_ids", [""])[0]
            ids = [int(x) for x in ids_raw.split(",") if x.strip().isdigit()]
            if pid > 0 and mock.fail_bind_silently:
                self._json(200, {"ok": True})
                return
            if pid == 0 and mock.fail_unbind_silently:
                self._json(200, {"ok": True})
                return
            if pid > 0 and pid not in mock.projects:
                self._error(404, "project not found")
                return
            mock.bind_issue(owner, repo, pid, ids)
            self._json(200, {"ok": True})
            return

        self._error(404, "not found")


def start_mock_forgejo(mock: MockForgejo | None = None):
    mock = mock or MockForgejo()

    class Handler(_Handler):
        pass

    Handler.mock = mock
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return mock, server
