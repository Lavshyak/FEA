# AGENTS_MEMORY

Обновлено: 2026-12-21  
Статус: FEA **v0.2** на Python/FastAPI (`0.2.0`): action/control API, web-UI,
FEA-пользователи и JWT-сессии, два вида токенов, редактор claims с двусторонней
синхронизацией YAML, аудит, OpenAPI-артефакт. Каталог браузерных маршрутов
Forgejo 17.0.4 синхронизирован с генератором (750 маршрутов). Git-репозитория
в `/mnt/FEA` фактически нет (`.git` пуст).

> **Правила ведения этого файла.** `AGENTS_MEMORY.MD` предназначен только для
> нетривиальных, неочевидных фактов и грабель, которые трудно восстановить из
> кода. Его нужно **поддерживать в актуальном состоянии**: при изменениях
> обновлять устаревшие утверждения и удалять неверное/уже не действующее, а не
> только дописывать новые разделы. Перед записью сверяйся с кодом и тестами;
> исторические даты и хронологию правок сюда не тащить, если они не объясняют
> текущее поведение или причину решения.

## Правила проверки

- Прогонять **все** тесты, включая live E2E (`tests/test_e2e_live.py`) и
  изолированные проверки, а не только `unittest discover` без env. Обычный
  прогон без окружения помечает 13 E2E-тестов как skipped — это не считается
  полной проверкой.
- Полный прогон на локальном стенде:

  ```bash
  FEA_E2E_ENV_FILE=/tmp/opencode/fea-live/e2e.env \
    python3 -m unittest discover -s tests -v
  ```

  Нужны запущенные Forgejo (`127.0.0.1:3002`) и FEA (`127.0.0.1:18088`),
  причём процесс FEA должен быть перезапущен после правок кода. Для прогона
  без изолированных тестов можно задать `FEA_E2E_ISOLATED=0`, но полный
  прогон — без этого флага.

## Фиксация найденных проблем

Найденные баги/обходы/несоответствия сразу записывать с контекстом
(воспроизведение, стенд, причина, влияние) в `docs/findings.md`, не дожидаясь
исправления. Исправления — отдельно, по договорённости.

## Цель проекта

FEA — action-based шлюз перед Forgejo для ИИ-агентов. Нужно понимать, какие
браузерные (не `/api/v1`) HTTP-маршруты Forgejo 17.0.4 использует UI, чтобы
закрыть gap-операции, в первую очередь проекты/доски и привязку ишуев к проекту.

## Что уже сделано

- Клонирован Forgejo тега `v17.0.4` в `/tmp/opencode/forgejo`
  (коммит `a6161221d8ee540e12e947f9ce8deca6acde2404`, 2026-12-17;
  соответствует инстансу `17.0.4+gitea-1.22.0`).
- Написан парсер `/tmp/opencode/extract_routes.py`.
- Извлечено **750** уникальных пар `method + path`:
  - `routers/web/web.go` — 727;
  - `routers/web/githttp.go` — 22;
  - `POST /-/fetch-redirect` — 1, вручную из `routers/init.go:184`
    (`common.FetchRedirectDelegate`), т.к. маршрут не в `web.go`.
- Методы: `GET` 381, `POST` 328, `OPTIONS` 17, `HEAD` 11, `*` 6,
  `DELETE` 4, `PUT` 3.
- Категоризатор `/tmp/opencode/categorize.py` разнёс все 750 маршрутов по
  **33** категориям; неклассифицированных (`other`) нет, дублей `method+path`
  нет.
- Сгенерирован итоговый документ `/mnt/FEA/docs/forgejo-browser-api.md`
  (около 104 КБ): методика, сводка, механика браузерных запросов, проекты и
  ишуи, gap-анализ, полный каталог 750 маршрутов.
- Рядом лежат машинночитаемые артефакты:
  - `/mnt/FEA/docs/forgejo-browser-routes.csv` — 750 строк;
  - `/mnt/FEA/docs/forgejo-browser-routes.json` — 750 записей.
- Обновлены существующие документы FEA:
  - `README.md` — ссылка на новый каталог, убрано утверждение про CSRF-форму;
  - `docs/architecture.md` — web-адаптер отправляет `Sec-Fetch-Site`/`Origin`,
    из схемы убрано поле `csrf_token`;
  - `docs/security.md` — CrossOriginProtection вместо `_csrf`;
  - `docs/decisions.md` — ADR-008 про CrossOriginProtection;
  - `docs/forgejo-notes.md` — фактические браузерные пути проектов и раздел
    про cross-origin защиту;
  - `docs/roadmap.md` — хранение cookie без CSRF-токена;
  - `docs/api.md` — ссылка на каталог и уточнение про проектный gap.

