# AGENTS_MEMORY

Обновлено: 2026-12-20 (вечер)  
Статус: реализован сервис FEA v0.1 на Python/FastAPI (управление ишуями,
комментариями, лейблами и привязка ишуев к проектам Forgejo). Каталог
браузерных маршрутов Forgejo 17.0.4 синхронизирован с генератором
(§4.3/§4.6). Добавлено виденье продукта: web-UI, FEA-пользователи,
два вида токенов, YAML-редактор claims. Git-репозитория в `/mnt/FEA`
фактически нет (`.git` пуст).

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
- **Редактор токена**: тумблеры `read`/`write` (r/w/rw, цвета + буквы),
  сводка «где ещё выдано право», YAML снизу, синхронизация в обе стороны,
  серверная валидация, секрет показывается один раз.
- **YAML claims**: `expiresAt` (ISO 8601 / .NET `"o"`, UTC),
  `forgejoAPIVersion`, claims `r|w|rw|x`; канонический вид — разрежённый,
  `x` нормализуется в отсутствие; неизвестный claim/значение/дубликат/
  отсутствие `expiresAt`/дата в прошлом — ошибка.
- **Доступ FEA**: собственные JWT, роли `admin`/`user`, первичный админ
  (пароль печатается один раз), регистрация администратором, OpenAPI.

Синхронизированы: `README.md` (ссылка), `docs/permissions.md` (виды токенов,
claims и YAML), `docs/decisions.md` (ADR-009…011, уточнение ADR-007),
`docs/roadmap.md` (UI/JWT/YAML во v0.2, обновлены открытые вопросы).

## Реализация v0.1 (2026-12-20)

Код в `/mnt/FEA`:

- `fea/app.py` — FastAPI-приложение, `/api/v1`, middleware (лимит тела,
  нормализация пути, запрет method override/Upgrade), аудит, единый формат
  ошибок, OpenAPI `/api/v1/openapi.json`.
- `fea/auth.py`, `fea/authz.py`, `fea/claims.py`, `fea/crypto.py` — action
  tokens `fea_act_<id>_<secret>` (SHA-256, constant-time), YAML claims
  (`r/w/rw/x`, `.NET`-даты, `x` нормализуется в отсутствие, запрет
  неизвестных ключей/дубликатов/якорей/алиасов), опциональные ограничения
  `repos`/`projects`, rate limit.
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
- `fea/db.py` — SQLite WAL: `forgejo_users`, `tokens`, `audit_log`.
- `fea/cli.py` — `keygen`, `serve`, `fj-user add/list/check`,
  `token create/list/revoke/reissue`, `audit list`.
- `tests/` — 31 тест (`python3 -m unittest discover -s tests -v`):
  mock Forgejo 17.0.4 (API + web), CRUD ишуев/комментариев/лейблов,
  привязка к проекту, колонки, swallowed 200, истёкшая сессия, права/
  scopes, claims YAML, rate limit, лимит тела, path/override, аудит,
  CLI-цикл create→reissue→revoke.
- Документация: `README.md` (quick start), `docs/api.md` (эндпоинты/DTO),
  `docs/decisions.md` (ADR-012: Python/FastAPI вместо Go в v0.1).

Документация API (2026-12-21): OpenAPI `/api/v1/openapi.json` дополнен
описанием сервиса, тегами (`health`, `auth`, `issues`, `comments`, `labels`,
`projects`), summary/description и описаниями параметров для всех ручек,
Pydantic-схемами ответов (`fea/schemas.py`: `IssueOut`, `CommentOut`,
`LabelOut`, `ProjectCardOut`, `BoardOut`, `ErrorEnvelope` и др.) и
Bearer-схемой `ActionToken`; Swagger UI `/api/v1/docs`, `/` редиректит на неё.
Чек-лист реализованного/запланированного — `docs/status.md` (ссылки из
README и roadmap).

Известные ограничения v0.1: проекты только уровня организации
(`/{org}/-/projects`), web-UI/control API/FEA-пользователи не реализованы,
rate limit только по токену (не по IP), лимит тела проверяется по
`Content-Length`.

## Что осталось (опционально)

1. Решить, нужно ли коммитить изменения. В `/mnt/FEA/.git` сейчас пустой
   каталог, git-репозитория фактически нет; `git status` падает с
   `not a git repository`.
2. Открытые вопросы виденья: самостоятельная регистрация (выкл./инвайты),
   JWT-схема, grace-период при перевыпуске, обязательность
   `forgejoAPIVersion`, хранение ресурсов claims, матрица claims, история
   версий прав в аудите.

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
