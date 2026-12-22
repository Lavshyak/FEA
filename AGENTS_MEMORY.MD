# AGENTS_MEMORY

FEA **v0.2** (`0.2.0`) — action-based шлюз перед Forgejo 17.0.4 на
Python/FastAPI + SQLite. Этот файл хранит только нетривиальные факты и грабли,
которые трудно восстановить из кода. Историю правок и даты сюда не добавлять;
актуальные ограничения — в `README.md` («Статус»), исправленные находки — в
`docs/findings.md`, каталог браузерных маршрутов — в
`docs/forgejo-browser-api.md`.

В `/mnt/FEA` нет рабочего git-репозитория (`.git` пуст).

## Правила проверки

- Полный прогон включает `tests/test_e2e_live.py` и изолированные проверки:

  ```bash
  FEA_E2E_ENV_FILE=/tmp/opencode/fea-live/e2e.env \
    python3 -m unittest discover -s tests -v
  ```

  Нужны запущенные Forgejo (`127.0.0.1:3002`) и FEA (`127.0.0.1:18088`);
  процесс FEA перезапускается после правок кода. Без стенда обычный
  `python3 -m unittest discover -s tests` даёт 87 тестов, OK (13 skipped) —
  это не полная проверка live-части. `FEA_E2E_ISOLATED=0` отключает
  изолированные проверки rate limit/`forgejo_mode`.
- После изменения описаний/схем в `fea/app.py` или `fea/schemas.py`
  перегенерировать `docs/openapi.json`:
  `python3 -m fea openapi --output docs/openapi.json`.
  `test_openapi_artifact_is_committed_and_current` сверяет артефакт.
- `--config` у CLI ставится до подкоманды: `python3 -m fea --config ... serve`.
- Найденные баги и несоответствия записывать в `docs/findings.md`.

## Forgejo 17.0.4: нетривиальные факты

### Cross-origin защита и cookie

- CSRF-токена `_csrf` нет: используется Go `http.NewCrossOriginProtection()`.
  `GET`/`HEAD`/`OPTIONS` проходят всегда; небезопасные методы требуют
  `Sec-Fetch-Site: same-origin`/`none` либо совпадения `Origin` с `Host`.
  Web-адаптер сам отправляет `Sec-Fetch-Site: same-origin` и `Origin`;
  `ignoreCSRF` только у Git HTTP/LFS и OAuth-маршрутов.
- Cookie сессии по умолчанию `session`, `HttpOnly`, `SameSite=Lax`.
- Session-cookie не принимается на `/api/v1/user` (`401 token is required`).
  Проверка логина идёт через web `GET /user/settings`: логин берётся из
  `input name="name"` (`value` или `data-name`), редирект на `/user/login`
  означает невалидную сессию. Mock Forgejo повторяет это поведение.

### Проекты и браузерные маршруты

- В `/api/v1` проектов нет; операции идут через web-маршруты
  `/{username}/-/projects...` (`username` — организация или пользователь).
- Привязка ишуя: `POST /{owner}/{repo}/{issues|pulls}/projects`,
  тело `application/x-www-form-urlencoded`:
  `id=<projectID>&issue_ids=<internalIssueID>[,...]`.
  `issue_ids` — внутренние `Issue.ID`, не `index`/`number`. `id > 0` —
  добавить (колонка по умолчанию, если не переместить отдельно), `id == 0`
  или нечисловой `id` (UI шлёт `id=undefined`) — удалить.
- Handler глотает `ErrPermissionDenied`, отдаёт `200 {"ok":true}` даже при
  пустом/несуществующем `issue_ids`. Результат нельзя считать доказанным без
  проверки; `project.issue.add/remove` после web-вызова проверяют состояние.
  Middleware проверяет проект только при `id > 0`.
- Внутренний ID ишуя по `owner/repo#index`:
  - REST: `GET /api/v1/repos/{owner}/{repo}/issues/{index}`;
  - web: `GET /{owner}/{repo}/issues/{index}/info` (используется в
    `forgejo_mode=web`).
- Тело формы собирается адаптером из проверенных целых; в `repo` можно
  передавать имя в том же owner, что и проект, либо `Owner/repo`. Чужой
  owner/тип — ошибка.
- Колонки/перемещения: `POST .../projects/{id}/move` (JSON
  `{"columns":[{"columnID":1,"sorting":0}]}`), `POST
  .../projects/{id}/{columnID}/move` (JSON
  `{"issues":[{"issueID":123,"sorting":0}]}`).