## Ключевые нетривиальные факты

### 1. CSRF-токена `_csrf` в Forgejo 17.0.4 нет

Используется стандартный Go `http.NewCrossOriginProtection()`:
`routers/web/web.go:249-313`, проверка в `verifyAuthWithOptions`.

- `GET`/`HEAD`/`OPTIONS` всегда проходят.
- `Sec-Fetch-Site: same-origin` или `none` — проходят.
- Если `Sec-Fetch-Site` отсутствует:
  - нет `Origin` — запрос считается same-origin/не-браузерным и проходит;
  - host из `Origin` совпадает с `Host` — проходит;
  - иначе `403` с текстом `cross-origin request detected...`.
- `ignoreCSRF` (`DisableCSRF: true`) только у Git HTTP, Git LFS,
  OAuth token/keys/introspect и `/login/oauth/userinfo`.
- Для FEA web-адаптера: хранить cookie сессии и отправлять
  `Sec-Fetch-Site: same-origin` (либо корректный `Origin`) для
  `POST`/`PUT`/`DELETE`/`PATCH`. Токен `_csrf` получать не нужно.
- Cookie сессии: имя по умолчанию `session`, `HttpOnly`, `SameSite=Lax`
  по умолчанию (`modules/setting/session.go`, `modules/web/middleware/cookie.go`).

### 2. Проекты: браузерные пути, а не REST API

В `/api/v1` 17.0.4 проектов нет. Реальные браузерные маршруты:

- владелец/организация: `/{username}/-/projects`
  (`GET` список, `GET .../{id}` доска, `POST .../{id}/{columnID}/move` и т.п.);
- репозиторий: `/{username}/{reponame}/projects`;
- привязка ишуя:
  `POST /{username}/{reponame}/{type:^(issues|pulls)$}/projects`
  → `repo.UpdateIssueProject`.

Важно: `username` в `/{username}/-/projects` может быть и организацией, и
пользователем; это не `/api/v1/orgs/{org}/projects`.

### 3. Привязка ишуя к проекту

Маршрут:
`POST /{owner}/{repo}/{issues|pulls}/projects`
(в `web.go:1448`, middleware `reqRepoIssuesOrPullsWriter`,
`context.EnsureOrg()`, `reqRepoOrOwnerProjectReader`).

Тело — **`application/x-www-form-urlencoded`** (`URLSearchParams`), не JSON:

```text
id=<projectID>&issue_ids=<internalIssueID>[,<internalIssueID>...]
```

- `issue_ids` — **внутренние ID ишуев** (`Issue.ID`), не `index`/`number`;
  `getActionIssues` (`routers/web/repo/issue.go:2216`) парсит их через запятую.
- `id > 0` — добавить в проект; колонка не передаётся, используется колонка
  проекта по умолчанию (`IssueAssignOrRemoveProject(..., projectID, 0)`).
- `id == 0` — удалить ишуй из проекта.
- Если ишуй уже в этом проекте — no-op.
- Создаётся системный комментарий `CommentTypeProject`.
- `reqRepoOrOwnerProjectReader` до handler проверяет `id > 0`:
  проект должен существовать и быть доступен owner/repo; иначе `404`/`403`.
- В самом handler `UpdateIssueProject` ошибка `util.ErrPermissionDenied`
  **проглатывается** (`continue`), после цикла всё равно `ctx.JSONOK()`.
  Поэтому `200 {"ok":true}` не всегда доказывает, что ишуй привязан.
- Если `issue_ids` пуст, `getActionIssues` вернёт `nil`, цикл не выполнится,
  ответ всё равно `200 {"ok":true}`. FEA должен валидировать вход сам.

### 4. Очистка проекта в UI — не `action=clear`

В `templates/repo/issue/view_content/sidebar/projects.tmpl` пункт
«clear_projects» — это `.no-select.item` **без** `data-id`.

JS `selectItem` (`web_src/js/features/repo-legacy.js`) для такого пункта
вызывает:

```js
updateIssuesMeta(url, '', issue_id, $(this).data('id'))
```

то есть для проектов уходит `action=''`, `issue_ids=<ID>`, `id=undefined`
(`URLSearchParams` превращает `undefined` в строку `"undefined"`).
`ctx.FormInt64("id")` (`services/context/base.go:207`) при ошибке парсинга
возвращает `0`, поэтому ишуй удаляется. Для labels/assignees используется
другой обработчик (`initListSubmits`), который действительно отправляет
`action=clear` и `id=''`.

