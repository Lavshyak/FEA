# AGENTS_MEMORY

FEA **v0.2** (`0.2.8`) — action-based gateway in front of Forgejo 17.0.4 on Python/FastAPI + SQLite. This file stores only non-trivial facts and gotchas hard to recover from code. Do not add edit history/dates here; current limitations are in `README.md` ("Статус"), fixed findings in `docs/findings.md`, browser route catalog in `docs/forgejo-browser-api.md`.

General Forgejo 17.0.4 facts for this repo live in `AGENTS_MEMORY_GLOBAL_IN_PROJECT/forgejo-17.0.4.md` (token scopes, cross-origin/cookies, projects/browser routes, internal issue IDs).

## Verification rules

- Full run includes `tests/test_e2e_live.py` and isolated checks:

  ```bash
  FEA_E2E_ENV_FILE=/path/to/e2e.env \
    python3 -m unittest discover -s tests -v
  ```

  Requires running Forgejo (`127.0.0.1:3002`) and FEA (`127.0.0.1:18088`); restart the FEA process after code edits. Without the stand, plain `python3 -m unittest discover -s tests` gives 114 tests, OK (15 skipped) — not a full live check. `FEA_E2E_ISOLATED=0` disables isolated rate-limit/`forgejo_mode` checks. Verified on the local disposable stand (Forgejo 17.0.4 + FEA): full run gives 114 tests, OK, 0 skipped.
- After changing descriptions/schemas in `fea/app.py` or `fea/schemas.py`, regenerate `docs/openapi.json`: `python3 -m fea openapi --output docs/openapi.json`. `test_openapi_artifact_is_committed_and_current` checks the artifact.
- `--config` for the CLI goes before the subcommand: `python3 -m fea --config ... serve`.
- При изменениях проекта поднимать версию (patch, если не оговорено иное) и синхронно обновлять `docker-compose.yml`, `docker-compose.caddy.yml` (`image` и `build.tags`: версия + `fea:latest`), `fea/__init__.py`, `pyproject.toml`, затем `python3 -m fea openapi --output docs/openapi.json` (версия попадает в OpenAPI).
- Record found bugs/mismatches in `docs/findings.md` (fixed) and open stand issues in `docs/known-issues.md`.

## Resolved incident (live stand, 2026-12-22, closed 2026-12-23 ~00:06 UTC)

- Full incident task: `docs/incidents/2026-12-22-action-api-upstream-404.md` (status: closed, masked placeholders `<...>`).
- Cause: FEA had no Forgejo PAT (`FEA_FORGEJO_TOKEN` empty -> `token_configured=False`, anonymous -> Forgejo 404 on private repos); also team `<BOTS_TEAM>` specific repositories only listed `<REPO_FRONTEND>`.
- Fixed on stand: PAT configured, repos added to team. Verified 2026-12-23 ~00:06 UTC: GET issues on all 3 repos 200; POST + PATCH 9 issues via FEA worked, authored by `<BOT>`. Action token TTL ~10 min.
- Code-side diagnostics added 2026-12-22: `forgejo_base_url` strips trailing `/api/v1` (warn), empty `forgejo_token` warns at startup, upstream API/web errors log method/URL/status/`token_configured`/body snippet while response stays generic; tests in `TestForgejoBaseUrlAndDiagnostics`. Issue REST endpoints use global `forgejo_token` only (`forgejo_user_id` is web-adapter only) — per-user PAT / UI task: `docs/tasks/2026-12-22-pat-in-web-ui.md` (open, not implemented).
- Do not bypass with personal Forgejo token (`fj`) without asking user first.

## Forgejo 17.0.4 specifics

