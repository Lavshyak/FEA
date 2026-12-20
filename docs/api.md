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
GET /api/v1/me               # информация о токене и правах, без секрета
```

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

Сообщение не должно содержать cookie, CSRF, токены и внутренние пути Forgejo.