Следствие: в `docs/forgejo-browser-api.md` §4.3 это уже исправлено — описано
фактическое поведение проекта и отдельно поведение labels/assignees.

### 5. Создание ишуя сразу в проекте

- GET-форма создания: query `project=<id>`; в данных ставится
  `redirect_after_creation=project`.
- POST `/{owner}/{repo}/issues/new` (`repo.NewIssuePost`):
  `CreateIssueForm` содержит `ProjectID`, в шаблоне скрытое поле
  `name="project_id"` (`templates/repo/issue/new_form.tmpl:84`).
- Если `project_id > 0`, после создания вызывается `updateIssueProject`;
  при `redirect_after_creation=project` — JSON-редирект на доску проекта.
- Это браузерный путь; для FEA он не заменяет REST-создание ишуя.

### 6. Форматы JSON для колонок/перемещений

- `POST .../projects/{id}/move` → `project.MoveColumns`
  (`routers/web/shared/project/column.go`):
  ```json
  {"columns":[{"columnID":1,"sorting":0}]}
  ```
- `POST .../projects/{id}/{columnID}/move` → `org.MoveIssues` /
  `repo.MoveIssues`; структура `MovedIssuesOption`
  (`modules/structs/project.go`):
  ```json
  {"issues":[{"issueID":123,"sorting":0}]}
  ```
- `PUT .../projects/{id}/{columnID}` → `EditProjectColumn`:
  форма/JSON `title`, `color`, `sorting`.
- `POST .../projects/{id}` → `CreateColumnInProject`:
  `title` (обязателен, до 100), `color` (до 7).

### 7. Полезный JSON для ишуя

`GET /{owner}/{repo}/{issues|pulls}/{index}/info` → `repo.GetIssueInfo`
(`routers/web/repo/issue.go:2256`) возвращает `convert.ToIssue` с внутренним
`id`, `number`, `title`, `body`, `state` и т.д. Позволяет получить внутренний
ID ишуя по `owner/repo#index` без парсинга HTML.

## Что сделано в продолжении (2026-12-20)

1. Исправлен `docs/forgejo-browser-api.md` §4.3 (и генератор
   `/tmp/opencode/generate_browser_doc.py`):
   - тело запроса UI: `action=&issue_ids=<ID>&id=<projectID>`;
   - для проекта «clear_projects» UI шлёт `action=''`, `issue_ids=<ID>`,
     `id=undefined` (`URLSearchParams` → строка `"undefined"`), а
     `ctx.FormInt64` при ошибке парсинга возвращает `0` → удаление;
   - `action` handler не читает; `id=0` или любой нечисловой `id` означает
     удаление;
   - `200 {"ok":true}` возвращается при пустом/несуществующем `issue_ids` и
     при проглоченной `ErrPermissionDenied`; middleware
     `reqRepoOrOwnerProjectReader` проверяет проект только при `id > 0`
     (`404` — нет проекта/не тот owner, `403` — нет прав/unit);
   - при удалении системный комментарий создаётся только если ишуй ранее был
     в проекте.
2. Перегенерированы `docs/forgejo-browser-api.md`, CSV и JSON
   (`750/750` маршрутов, 33 категории).
3. Синхронизированы `docs/api.md` (добавлены требования к предварительной
   проверке проекта/внутренних ID ишуев, оговорка про `200 {"ok":true}` и
   таблица соответствия операций FEA браузерным маршрутам) и
   `docs/forgejo-notes.md` (уточнение про `id=0`/`id=undefined` и ответ `200`).

## Виденье продукта (2026-12-20)

Источник — `моевиденье.txt`. Зафиксировано в новом `docs/vision.md`:

- **Нейминг** (квалификатор обязателен, слово «пользователь»/«токен» без него
  запрещено):
  1. `Forgejo user` / `fjUser` — аккаунт в Forgejo, от имени которого ходит FEA;
  2. `FEA user` / `feaUser` — человек, входящий в web-UI FEA;
  3. `token owner` / `subject` (`sub`) — от чьего имени действует токен;
  4. `action token` / `actToken`, префикс `fea_act_` — действия над Forgejo;
  5. `control token` / `ctlToken`, префикс `fea_ctl_` — управление FEA.
- **UI**: главный экран — пользователи Forgejo с их action-токенами
  (имя, `expiresAt`, остаток, бейджи claims, «изменить»/«перевыпустить»);
  добавление пользователя Forgejo вставкой cookie; добавление токена.