- General Forgejo 17.0.4 behavior (token scopes, cross-origin/cookies, projects/browser routes, internal issue IDs) is in `AGENTS_MEMORY_GLOBAL_IN_PROJECT/forgejo-17.0.4.md`. FEA-specific `docs/forgejo-notes.md` has scope/no-projects-API context.
- Deployment URL prefix (`ROOT_URL` with path, e.g. `/dev/forgejo`): HTML links in Forgejo pages carry that prefix while FEA may call Forgejo at internal root. `fea/forgejo/parse.py` regexes match the route tail allowing any leading path segments; parsed owner is checked against the expected project owner (`parse_board(html, owner=...)`), and cards of another owner get no `repo_owner`/`repo` and are dropped by `_card_allowed`. Mock: `MockForgejo.href_prefix`.
- Private Forgejo web pages answer `404` (not `302 /user/login`) when the cookie session is invalid. `WebSessionManager.request` on `404` calls `check_session` (`GET /user/settings`): invalid -> cookie marked `expired` + `503 UPSTREAM_SESSION_EXPIRED`; valid -> `404 Project not found`. Mock: `MockForgejo.web_hide_unauthorized`.
- `docs/forgejo-browser-api.md` + CSV/JSON generated from Forgejo `v17.0.4` (`routers/web/web.go` etc.): 750 unique `method+path`, 33 categories, no `other`. Do not edit `docs/forgejo-browser-api.md`, `docs/forgejo-browser-routes.csv/json` by hand. Manual extraction adds `POST /-/fetch-redirect`; do not confuse with `/api/v1`, `/api/packages`, `/api/actions*`, `/v2` and install routes — they are not in the 750.

## Project/column management (v0.2.8)

- Web routes in Forgejo 17.0.4: create `POST /{owner}/-/projects/new` returns 303 without id -> FEA diffs project list (title filter, open/closed) before/after; edit `POST /{owner}/-/projects/{id}/edit` form `title`, `content`, `card_type` (edit form has hidden `card_type`); status `POST .../{id}/open` or `/close` (state values are `open`/`closed`, route suffix is `open`/`close`); delete `POST .../{id}/delete`.
- Columns: create `POST .../{id}` form `title`,`color` (`color` only 6-digit `#rrggbb`; `#rgb` or non-hex makes Forgejo return HTTP 500); edit `PUT .../{id}/{columnID}` form `title`,`color` (JSON/form `sorting` causes HTTP 500); delete `DELETE .../{id}/{columnID}` (deleting the default column returns HTTP 500 in Forgejo -> FEA pre-checks and returns 409 CONFLICT); default `POST .../{id}/{columnID}/default`; reorder `POST .../{id}/move` JSON `{"columns":[{"columnID":N,"sorting":i},...]}` (FEA API takes full `column_ids` permutation).
- Board parser reads `state` from status button (`close`=>open, `open`=>closed), column `data-sorting`, color from inline style `background`, `default` = absence of `default-project-column-show` link. `WebSessionManager.request(..., allow_redirect=True)` returns `(status, location)` for non-login 3xx; all management ops verify by re-reading board/list/edit form and return `502 UPSTREAM_ERROR` if unconfirmed.
- Live test cleanup must delete created projects via FEA (no Projects REST API); disposable projects under Acme/feabot.

## Claims and allowlists

- `fea/claims.py`: `ACTION_KINDS` is the single source of truth and covers exactly `KNOWN_ACTIONS` (checked at import). Categories are only `read` and `write`; `issue.update` is write-only (reading needs `issue.read: r`). Project management claims are write-only: `project.create/update/delete`, `project.column.create/update/delete/move/default`; `project.read`/`project.issue.list` stay read-only. `project.create` authorizes by new project title (`Owner/Title` or `Owner/*`), because id is not known before creation.
- Value normalization on parse/save (not an error, so old tokens do not break authentication):
  - read-only: `rw` -> `r`, `w` dropped;
  - write-only: `rw` -> `w`, `r` dropped;
  - `x` always dropped and equivalent to absent claim.
  `Claims.has()` additionally checks category, so manually assembled `r`/`w` do not grant extra rights.
