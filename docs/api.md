# FEA API

## Общие правила

- База: `/api/v1`
- Action API: `Authorization: Bearer fea_act_<id>_<secret>`
- Control API: `Authorization: Bearer <JWT>` или `Bearer fea_ctl_<id>_<secret>`,
  либо HttpOnly cookie `fea_session` (для изменяющих запросов нужен
  `X-FEA-CSRF`)
- Формат: JSON, UTF-8
- Сгенерированная OpenAPI-спецификация хранится в репозитории:
  [`openapi.json`](openapi.json) (`python -m fea openapi --output docs/openapi.json`)
- Версионирование через `/api/v1`
- Пагинация: `limit` (максимум ограничен правами токена), `cursor`/`page`
- Все ответы — собственные DTO FEA, не сырой JSON Forgejo.

## Ошибки

Единый формат:

```json
{
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "Permission denied"
  }
}
```

Коды:

| HTTP | code | Когда |
|---:|---|---|
| 400 | `INVALID_REQUEST` | Неверные параметры/тело |
| 401 | `UNAUTHENTICATED` | Нет/неверный/истёкший FEA-токен |
| 403 | `PERMISSION_DENIED` | Права недостаточно / неверный CSRF |
| 403 | `PASSWORD_CHANGE_REQUIRED` | Временный пароль ещё не сменён |
| 404 | `NOT_FOUND` | Объект не найден или скрыт политикой |
| 409 | `CONFLICT` | Конфликт состояния |
| 413 | `INVALID_REQUEST` | Тело запроса больше лимита |
| 429 | `RATE_LIMITED` | Превышен лимит |
| 502 | `UPSTREAM_ERROR` | Ошибка Forgejo |
| 503 | `UPSTREAM_SESSION_EXPIRED` | Истекла сессия Forgejo |
| 503 | `UPSTREAM_UNAVAILABLE` | Forgejo недоступен |

## Эндпоинты

### Служебные

```text
GET /api/v1/healthz          # без авторизации, только статус
GET /api/v1/openapi.json     # OpenAPI-спецификация
GET /api/v1/me               # токен/пользователь и его права, без секрета
```

### Аутентификация FEA

```text
POST /api/v1/auth/login      # логин/пароль -> JWT, CSRF и HttpOnly cookie fea_session
GET  /api/v1/auth/session    # текущий FEA-пользователь, CSRF, срок действия
POST /api/v1/auth/refresh    # новый JWT/CSRF и переустановка cookie
POST /api/v1/auth/logout     # очистка cookie
POST /api/v1/auth/password   # смена пароля (снимает must_change_password)
```

JWT — для web-UI и FEA-пользователей; action/control token — для
автоматизации. Плоскости не взаимозаменяемы: action token не принимается в
control API, control token не принимается в action API. Для cookie-сессии
изменяющие запросы (`POST`/`PATCH`/`PUT`/`DELETE`) обязаны передавать
`X-FEA-CSRF`. Пока `must_change_password=true`, control API отвечает
`403 PASSWORD_CHANGE_REQUIRED`. Первичный администратор создаётся при первом
запуске (`FEA_PRIMARY_ADMIN_USERNAME`, по умолчанию `admin`), его временный
пароль печатается в stdout один раз.

### Управление (control plane)

Требует JWT FEA-пользователя, cookie-сессию или `control token`; `action token`
получает `403`. Роль `admin` управляет пользователями и любыми токенами; роль
`user` видит и меняет только свои токены.

```text
GET    /api/v1/fea-users
POST   /api/v1/fea-users                  # admin: создать пользователя FEA
PATCH  /api/v1/fea-users/{user_id}        # admin: роль/статус
POST   /api/v1/fea-users/{user_id}/reset-password

GET    /api/v1/forgejo-users
POST   /api/v1/forgejo-users              # admin: добавить по cookie
GET    /api/v1/forgejo-users/{user_id}
POST   /api/v1/forgejo-users/{user_id}/cookie
POST   /api/v1/forgejo-users/{user_id}/check

GET    /api/v1/tokens                     # admin — все, user — только свои
POST   /api/v1/tokens                     # admin: action/control, claims YAML или JSON
POST   /api/v1/tokens/validate            # проверка YAML и канонизация
GET    /api/v1/tokens/{token_id}
PATCH  /api/v1/tokens/{token_id}
POST   /api/v1/tokens/{token_id}/reissue
DELETE /api/v1/tokens/{token_id}          # отзыв (идемпотентно)

GET    /api/v1/audit                      # admin: последние записи аудита
```

Тело создания токена — те же поля, что в YAML (см.
[`vision.md`](vision.md), §4): `expiresAt`, `forgejoAPIVersion`, claims
`r|w|rw|x`. Ответ содержит секрет один раз. Для `action` требуется
`forgejo_user_id`; для `control` он запрещён, а владельцем становится текущий
FEA-пользователь. Cookie Forgejo и хэши паролей/секретов в ответы и аудит не
попадают.