- **Редактор токена**: тумблеры только доступных действию режимов (у
  read-only — `r`, у write-only — `w`, у `issue.update` — `r`/`w` и `rw`),
  сводка «где ещё выдано право», YAML снизу, синхронизация в обе стороны,
  серверная валидация, секрет показывается один раз.
- **YAML claims**: `expiresAt` (ISO 8601 / .NET `"o"`, UTC),
  `forgejoAPIVersion`, claims `r|w|rw|x`; канонический вид — разрежённый,
  `x` нормализуется в отсутствие; семантика значений зависит от действия
  (`ACTION_KINDS`, см. раздел о нормализации ниже); неизвестный claim/значение/
  дубликат/отсутствие `expiresAt`/дата в прошлом — ошибка.
- **Доступ FEA**: собственные JWT, роли `admin`/`user`, первичный админ
  (пароль печатается один раз), регистрация администратором, OpenAPI.
  Роль `user` может управлять пользователями Forgejo (список/добавление/
  обновление cookie/проверка), создавать action-токены (владелец — сам
  пользователь) и видеть/обслуживать только свои токены; control-токены и
  изменение claims/привязки у существующих токенов — только `admin`.

Синхронизированы: `README.md` (ссылка), `docs/permissions.md` (виды токенов,
claims и YAML), `docs/decisions.md` (ADR-009…011, уточнение ADR-007),
`docs/roadmap.md` (UI/JWT/YAML во v0.2, обновлены открытые вопросы).

## Реализация (ядро v0.1 от 2026-12-20, расширено в v0.2)

Код в `/mnt/FEA`:

- `fea/app.py` — FastAPI-приложение, `/api/v1`, middleware (лимит тела,
  нормализация пути, запрет method override/Upgrade), аудит, единый формат
  ошибок, OpenAPI `/api/v1/openapi.json`.
- `fea/auth.py`, `fea/authz.py`, `fea/claims.py`, `fea/crypto.py` — action
  tokens `fea_act_<id>_<secret>` (SHA-256, constant-time), YAML claims
  (`r/w/rw/x`, `.NET`-даты, `x` нормализуется в отсутствие, запрет
  неизвестных ключей/дубликатов/якорей/алиасов), allowlist-ресурсы
  `repos`/`projects` (пустой список = запрет всех ресурсов, не «без
  ограничений»), rate limit. Позже добавлены control-токены
  `fea_ctl_*`, JWT FEA-пользователей (`jwt_auth.py`), CSRF
  `X-FEA-CSRF`, `passwords.py` (argon2id).
- `fea/services/control.py` — FEA-пользователи, пользователи Forgejo,
  action/control-токены, валидация claims, аудит; первичный админ и защита
  от потери последнего администратора. Отзыв обратимый: отозванный токен
  можно редактировать и перевыпустить. `POST /tokens/{id}/reissue` без тела
  сохраняет срок, с `ttl_minutes` ставит `expiresAt = now + X` минут (claims
  обновляются, revoked_at сбрасывается); `POST /tokens/{id}/delete` (алиас
  `DELETE .../permanent`) удаляет строку из БД. В web-UI последнее X хранится
  в `localStorage` (`fea.reissueMinutes`).
- `fea/static/` (`index.html`, `app.js`, `app.css`) — web-UI без сборщика:
  вход, токены, редактор claims/YAML, FEA-пользователи, аудит.
- `fea/forgejo/client.py` — официальный REST API: ишуи CRUD, комментарии,
  лейблы; таймауты/ретраи только для GET, лимит ответа.
- `fea/forgejo/web.py`, `fea/forgejo/parse.py` — web-адаптер: cookie
  шифруется AES-GCM, `Sec-Fetch-Site: same-origin` + `Origin`, Cookie Jar,
  `302` на логин/401/403 → сессия `expired` и `503 UPSTREAM_SESSION_EXPIRED`;
  парсинг HTML списка проектов и доски (колонки/карточки).
- `fea/services/issues.py` — ишуи, комментарии, лейблы; DTO allowlist в
  `fea/dto.py`.
- `fea/services/projects.py` — список проектов/доска/ишуи проекта,
  добавление/удаление/перемещение ишуя; перед web-вызовом внутренний ID
  ишуя берётся из REST API; после `POST .../issues/projects` результат
  проверяется чтением доски (Forgejo глотает ошибки и отдаёт
  `200 {"ok":true}`); идемпотентность добавления/удаления; `column_id`
  реализован через move.
