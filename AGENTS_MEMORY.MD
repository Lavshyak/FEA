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
  от потери последнего администратора.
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
- `fea/db.py` — SQLite WAL: `fea_users`, `forgejo_users`, `tokens`,
  `audit_log`.
- `fea/cli.py` — `keygen`, `serve`, `openapi`, `fj-user add/list/check`,
  `fea-user create/list/reset-password`, `token create/list/revoke/reissue`,
  `audit list`.
- `tests/` — 51 тест на 2026-12-21 (`python3 -m unittest discover -s tests`):
  mock Forgejo 17.0.4 (API + web), CRUD ишуев/комментариев/лейблов,
  привязка к проекту, колонки, swallowed 200, истёкшая сессия, права/
  scopes, claims YAML и категории r/w, control API, web-UI разметка,
  rate limit, лимит тела, path/override, аудит, CLI-цикл.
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
- rate limit по токену, не по IP; лимит тела проверяется по `Content-Length`;
- отдельного idempotency-key для POST нет (идемпотентны только проектные
  добавление/удаление и отзыв токена);
- HTML-доска Forgejo парсится ограниченным набором правил под 17.0.4;
- web-UI статический, без сборщика.

## Открытые вопросы и следующие шаги

- Проектные операции — на официальный Project API, когда выйдет релиз Forgejo
  с `read:project`/`write:project` (сейчас web-адаптер под 17.0.4).
- Возможные улучшения v0.3: метрики/расширенный healthcheck, idempotency-key,
  rate limit по IP, поддержка Gitea, упаковка в один Go-бинарник при
  необходимости (см. `docs/status.md`).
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
- **Тесты.** 51 тест, `python3 -m unittest discover -s tests`.
  `test_control.py` проверяет нормализацию через `/api/v1/tokens/validate`,
  инъекцию `claim-kinds` в HTML и порядок ключей; `test_claims.py` —
  `normalize_right_value`, `ACTION_KINDS`, `has()` на вручную собранных
  claims. В `test_api.py` `issue.read: rw` теперь ожидается как `r`.
- **Скриншоты `docs/screenshots/`.** Пересняты все 8 под новое UI
  (read-only без `w`, write-only без `r`; `readonly-audit` исправлен на
  честный read-only набор). Нетривиальный способ пересъёмки без Playwright:
  временная БД `Database` в `/tmp/opencode/fea-demo/` с пользователями,
  токенами и аудитом → `python3 -m fea --config ... serve` (важно:
  `--config` ставится до подкоманды `serve`) → `chromium --headless=new
  --remote-debugging-port=9222 --remote-allow-origins='*'` → Python
  `websockets` CDP: `Emulation.setDeviceMetricsOverride`,
  `Page.captureScreenshot` (`captureBeyondViewport` для полной страницы),
  `Runtime.evaluate` для входа и вызовов глобальных `openTokenEditor`,
  `switchTab`, `openForgejoModal`. Модалка прокручивается не через `window`,
  а через `#token-modal.scrollTop`; для чистого `01-login` нужно
  `Network.clearBrowserCookies` (профиль Chromium может сохранить сессию).
  Для action-токенов в демо-БД `owner_user_id = NULL`, иначе в карточках
  появляется лишнее «владелец admin» и ломается вёрстка сводки.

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