- Resources `repos`/`projects` are strict allowlists: empty or missing list forbids everything. Templates must contain `/` with non-empty parts; bare `app`/`Board`/`1` give `400` at validation, and manually assembled `Claims` with such templates match nothing. Matching is only by full `owner/name`, `owner/id`, `owner/title` (fnmatch, case-insensitive).
- `project.read`/`project.issue.list` filter cards by `allows_repo`; explicit `?repo=` outside allowlist -> `403`. Project changes check both `projects` and `repos`.
- UI gets `ACTION_KINDS` from `GET /` (JSON substitution instead of `__FEA_CLAIM_KINDS__` in `index.html`). Key order sets UI row order and canonical YAML order. When adding an action, update `ACTION_KINDS`, schemas/OpenAPI, tests and `docs/claims.md`/`docs/permissions.md`.
- Canonical YAML is sparse: empty claims, `x` and inapplicable values are not saved; comments are lost.

## Authentication, sessions, security

- Action tokens `fea_act_<id>_<secret>`, control tokens `fea_ctl_<id>_<secret>`. DB stores only SHA-256 hash of the secret and `token_prefix`; comparison is constant-time. Planes are separated by middleware: action is not accepted by control API and vice versa.
- Revoke is reversible (`DELETE .../tokens/{id}`), permanent delete is `POST .../tokens/{id}/delete` (alias `DELETE .../permanent`). Reissue `POST .../reissue`: without body keeps claims/expiry and reactivates token; with `ttl_minutes` sets `expiresAt = now + X` minutes. Old secret dies immediately. Web UI stores last X in `localStorage` (`fea.reissueMinutes`).
- JWT/cookie FEA users: server-side registry `fea_sessions` (`jti, user_id, created_at, expires_at, revoked_at`). Single sliding HttpOnly cookie `fea_session` holds JWT with `session_ttl_seconds` (7d default) matching DB row expiry; CSRF derived from `jti` (stable across refresh/tabs). `refresh` extends session expiry and reissues JWT for same `jti`; `logout` revokes current and deletes cookie; password change/reset, role change or `disabled` revoke all sessions. After password change `app.js` calls `loseSession()`. No separate refresh cookie (added briefly then removed: useless when both cookies same jar/domain).
- CSRF for cookie session: header `X-FEA-CSRF`; for `must_change_password` control API responds `403 PASSWORD_CHANGE_REQUIRED`.
- Rate limit in process memory, atomic `RateLimiter.consume(buckets)` (checks all buckets before increment), `429` + `Retry-After`:
  - login: `login-user:{ip}:{normalized_username}` and `login-ip:{ip}` (`login_rate_limit`, `login_ip_rate_limit`);
  - action API: `token:{id}` + `action-ip:{ip}`;
  - control token: `control-token:{id}` + `control-ip:{ip}`;
  - JWT/cookie: `control-ip:{ip}` + `fea-session:{user_id}`.
  `X-Forwarded-For` is ignored: `client_ip()` uses `request.client.host`, in `fea/cli.py` uvicorn starts with `proxy_headers=False`, `forwarded_allow_ips=None` (otherwise uvicorn substitutes host from XFF). Audit login writes `actor_id=fea_login:<username>` before `consume_or_429` so `429` attempts are logged too; password is not written.
- Body limit is counted by actually read bytes via `request.stream()` (including chunked without `Content-Length`), early `413` on exceed. Accepted body is cached in `request._body` — otherwise Starlette `_CachedRequest` gives downstream an empty body. Non-numeric/negative `Content-Length` -> `400`, too large -> `413`.
- Last-admin protection: `db.update_fea_user_protecting_admins` does read/count/`UPDATE` in one `BEGIN IMMEDIATE` transaction and returns `updated|conflict|not_found`; service maps to `200/409/404`.
- `forgejo_mode`:
  - `hybrid` — REST API + web;
  - `api` — web adapter is not created, project routes and cookie mutations `/api/v1/forgejo-users` are removed from router; `GET /forgejo-users` remains (so `POST` on collection gives `405`);
  - `web` — `/api/v1/repos/...` is removed; internal issue ID is taken via web `/issues/{index}/info`.
  Protection is repeated in services, adapters and CLI (`fj-user add/check`).