- `fea/db.py` — SQLite WAL: `fea_users`, `fea_sessions`, `forgejo_users`,
  `tokens`, `audit_log`.
- `fea/cli.py` — `keygen`, `serve`, `openapi`, `fj-user add/list/check`,
  `fea-user create/list/reset-password`,
  `token create/list/revoke/reissue/delete`, `audit list`.
- `tests/` — 73 теста на 2026-12-21 (`python3 -m unittest discover -s tests`):
  mock Forgejo 17.0.4 (API + web), CRUD ишуев/комментариев/лейблов,
  привязка к проекту, колонки, swallowed 200, истёкшая сессия, права/
  scopes, claims YAML и категории r/w, control API, web-UI разметка,
  rate limit (login/control), лимит тела (включая chunked), path/override,
  аудит, CLI-цикл, режимы `forgejo_mode`, отзыв сессий, конкурентные
  обновления администраторов, фильтрация карточек проектов.
- Документация: `README.md` (quick start), `docs/api.md` (эндпоинты/DTO),
  `docs/decisions.md` (ADR-012: Python/FastAPI вместо Go в v0.1).

Документация API (2026-12-21): OpenAPI `/api/v1/openapi.json` дополнен
описанием сервиса, тегами (`health`, `auth`, `issues`, `comments`, `labels`,
`projects`), summary/description и описаниями параметров для всех ручек,
Pydantic-схемами ответов (`fea/schemas.py`: `IssueOut`, `CommentOut`,
`LabelOut`, `ProjectCardOut`, `BoardOut`, `ErrorEnvelope` и др.) и
Bearer-схемами `ActionToken`/`ControlToken`/`FeaJWT`/`CookieSession`;
Swagger UI `/api/v1/docs`, а `/` отдаёт web-UI.
Чек-лист реализованного/запланированного — `docs/status.md` (ссылки из
README и roadmap).

Актуальные ограничения v0.2 (подробнее — `docs/status.md`):
- rate limit хранится в памяти процесса и считается по `request.client.host`;
  доверенных reverse-proxy с `X-Forwarded-For` нет;
- отдельного idempotency-key для POST нет (идемпотентны только проектные
  добавление/удаление и отзыв токена);
- HTML-доска Forgejo парсится ограниченным набором правил под 17.0.4;
- web-UI статический, без сборщика;
- JWT/cookie, выданные до появления `fea_sessions`, после обновления
  отклоняются — нужен повторный вход.

## Открытые вопросы и следующие шаги

- Проектные операции — на официальный Project API, когда выйдет релиз Forgejo
  с `read:project`/`write:project` (сейчас web-адаптер под 17.0.4).
- Возможные улучшения v0.3: метрики/расширенный healthcheck, idempotency-key,
  конфигурация доверенных reverse-proxy для `X-Forwarded-For`, поддержка
  Gitea, упаковка в один Go-бинарник при необходимости (см. `docs/status.md`).
- Открытые продуктовые вопросы виденья (`docs/vision.md`): самостоятельная
  регистрация (выкл./инвайты), grace-период при перевыпуске, обязательность
  `forgejoAPIVersion`, хранение ресурсов claims, история версий прав в аудите.
- Решить, нужно ли коммитить изменения: в `/mnt/FEA/.git` пустой каталог,
  `git status` падает с `not a git repository`.

## Как воспроизвести

```bash
# исходники
git clone --depth 1 --branch v17.0.4 https://codeberg.org/forgejo/forgejo.git /tmp/opencode/forgejo

# извлечение и категоризация
python3 /tmp/opencode/extract_routes.py
python3 /tmp/opencode/categorize.py

# генерация docs/forgejo-browser-api.md + CSV/JSON
python3 /tmp/opencode/generate_browser_doc.py
```

Проверка:

```bash
python3 - <<'PY'
import json
r=json.load(open('/mnt/FEA/docs/forgejo-browser-routes.json'))
print(len(r), len({(x['method'],x['path']) for x in r}))
PY
```

Ожидается `750 750`.

## Осторожно

- Не добавлять в каталог `/api/v1`, `/api/forgejo/v1`, `/api/internal`,
  `/api/packages`, `/v2`, `/api/actions*` — это отдельные монтирования
  `routers/init.go`, не `routers/web`.
- Install-маршруты (`routers/install/routes.go`) не входят в 750; они
  перечислены отдельно в §6.1 документа.
- `POST /-/fetch-redirect` добавлен вручную; при повторном извлечении его
  нужно добавлять снова.