- Каталог `docs/forgejo-browser-api.md` + CSV/JSON сгенерирован из Forgejo
  `v17.0.4` (`routers/web/web.go` и др.): 750 уникальных `method+path`,
  33 категории, `other` нет. Генератор — `/tmp/opencode/generate_browser_doc.py`
  (рядом `extract_routes.py`, `categorize.py`, исходники в
  `/tmp/opencode/forgejo`). Руками `docs/forgejo-browser-api.md`,
  `docs/forgejo-browser-routes.csv/json` не править. При извлечении вручную
  добавляется `POST /-/fetch-redirect`; не путать с `/api/v1`, `/api/packages`,
  `/api/actions*`, `/v2` и install-маршрутами — они не входят в 750.

## Claims и allowlist'ы

- `fea/claims.py`: `ACTION_KINDS` — единый источник истины, покрывает ровно
  `KNOWN_ACTIONS` (проверка при импорте). Категории только `read` и `write`;
  `issue.update` — write-only (для чтения нужен `issue.read: r`).
- Нормализация значений при разборе/сохранении (не ошибка, чтобы старые
  токены не сломали аутентификацию):
  - read-only: `rw` → `r`, `w` отбрасывается;
  - write-only: `rw` → `w`, `r` отбрасывается;
  - `x` отбрасывается всегда и эквивалентен отсутствию claim.
  `Claims.has()` дополнительно проверяет категорию, поэтому вручную
  собранные `r`/`w` не дают лишних прав.
- Ресурсы `repos`/`projects` — строгие allowlist'ы: пустой или отсутствующий
  список запрещает всё. Шаблоны обязаны содержать `/` с непустыми частями;
  голые `app`/`Board`/`1` дают `400` при валидации, а вручную собранные
  `Claims` с такими шаблонами ничего не матчат. Матчинг только по полному
  `owner/name`, `owner/id`, `owner/title` (fnmatch, без учёта регистра).
- `project.read`/`project.issue.list` фильтруют карточки по `allows_repo`;
  явный `?repo=` вне allowlist — `403`. Проектные изменения проверяют и
  `projects`, и `repos`.
- UI получает `ACTION_KINDS` из `GET /` (подстановка JSON вместо
  `__FEA_CLAIM_KINDS__` в `index.html`). Порядок ключей задаёт порядок строк
  в UI и каноническом YAML. При добавлении action обновить `ACTION_KINDS`,
  схемы/OpenAPI, тесты и `docs/claims.md`/`docs/permissions.md`.
- Канонический YAML разрежённый: пустые claims, `x` и неприменимые значения
  не сохраняются; комментарии теряются.

## Аутентификация, сессии, безопасность

- Action-токены `fea_act_<id>_<secret>`, control-токены `fea_ctl_<id>_<secret>`.
  В БД только SHA-256 хэш секрета и `token_prefix`; сравнение constant-time.
  Плоскости разделены middleware: action не принимается control API и наоборот.
- Отзыв обратимый (`DELETE .../tokens/{id}`), безвозвратное удаление —
  `POST .../tokens/{id}/delete` (алиас `DELETE .../permanent`). Перевыпуск
  `POST .../reissue`: без тела сохраняет claims/срок и реактивирует токен; с
  `ttl_minutes` ставит `expiresAt = now + X` минут. Старый секрет умирает сразу.
  В web-UI последнее X хранится в `localStorage` (`fea.reissueMinutes`).
- JWT/cookie FEA-пользователей: серверный реестр `fea_sessions`
  (`jti, user_id, created_at, expires_at, revoked_at`). Запись создаётся при
  login/refresh и проверяется на каждом запросе; без записи — `401 FEA
  session is not recognized`. `refresh` ротирует сессию, `logout` отзывает
  текущую, смена/сброс пароля, роли или `disabled` отзывают все сессии.
  После смены пароля `app.js` вызывает `loseSession()`.
- CSRF для cookie-сессии: заголовок `X-FEA-CSRF`; для `must_change_password`
  control API отвечает `403 PASSWORD_CHANGE_REQUIRED`.
- Rate limit в памяти процесса, атомарный `RateLimiter.consume(buckets)`
  (проверка всех бакетов до инкремента), `429` + `Retry-After`:
  - login: `login-user:{ip}:{normalized_username}` и `login-ip:{ip}`
    (`login_rate_limit`, `login_ip_rate_limit`);
  - action API: `token:{id}` + `action-ip:{ip}`;
  - control token: `control-token:{id}` + `control-ip:{ip}`;
  - JWT/cookie: `control-ip:{ip}` + `fea-session:{user_id}`.
  `X-Forwarded-For` игнорируется: `client_ip()` берёт `request.client.host`,
  в `fea/cli.py` uvicorn запускается с `proxy_headers=False`,
  `forwarded_allow_ips=None` (иначе uvicorn сам подменяет host из XFF).
  В аудит login пишется `actor_id=fea_login:<username>` до `consume_or_429`,
  чтобы попытки с `429` тоже попадали; пароль не пишется.