- `verify_cookie` goes through web `/user/settings`, not API.

## Storage, CLI, config

- Per-user Forgejo PAT (v0.2.5): stored encrypted in `forgejo_users.pat_ciphertext` (AES-GCM, AAD `fea-forgejo-pat-v1`, separate from cookie AAD) with `pat_checked_at`; validated via `GET /api/v1/user` with `Authorization: token <PAT>` and login must equal `forgejo_users.username`; cleared on username change via cookie. REST API resolves PAT by `ctx.forgejo_user_id`, falls back to global `forgejo_token`/`FEA_FORGEJO_TOKEN`. Control API: `POST/DELETE /api/v1/forgejo-users/{id}/pat`, optional `forgejo_pat` in token create/update; PAT is never returned (only `has_pat`/`pat_checked_at`). Available in `hybrid`/`api`; in `web` REST is off so PAT is unused. Tests: `tests/test_pat.py`.

- SQLite WAL, tables: `fea_users`, `fea_sessions`, `forgejo_users`, `tokens`, `audit_log`. `tokens.kind` is `action`/`control`; `owner` is a string label, `owner_user_id` references `fea_users.id`; `forgejo_user_id` only for action. `fea_users` has `status` (`active`/`disabled`) and `must_change_password`; `forgejo_users` has `base_url`, `session_ciphertext`, `status`, `expires_at`. Cookie is AES-GCM encrypted; encryption key stored separately (file/env, mode `600`).
- `fea/cli.py`: `keygen`, `serve`, `openapi`, `fj-user add/list/check`, `fea-user create/list/reset-password`, `token create/list/revoke/reissue/delete`, `audit list`. `token create --kind action` requires `--forgejo-user <id>` (and allows `--owner`); `--kind control` requires `--fea-user <id>` and admin role. Rights are passed via `--claims-file` or `--claims-stdin`.
- `GET /` serves static web UI (`fea/static/index.html`, `app.js`, `app.css`) without a bundler; Swagger UI at `/api/v1/docs`.

## Live E2E and screenshots

- `tests/test_e2e_live.py` runs only with `FEA_BASE_URL` (or `FEA_E2E_ENV_FILE`), otherwise live classes are skipped. Isolated rate-limit/`forgejo_mode` checks require `FEA_CONFIG` and `FEA_TOKENS_FILE`: copy SQLite via backup API to a temp dir, start `python3 -m fea ... serve` on a free port. Secrets/PAT/cookie/JWT are not hardcoded or printed; temp tokens are revoked in `addCleanup`.
- Stand quirks: `Content-Length: abc` is rejected by uvicorn plain-text `400` before ASGI; `GET /users/feabot/projects/1` -> `404` (org project); in a user project `repo` without owner means `feabot/<repo>`, foreign owner -> `400`; raw socket request must not `shutdown(SHUT_WR)` before reading response; main stand login is limited to 30/min per IP (one full run ~8 attempts).
- Screenshots in `docs/screenshots/` are taken with headless Chromium via CDP without Playwright: temp demo DB + `serve`, then `chromium --headless=new --remote-debugging-port=9222 --remote-allow-origins='*'`, Python `websockets` + `Emulation.setDeviceMetricsOverride`/`Page.captureScreenshot` (`captureBeyondViewport`), calls to global UI functions via `Runtime.evaluate`. Modal scroll — `#token-modal.scrollTop`; clean login — `Network.clearBrowserCookies`. Action tokens in demo DB have `owner_user_id = NULL`, otherwise extra "владелец admin" appears.