- В `docs/forgejo-notes.md` список `/api/v1/.../projects` — это пути, которые
  возвращают `404`, а не реальные браузерные маршруты.

## Обновление 2026-12-21: семантика r/w claims и скриншоты

- **Категории claims.** В `fea/claims.py` добавлен `ACTION_KINDS`
  (`read` / `write` / `readwrite`) — единый источник истины, покрывающий
  ровно `KNOWN_ACTIONS` (проверка при импорте). Read-only: `issue.read`,
  `issue.comment.read`, `issue.label.read`, `project.read`,
  `project.issue.list`. Write-only: `issue.create`, `issue.delete`,
  `issue.comment.*` (create/update/delete), `issue.label.write`,
  `project.issue.add/remove/move`. Смешанный: только `issue.update`.
- **Нормализация, а не ошибка.** `normalize_right_value(action, value)`
  оставляет только применимые к действию права:
  read-only: `rw` → `r`, `w` отбрасывается; write-only: `rw` → `w`, `r`
  отбрасывается; `x` отбрасывается всегда. Важно: это сохраняет фактически
  действовавшие права старых токенов; строгая ошибка при разборе сломала бы
  аутентификацию уже выданных токенов (`auth.py` парсит claims на каждом
  запросе, `ClaimsValidationError` → `401`). `Claims.has()` дополнительно
  проверяет `ACTION_KINDS`: read-only никогда не отдаёт `write`, write-only —
  `read`, даже если `Claims` собрать вручную.
- **Синхронизация UI.** `fea/app.py` в `GET /` подставляет JSON
  `ACTION_KINDS` в `index.html` вместо `__FEA_CLAIM_KINDS__`
  (`<script id="claim-kinds" type="application/json">`). `app.js` читает его,
  выводит только доступные тумблеры (`r` у read-only, `w` у write-only, оба
  у `issue.update`), нормализует значения в `fieldsFromClaims`/`toggleRight`.
  При добавлении action обязательно обновить `ACTION_KINDS` — порядок ключей
  задаёт порядок строк в UI и каноническом YAML.
- **OpenAPI/доки.** Описания `issue.read`/`issue.create`/`issue.delete` и
  `OPENAPI_DESCRIPTION` в `app.py` уточнены под нормализацию, поэтому после
  правок описаний нужно перегенерировать `docs/openapi.json`
  (`python3 -m fea openapi --output docs/openapi.json`; CLI-ключ `openapi`
  без `--config`). `test_openapi_artifact_is_committed_and_current` сверяет
  артефакт с генератором. `docs/permissions.md` и `docs/vision.md` обновлены.
- **Тесты.** 51 тест на тот момент (сейчас 73), `python3 -m unittest discover -s tests`.
  `test_control.py` проверяет нормализацию через `/api/v1/tokens/validate`,
  инъекцию `claim-kinds` в HTML и порядок ключей; `test_claims.py` —
  `normalize_right_value`, `ACTION_KINDS`, `has()` на вручную собранных
  claims. В `test_api.py` `issue.read: rw` теперь ожидается как `r`.
- **Скриншоты `docs/screenshots/`.** Пересняты все 9 (2026-12-22) под
  актуальное UI: read-only без `w`, write-only без `r`; `readonly-audit`
  исправлен на честный read-only набор; в карточках токенов видны кнопки
  «Перевыпустить на X мин» и «Удалить», добавлен `09-reissue-modal.jpg`
  (модалка срока перевыпуска, X по умолчанию 60). Нетривиальный способ
  пересъёмки без Playwright:
  временная БД `Database` в `/tmp/opencode/fea-demo/` с пользователями,
  токенами и аудитом → `python3 -m fea --config ... serve` (важно:
  `--config` ставится до подкоманды `serve`) → `chromium --headless=new
  --remote-debugging-port=9222 --remote-allow-origins='*'` → Python
  `websockets` CDP: `Emulation.setDeviceMetricsOverride`,
  `Page.captureScreenshot` (`captureBeyondViewport` для полной страницы),
  `Runtime.evaluate` для входа и вызовов глобальных `openTokenEditor`,
  `openReissueModal`, `switchTab`, `openForgejoModal`. Модалка прокручивается не через `window`,
  а через `#token-modal.scrollTop`; для чистого `01-login` нужно
  `Network.clearBrowserCookies` (профиль Chromium может сохранить сессию).
  Для action-токенов в демо-БД `owner_user_id = NULL`, иначе в карточках
  появляется лишнее «владелец admin» и ломается вёрстка сводки.

## Исправления findings №1–9 (2026-12-21)