- Лимит тела считается по фактически прочитанным байтам через
  `request.stream()` (включая chunked без `Content-Length`), при превышении
  ранний `413`. Принятое тело кэшируется в `request._body` — иначе
  Starlette `_CachedRequest` отдаёт downstream пустое тело. Нечисловой/
  отрицательный `Content-Length` → `400`, завышенный → `413`.
- Защита последнего администратора: `db.update_fea_user_protecting_admins`
  делает чтение/подсчёт/`UPDATE` в одной транзакции `BEGIN IMMEDIATE` и
  возвращает `updated|conflict|not_found`; сервис маппит в `200/409/404`.
- `forgejo_mode`:
  - `hybrid` — REST API + web;
  - `api` — web-адаптер не создаётся, проектные маршруты и cookie-мутации
    `/api/v1/forgejo-users` удаляются из роутера; `GET /forgejo-users`
    остаётся (поэтому `POST` на collection даёт `405`);
  - `web` — удаляются `/api/v1/repos/...`; внутренний ID ишуя берётся через
    web `/issues/{index}/info`.
  Защита повторена в сервисах, адаптерах и CLI (`fj-user add/check`).
- `verify_cookie` идёт через web `/user/settings`, не через API.

## Хранилище, CLI, конфиг

- SQLite WAL, таблицы: `fea_users`, `fea_sessions`, `forgejo_users`, `tokens`,
  `audit_log`. `tokens.kind` — `action`/`control`; `owner` — строковая метка,
  `owner_user_id` — ссылка на `fea_users.id`; `forgejo_user_id` только у
  action. У `fea_users` есть `status` (`active`/`disabled`) и
  `must_change_password`; у `forgejo_users` — `base_url`, `session_ciphertext`,
  `status`, `expires_at`. Cookie шифруется AES-GCM; ключ шифрования хранится
  отдельно (файл/env, права `600`).
- `fea/cli.py`: `keygen`, `serve`, `openapi`, `fj-user add/list/check`,
  `fea-user create/list/reset-password`,
  `token create/list/revoke/reissue/delete`, `audit list`.
  `token create --kind action` требует `--forgejo-user <id>` (и допускает
  `--owner`), `--kind control` требует `--fea-user <id>` и роль admin.
  Права передаются `--claims-file` или `--claims-stdin`.
- `GET /` отдаёт статический web-UI (`fea/static/index.html`, `app.js`,
  `app.css`) без сборщика; Swagger UI — `/api/v1/docs`.

## Live E2E и скриншоты

- `tests/test_e2e_live.py` запускается только при `FEA_BASE_URL` (или
  `FEA_E2E_ENV_FILE`), без него live-классы пропускаются. Изолированные
  проверки rate limit/`forgejo_mode` требуют `FEA_CONFIG` и `FEA_TOKENS_FILE`:
  копируют SQLite через backup API во временный каталог, поднимают
  `python3 -m fea ... serve` на свободном порту. Секреты/PAT/cookie/JWT не
  хардкодятся и не печатаются; временные токены отзываются в `addCleanup`.
- Особенности стенда: `Content-Length: abc` отклоняет uvicorn plain-text
  `400` до ASGI; `GET /users/feabot/projects/1` — `404` (это org-проект); в
  пользовательском проекте `repo` без owner означает `feabot/<repo>`, чужой
  owner — `400`; в сыром socket-запросе нельзя делать `shutdown(SHUT_WR)` до
  чтения ответа; на основном стенде логин ограничен 30/мин на IP (один
  полный прогон ~8 попыток).
- Скриншоты `docs/screenshots/` снимаются headless Chromium по CDP без
  Playwright: временная БД в `/tmp/opencode/fea-demo/` + `serve`, затем
  `chromium --headless=new --remote-debugging-port=9222
  --remote-allow-origins='*'`, Python `websockets` +
  `Emulation.setDeviceMetricsOverride`/`Page.captureScreenshot`
  (`captureBeyondViewport`), вызовы глобальных функций UI через
  `Runtime.evaluate`. Прокрутка модалки — `#token-modal.scrollTop`; для
  чистого логина — `Network.clearBrowserCookies`. У action-токенов в демо-БД
  `owner_user_id = NULL`, иначе появляется лишнее «владелец admin».
