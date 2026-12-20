# FEA API

## Общие правила

- База: `/api/v1`
- Аутентификация: `Authorization: Bearer <FEA-токен>`
- Формат: JSON, UTF-8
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
| 403 | `PERMISSION_DENIED` | Права недостаточно |
| 404 | `NOT_FOUND` | Объект не найден или скрыт политикой |
| 409 | `CONFLICT` | Конфликт состояния |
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
POST /api/v1/auth/login      # логин/пароль -> JWT
POST /api/v1/auth/refresh
POST /api/v1/auth/logout
```

JWT — для web-UI и FEA-пользователей; action/control token — для
автоматизации. Плоскости не взаимозаменяемы.

### Управление (control plane)

Требует JWT FEA-пользователя или `control token`; `action token` получает
`403`.

```text
GET    /api/v1/fea-users
POST   /api/v1/fea-users                  # admin: регистрация пользователя
PATCH  /api/v1/fea-users/{id}
GET    /api/v1/forgejo-users
POST   /api/v1/forgejo-users              # admin: добавить по cookie
GET    /api/v1/tokens
POST   /api/v1/tokens                     # claims: YAML или JSON
PATCH  /api/v1/tokens/{id}
POST   /api/v1/tokens/{id}/reissue
DELETE /api/v1/tokens/{id}                # отзыв
```

Тело создания токена — те же поля, что в YAML (см.
[`vision.md`](vision.md), §4): `expiresAt`, `forgejoAPIVersion`, claims
`r|w|rw|x`. Ответ содержит секрет один раз.

### Ишуи

```text
GET  /api/v1/repos/{owner}/{repo}/issues
GET  /api/v1/repos/{owner}/{repo}/issues/{index}
POST /api/v1/repos/{owner}/{repo}/issues
```

Создание ишуя:

```json
{
  "title": "Заголовок",
  "body": "Описание"
}
```

Дополнительные поля (`labels`, `assignees`, `milestone`) разрешаются отдельными
правами или отдельным токеном.

### Проекты

В Forgejo 17.0.4 REST API проектов отсутствует, поэтому перечисленные проектные
эндпоинты FEA реализуются через фиксированные браузерные маршруты web-адаптера
(см. [forgejo-browser-api.md](forgejo-browser-api.md), раздел 4).

```text
GET  /api/v1/orgs/{org}/projects
GET  /api/v1/orgs/{org}/projects/{project_id}/issues
POST /api/v1/orgs/{org}/projects/{project_id}/issues
```

Добавление ишуя в проект:

```http
POST /api/v1/orgs/HistoryGraphOrganization/projects/1/issues
```

```json
{
  "repo": "history-graph-frontend",
  "issue_index": 4
}
```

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