### Ишуи

Требуют action token (`fea_act_*`). Права проверяются по claims токена и
явным allowlist'ам `repos`/`projects` из claims YAML: пустой или
отсутствующий список означает запрет всех репозиториев/проектов
соответственно.

```text
GET    /api/v1/repos/{owner}/{repo}/issues
POST   /api/v1/repos/{owner}/{repo}/issues
GET    /api/v1/repos/{owner}/{repo}/issues/{index}
PATCH  /api/v1/repos/{owner}/{repo}/issues/{index}
DELETE /api/v1/repos/{owner}/{repo}/issues/{index}

GET    /api/v1/repos/{owner}/{repo}/issues/{index}/comments
POST   /api/v1/repos/{owner}/{repo}/issues/{index}/comments
PATCH  /api/v1/repos/{owner}/{repo}/issues/{index}/comments/{comment_id}
DELETE /api/v1/repos/{owner}/{repo}/issues/{index}/comments/{comment_id}

GET    /api/v1/repos/{owner}/{repo}/labels
PUT    /api/v1/repos/{owner}/{repo}/issues/{index}/labels
POST   /api/v1/repos/{owner}/{repo}/issues/{index}/labels
DELETE /api/v1/repos/{owner}/{repo}/issues/{index}/labels/{label_id}
```

Создание ишуя (`issue.create: w`):

```json
{
  "title": "Заголовок",
  "body": "Описание",
  "labels": [1],
  "assignees": ["bot"],
  "milestone": 2,
  "due_date": "2027-01-01T00:00:00Z"
}
```

`GET .../issues` принимает `state=open|closed|all`, `page`, `limit` (1..100),
`q`, `sort`, `labels`, `milestones`, `since`, `before`, `created_by`,
`assigned_by`, `mentioned_by`, `type=issues|pulls`. Ответ:
`{"items": [IssueDTO], "page": 1, "limit": 30}`.

`PATCH .../issues/{index}` (`issue.update: rw`, а для поля `labels` —
`issue.label.write` или `issue.update`) принимает `title`, `body`,
`state=open|closed`, `assignees`, `labels`, `milestone`, `due_date`,
`unset_due_date`. Закрытие/переоткрытие — через `state`.

Ответы — собственные DTO (`index`, `title`, `body`, `state`, `author`,
`assignees`, `labels`, `milestone`, `comments_count`, `is_locked`,
`is_pull_request`, даты, относительный `url`), сырые поля Forgejo
(`repository`, `original_author`, `assets` и т.п.) не отдаются.

Доступные claims:

```text
issue.read, issue.create, issue.update, issue.delete,
issue.comment.read, issue.comment.create, issue.comment.update,
issue.comment.delete, issue.label.read, issue.label.write,
project.read, project.issue.list, project.issue.add,
project.issue.remove, project.issue.move
```

Ключи claims YAML — явные allowlist'ы ресурсов: `repos: ["Owner/repo", "Other/*"]`
и `projects: ["Owner/1", "Owner/ProjectName"]`. Если ключ отсутствует или список
пуст, не разрешён ни один репозиторий/проект соответственно (deny-by-default);
для действий над репозиторием/проектом ресурс нужно перечислить явно. Действует
и ACL Forgejo-аккаунта.

### Проекты

В Forgejo 17.0.4 REST API проектов отсутствует, поэтому перечисленные проектные
эндпоинты FEA реализуются через фиксированные браузерные маршруты web-адаптера
(см. [forgejo-browser-api.md](forgejo-browser-api.md), раздел 4).

```text
# проекты организации
GET    /api/v1/orgs/{org}/projects
GET    /api/v1/orgs/{org}/projects/{project_id}
GET    /api/v1/orgs/{org}/projects/{project_id}/issues
POST   /api/v1/orgs/{org}/projects/{project_id}/issues
DELETE /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}?repo={repo}
POST   /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}/move

# проекты уровня пользователя Forgejo (не организации)
GET    /api/v1/users/{username}/projects
GET    /api/v1/users/{username}/projects/{project_id}
GET    /api/v1/users/{username}/projects/{project_id}/issues
POST   /api/v1/users/{username}/projects/{project_id}/issues
DELETE /api/v1/users/{username}/projects/{project_id}/issues/{issue_index}?repo={repo}
POST   /api/v1/users/{username}/projects/{project_id}/issues/{issue_index}/move
```

Оба набора используют общую сервисную логику и браузерные маршруты Forgejo
`/{owner}/-/projects...`; репозиторий в `repo` должен принадлежать тому же
владельцу, что и проект.

Добавление ишуя в проект:

```http
POST /api/v1/orgs/HistoryGraphOrganization/projects/1/issues
```