Нетривиальные детали реализации (подробности — `docs/findings.md`):

- **№1 `verify_cookie`**: Forgejo 17.0.4 не принимает session-cookie на
  `/api/v1/user` (`401 token is required`). Проверка идёт через web
  `GET /user/settings`: логин берётся из `input name="name"` (`value` или
  `data-name`); редирект на `/user/login` или отсутствие поля — ошибка.
  Mock Forgejo повторяет это поведение.
- **№2 парсер проектов**: в HTML Forgejo на проект две ссылки с одинаковым
  `href`: название и `Edit`. `_ProjectsListParser` сохраняет первую непустую
  ссылку и игнорирует `Edit`; mock добавляет ссылку `Edit` в список.
- **№3 лимит тела**: `guard_and_audit` читает `request.stream()` с
  накоплением до `max_body_bytes` и при превышении сразу отдаёт `413`;
  принятое тело кэшируется в `request._body` (иначе Starlette 1.10
  `_CachedRequest` отдаёт downstream пустое тело). Нечисловой/отрицательный
  `Content-Length` → `400`, завышенный → `413`. Chunked без
  `Content-Length` ограничивается так же.
- **№4 allowlist**: `_validate_resource_list` требует `/` и непустые
  owner/name; шаблоны без `/` дают `400` при create/update/validate.
  `allows_repo`/`allows_project` матчат только `owner/name` / `owner/id` /
  `owner/title` (вручную собранные `Claims` с голыми шаблонами не матчат
  ничего).
- **№5 rate limit**: `RateLimiter.consume(buckets)` атомарно проверяет все
  бакеты и инкрементит только если все свободны. Ключи: login —
  `login-user:{ip}:{normalized_username}` (`login_rate_limit`, env
  `FEA_LOGIN_RATE_LIMIT`) и `login-ip:{ip}` (`login_ip_rate_limit`, env
  `FEA_LOGIN_IP_RATE_LIMIT`); action API — `token:{id}` + `action-ip:{ip}`;
  control token — `control-token:{id}` + `control-ip:{ip}`; JWT/cookie —
  `control-ip:{ip}` + `fea-session:{user_id}`. `429` несёт `Retry-After`.
  `client_ip()` использует `request.client.host`, `X-Forwarded-For`
  игнорируется; в `fea/cli.py` `uvicorn.run(..., proxy_headers=False,
  forwarded_allow_ips=None)` — без этого uvicorn сам подменяет
  `request.client.host` из `X-Forwarded-For` (по умолчанию доверяет
  `127.0.0.1`) и лимит по IP обходится заголовком. `auth_login` выставляет `actor_id=fea_login:{username}` до
  `consume_or_429`, чтобы `429` тоже попадал в аудит с username; после
  успеха — `fea_user:{id}`. Пароль в аудит не пишется.
- **№6 сессии**: таблица `fea_sessions(jti, user_id, created_at, expires_at,
  revoked_at)`. `_issue_session` создаёт запись при login/refresh;
  `_require_active_session` проверяет наличие/владельца/срок/отзыв при
  JWT и cookie. `refresh` выпускает новую сессию и отзывает `ctx.jti`;
  `logout` отзывает `ctx.jti`; `update_fea_user` отзывает все сессии
  пользователя при смене `password_hash`, роли или `disabled`. Старые
  JWT/cookie без записи в `fea_sessions` → `401 FEA session is not
  recognized`. В `tests/test_control.py` `jwt_headers` создаёт сессию.
  После смены пароля `app.js` вызывает `loseSession()`.
- **№7 карточки проектов**: `get_project` и `list_project_issues` (включая
  `?repo=`) пропускают только карточки с `claims.allows_repo(owner, repo)`;
  `project.read`/`project.issue.list` не раскрывают карточки репозиториев
  вне `repos`.
- **№8 последний админ**: `db.update_fea_user_protecting_admins` выполняет
  чтение/подсчёт/UPDATE в `BEGIN IMMEDIATE`, возвращает
  `updated|conflict|not_found`; `control.update_fea_user` маппит в
  `200/409/404`. Конкурентные тесты — два потока и два HTTP-клиента.
