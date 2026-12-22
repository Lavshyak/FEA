# General Forgejo 17.0.4 facts

Verified on `17.0.4+gitea-1.22.0`. Repo-useful general facts for FEA; no environment/secret details.

## Token scopes

- Tokens are limited by route-scope groups: `read:issue`/`write:issue`, `read:repository`/`write:repository`, `read:organization`/`write:organization`, etc.
- `write:issue` allows not only creating an issue but also editing/closing/deleting it and changing labels/milestones. No separate "only add issue to project" permission in 17.0.4.
- Repo-specific tokens exist since v15, but the scope set is still limited (`repository`/`issue`); still not action-level permissions.
- There is no Projects REST API in 17.0.4: `/api/v1/orgs/{org}/projects`, `/api/v1/repos/{owner}/{repo}/projects`, `/api/v1/projects` all return `404`. Projects exist only in the web UI/web routes.

## Cross-origin protection and cookies

- No `_csrf` token: Go `http.NewCrossOriginProtection()` is used. `GET`/`HEAD`/`OPTIONS` always pass; unsafe methods require `Sec-Fetch-Site: same-origin`/`none` or `Origin` matching `Host`. The web adapter sends `Sec-Fetch-Site: same-origin` and `Origin` itself; `ignoreCSRF` only applies to Git HTTP/LFS and OAuth routes.
- Session cookie is `session` by default, `HttpOnly`, `SameSite=Lax`.
- Session cookie is not accepted on `/api/v1/user` (`401 token is required`). Login check goes through web `GET /user/settings`: login is read from `input name="name"` (`value` or `data-name`); redirect to `/user/login` means invalid session. Mock Forgejo repeats this behavior.

## Projects and browser routes

- There is no project API in `/api/v1`; operations go through web routes `/{username}/-/projects...` (`username` is an organization or user).
- Issue binding: `POST /{owner}/{repo}/{issues|pulls}/projects`, body `application/x-www-form-urlencoded`: `id=<projectID>&issue_ids=<internalIssueID>[,...]`. `issue_ids` are internal `Issue.ID`, not `index`/`number`. `id > 0` adds (default column unless moved separately); `id == 0` or non-numeric `id` (UI sends `id=undefined`) removes.
- Handler swallows `ErrPermissionDenied` and returns `200 {"ok":true}` even with empty/non-existent `issue_ids`. Cannot trust the result without verification; `project.issue.add/remove` must verify state after the web call. Middleware checks the project only when `id > 0`.
- Internal issue ID from `owner/repo#index`:
  - REST: `GET /api/v1/repos/{owner}/{repo}/issues/{index}`;
  - web: `GET /{owner}/{repo}/issues/{index}/info` (used in `forgejo_mode=web`).
- Form body is built by the adapter from validated integers; `repo` may be a name under the same owner as the project or `Owner/repo`. Foreign owner/type is an error.
- Columns/moves: `POST .../projects/{id}/move` (JSON `{"columns":[{"columnID":1,"sorting":0}]}`), `POST .../projects/{id}/{columnID}/move` (JSON `{"issues":[{"issueID":123,"sorting":0}]}`).
- Project browser routes: `/{username}/-/projects` (`GET` list, `GET .../{id}` board, moves, etc.); repo projects: `/{username}/{reponame}/projects`.
- Full browser route catalog for 17.0.4 lives in `docs/forgejo-browser-api.md` (generated; do not edit by hand).