```json
{
  "repo": "history-graph-frontend",
  "issue_index": 4,
  "column_id": 2
}
```

`repo` — имя репозитория в той же организации (или `Owner/repo`);
`column_id` необязателен — без него ишуй попадает в колонку проекта по
умолчанию. FEA проверяет право `project.issue.add` для организации, проекта и
репозитория, получает внутренний `id` ишуя через официальный API, выполняет
операцию через web-адаптер (пока нет API) и возвращает нормализованный
`ProjectIssue` DTO:

```json
{
  "project_id": 1,
  "column_id": 1,
  "column_title": "Backlog",
  "repo": "HistoryGraphOrganization/history-graph-frontend",
  "issue_index": 4,
  "title": "Заголовок",
  "url": "/HistoryGraphOrganization/history-graph-frontend/issues/4"
}
```

Удаление: `DELETE /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}?repo=...`
(`project.issue.remove: w`), идемпотентно — ответ содержит `"removed": true|false`.
Перемещение между колонками (`project.issue.move: w`):

```json
POST /api/v1/orgs/HistoryGraphOrganization/projects/1/issues/4/move
{"repo": "history-graph-frontend", "column_id": 2, "sorting": 0}
```

Если ишуй уже в проекте, повторное добавление — no-op без лишнего web-запроса.
Если указан `column_id`, после привязки выполняется перемещение карточки в
указанную колонку.

FEA проверяет право `project.issue.add` для организации, проекта, колонки и
репозитория, выполняет операцию через web-адаптер (пока нет API) и возвращает
нормализованный `ProjectIssue` DTO.

Перед вызовом web-маршрута FEA обязан сам проверить входные данные:

- существование репозитория и ишуя с указанным `issue_index`;
- что проект принадлежит тому же владельцу/организации (или репозиторию) и
  доступен боту;
- что `repo` и `issue_index` преобразованы во внутренний `id` ишуя (например,
  через официальный `GET /api/v1/repos/{owner}/{repo}/issues/{index}` или
  браузерный `GET /{owner}/{repo}/{issues|pulls}/{index}/info`), а не
  передаются в `issue_ids` как `number`/`index`;
- что тело запроса собирается адаптером из строго проверенных целых чисел
  (`id=<project_id>&issue_ids=<internal_id>`), без `undefined`/пустых значений;
  для удаления явно передаётся `id=0`.

Ответ Forgejo `200 {"ok":true}` не считается доказательством выполнения:
браузерный handler возвращает его и при пустом `issue_ids`, и при
несуществующих ID, и при проглоченной ошибке прав. При необходимости FEA
проверяет результат отдельным чтением (см.
[forgejo-browser-api.md](forgejo-browser-api.md), §4.3 и §4.6).

Соответствие операций FEA и браузерных маршрутов Forgejo 17.0.4:

| Операция FEA | Upstream web-маршрут | Примечание |
|---|---|---|
| список проектов организации | `GET /{org}/-/projects`, `GET /{org}/-/projects/{id}` | только HTML, JSON-списка нет |
| ишуи проекта | `GET /{org}/-/projects/{project_id}` | HTML-доска проекта |
| добавить ишуй в проект | `POST /{owner}/{repo}/{issues\|pulls}/projects` | form-urlencoded: `id=<project_id>&issue_ids=<internal_id>` |
| удалить ишуй из проекта | тот же маршрут | явно `id=0`; UI шлёт `id=undefined`, что сервер трактует как `0` |
| колонки и перемещения | маршруты из §4.1/4.2 [forgejo-browser-api.md](forgejo-browser-api.md) | JSON-тела `columns[]`/`issues[]` |

## Фильтрация ответов

- FEA не проксирует сырой JSON Forgejo.
- Каждый эндпоинт имеет собственный DTO с явным allowlist полей.
- Поля, на которые у токена нет права, не сериализуются.
- Фильтрация выполняется после проверки права на действие и до отдачи клиенту.
- Ошибки не должны раскрывать существование недоступных ресурсов: при отсутствии
  права на чтение используется `404`, если иное не определено политикой.

## Валидация запросов

- Проверка метода и action-маршрута, без произвольного проксирования.
- Нормализация пути: запрет `..`, `%2e%2e`, двойных слешей, `;`, лишних слэшей.
- Запрет `CONNECT`, WebSocket/Upgrade, `X-HTTP-Method-Override`.
- Лимит размера тела (например, 1 MiB).
- Таймауты и ограничение параллелизма.
- Rate limit по токену и IP.
- Идемпотентность: для POST — либо явный idempotency key, либо запрет
  автоматических повторов.

## Пример ответа с ошибкой прав

```http
HTTP/1.1 403 Forbidden
Content-Type: application/json
```

```json
{
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "Token has no project.issue.add permission for project 1"
  }
}
```

Сообщение не должно содержать cookie, заголовки web-сессии, токены и внутренние пути Forgejo.