- **№9 `forgejo_mode`**: `create_app` не создаёт `WebSessionManager` в `api`,
  удаляет из роутера `/api/v1/orgs/...`, `/api/v1/users/...` и
  cookie-мутации `/forgejo-users` (`POST` collection, `/cookie`, `/check`);
  в `web` удаляет все `/api/v1/repos/...`. `services/control.py`,
  `forgejo/web.py`, `forgejo/client.py` и CLI (`fj-user add/check`) тоже
  защищают запрещённые режимы. В `web` внутренний ID ишуя берётся web
  `GET /{owner}/{repo}/issues/{index}/info` (mock Forgejo его отдаёт);
  `hybrid` использует REST API. В `api` `GET /api/v1/forgejo-users` остаётся,
  поэтому `POST` на collection даёт `405`, а не `404`.
- **OpenAPI**: после правок описаний в `fea/app.py` перегенерировать
  `docs/openapi.json` (`python3 -m fea openapi --output docs/openapi.json`);
  `test_openapi_artifact_is_committed_and_current` сверяет артефакт.

## Ресурсные allowlist'ы (2026-12-21)

- `Claims.allows_repo`/`allows_project` (`fea/claims.py`) — строгие
  allowlist'ы: пустой или отсутствующий `repos`/`projects` возвращает
  `False`, а не «разрешить всё». Права без подходящего ресурса дают `403`
  (`list_projects` при пустом `projects` отдаёт `200` с пустым `items`,
  как и при несовпадающем scope).
- В UI (`fea/static/index.html`) и доках (`docs/api.md`,
  `docs/permissions.md`, `claims.example.yml`, `README.md`, `app.py`
  OpenAPI-описание) формулировка «пустые = без ограничения» заменена на
  «пустой список = запрет всех ресурсов, перечисляйте явно».
- Тестовые `DEFAULT_CLAIMS` в `tests/test_api.py` теперь содержат
  `repos`/`projects` для всех мок-ресурсов; `tests/test_cli.py` — для
  Acme/app и Acme/1. Добавлены проверки `403` при пустых `repos`/`projects`
  (ишью, проектные операции, юнит-тесты `allows_*`). После правок описаний
  OpenAPI перегенерирован `docs/openapi.json`.

## E2E live-тесты

- Набор `tests/test_e2e_live.py` (unittest + httpx) запускается против
  стенда через `FEA_E2E_ENV_FILE=/tmp/opencode/fea-live/e2e.env` или
  экспортированные переменные; без `FEA_BASE_URL` все live-классы
  пропускаются, поэтому `python3 -m unittest discover -s tests` остаётся
  зелёным без стенда. План/чек-лист — `docs/tasks/e2e-live-tests.md`.
- Изолированные тесты rate limit и `forgejo_mode` по умолчанию включены при
  наличии `FEA_CONFIG`/`FEA_TOKENS_FILE`: копируют SQLite через backup API
  во временный каталог, поднимают `python3 -m fea ... serve` на свободном
  порту и не трогают лимиты/БД основного стенда (`FEA_E2E_ISOLATED=0`
  отключает их).
- Особенности стенда, важные для тестов: `Content-Length: abc` отклоняет
  uvicorn plain-text `400` до ASGI; `GET /users/feabot/projects/1` — `404`
  (это org-проект); в пользовательском проекте `repo` без owner означает
  `feabot/<repo>` (`403` при вне allowlist), чужой owner — `400`; сырой
  socket-запрос нельзя полузакрывать `shutdown(SHUT_WR)` до чтения ответа.
  Логин на основном стенде ограничен `30`/мин на IP: один полный live-прогон
  делает ~`8` попыток, при частых перезапусках возможен `429`.
- Секреты/JWT/cookie/PAT не хардкодятся и не печатаются; очистка ишуев идёт
  через `fjadmin`, временные токены отзываются в `addCleanup`, временные
  FEA-пользователи отключаются.

## Обновление 2026-12-22: `issue.update` — write-only

- `issue.update` переведён из категории `readwrite` в `write-only`:
  `ACTION_KINDS["issue.update"] = "write"`. Режим `r` у него ничего не
  проверял и не давал прав; теперь `r` отбрасывается, `rw` нормализуется в
  `w`. Для чтения ишуя нужен отдельный `issue.read: r`.
- `normalize_right_value` больше не содержит ветки read-write; `ACTION_KINDS`
  состоит только из `read`/`write`.
- Обновлены `claims.example.yml`, `docs/permissions.md`, `docs/claims.md`,
  `docs/vision.md`, `docs/api.md`, `docs/e2e-live-guide.md`, описание PATCH
  ишуя в `fea/app.py` (для `labels` нужен именно `issue.label.write`, без
  альтернативы `issue.update`), перегенерирован `docs/openapi.json`.
- Тесты обновлены под `w`/нормализацию; `python3 -m unittest discover -s tests`
  — 87 тестов, OK (13 skipped).
