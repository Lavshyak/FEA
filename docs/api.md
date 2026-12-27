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
- Пагинация: `page` (с 1); для ишуев и комментариев также `limit` 1..100
  (по умолчанию 30), у списков проектов — только `page`. Курсорной пагинации
  нет.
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
| 429 | `RATE_LIMITED` | Превышен лимит (заголовок `Retry-After`, секунды) |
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
POST /api/v1/auth/login      # логин/пароль -> JWT, CSRF и HttpOnly cookie fea_session (7 дней)
GET  /api/v1/auth/session    # текущий FEA-пользователь, CSRF, срок действия
POST /api/v1/auth/refresh    # новый JWT и cookie; сессия продлевается
POST /api/v1/auth/logout     # отзыв текущей сессии и очистка cookie fea_session
POST /api/v1/auth/password   # смена пароля; отзывает все сессии пользователя
```

JWT — для web-UI и FEA-пользователей; action/control token — для
автоматизации. Плоскости не взаимозаменяемы: action token не принимается в
control API, control token не принимается в action API. Для cookie-сессии
изменяющие запросы (`POST`/`PATCH`/`PUT`/`DELETE`) обязаны передавать
`X-FEA-CSRF`. Пока `must_change_password=true`, control API отвечает
`403 PASSWORD_CHANGE_REQUIRED`. Первичный администратор создаётся при первом
запуске (`FEA_PRIMARY_ADMIN_USERNAME`, по умолчанию `admin`), его временный
пароль печатается в stdout один раз.

Сессии FEA-пользователей хранятся на сервере (таблица `fea_sessions`, ключ —
`jti` из JWT). Одна HttpOnly cookie `fea_session` содержит JWT со сроком
скользящей сессии (`session_ttl_seconds`, по умолчанию 7 дней). `refresh`
выпускает новый JWT для того же `jti` и продлевает срок сессии и cookie;
CSRF-токен привязан к `jti` и поэтому стабилен для всех вкладок. `logout`
отзывает текущую сессию и очищает cookie; смена/сброс пароля, смена роли и
отключение пользователя отзывают все его сессии. JWT/cookie без активной
записи в `fea_sessions` отклоняются (`401`).

Rate limit: `POST /api/v1/auth/login` — отдельно по IP+username
(`login_rate_limit`, по умолчанию 10/мин) и по IP (`login_ip_rate_limit`, 30/мин);
control API (JWT/cookie) — по IP и FEA-пользователю, control token — по токену и
IP; action API — по токену и IP. При превышении — `429 RATE_LIMITED` с
`Retry-After`. `X-Forwarded-For` не доверяется: используется адрес
соединения. Неуспешные и успешные попытки входа пишутся в аудит с
`actor_id=fea_login:<username>` (или `fea_user:<id>` после успеха), без пароля.

### Управление (control plane)

Требует JWT FEA-пользователя, cookie-сессию или `control token`; `action token`
получает `403`. Роль `admin` управляет FEA-пользователями, пользователями
Forgejo и любыми токенами (включая control-токены); роль `user` управляет
пользователями Forgejo (добавление/обновление cookie, проверка сессии,
задание/очистка PAT), видит их список, создаёт action-токены и
видит/обслуживает только свои токены.

```text
GET    /api/v1/fea-users
POST   /api/v1/fea-users                  # admin: создать пользователя FEA
PATCH  /api/v1/fea-users/{user_id}        # admin: роль/статус
POST   /api/v1/fea-users/{user_id}/reset-password

GET    /api/v1/forgejo-users
POST   /api/v1/forgejo-users              # admin: добавить по cookie (не в forgejo_mode=api)
GET    /api/v1/forgejo-users/{user_id}
POST   /api/v1/forgejo-users/{user_id}/cookie   # не в forgejo_mode=api
POST   /api/v1/forgejo-users/{user_id}/check    # не в forgejo_mode=api
POST   /api/v1/forgejo-users/{user_id}/pat      # проверить и сохранить PAT (все FEA-пользователи)
DELETE /api/v1/forgejo-users/{user_id}/pat      # очистить PAT (идемпотентно)

GET    /api/v1/tokens                     # admin — все, user — только свои
POST   /api/v1/tokens                     # admin: action/control, claims YAML или JSON; для action можно forgejo_pat
POST   /api/v1/tokens/validate            # проверка YAML и канонизация
GET    /api/v1/tokens/{token_id}
PATCH  /api/v1/tokens/{token_id}
POST   /api/v1/tokens/{token_id}/reissue  # без тела — сохранить срок; {"ttl_minutes": X} — now + X минут
DELETE /api/v1/tokens/{token_id}          # отзыв (идемпотентно, обратимый)
POST   /api/v1/tokens/{token_id}/delete   # безвозвратное удаление (алиас: DELETE .../permanent)

GET    /api/v1/audit                      # admin: последние записи аудита
```

Тело создания токена — те же поля, что в YAML (см.
[`vision.md`](vision.md), §4): `expiresAt`, `forgejoAPIVersion`, claims
`r|w|rw|x`. Дополнительно для `action` можно передать `forgejo_pat` — новый
PAT выбранного пользователя Forgejo (проверяется и сохраняется зашифрованным,
в ответ не попадает); в `PATCH /api/v1/tokens/{token_id}` `forgejo_pat` также
разрешён для action-токена (пустое/отсутствующее значение PAT не меняет,
очистка — через `DELETE .../pat`). Ответ содержит секрет FEA-токена один раз.
Для `action` требуется `forgejo_user_id`; action-токен может создать любой
FEA-пользователь, и владельцем становится текущий FEA-пользователь. Для
`control` поле `forgejo_user_id` и `forgejo_pat` запрещены, а создать
control-токен может только роль `admin`.
Отозванный токен остаётся доступным для `PATCH` и перевыпуска: `POST
.../reissue` без тела сохраняет claims и срок и снова делает токен активным.
С `{"ttl_minutes": X}` новый срок равен `now + X` минут (обновляются и
`expires_at`, и `expiresAt` в claims); так можно восстановить и истёкший токен.
Перевыпуск меняет секрет, поэтому старый сразу получает `401`. Безвозвратное
удаление (`POST .../delete`) удаляет запись из БД — токен сразу получает `401`
и исчезает из списка. В web-UI последнее выбранное значение X для перевыпуска
сохраняется в `localStorage`.

Cookie/PAT Forgejo и хэши паролей/секретов в ответы, web-UI, логи и аудит не
попадают. Cookie при добавлении/обновлении/проверке валидируется веб-маршрутом
Forgejo `GET /user/settings` (разбор логина из `input name="name"`); в
`forgejo_mode=api` cookie-операции недоступны.

PAT хранится у **пользователя Forgejo** (`forgejo_users`) в зашифрованном
виде AES-GCM с отдельным AAD (`fea-forgejo-pat-v1`) и используется всеми
action-токенами этого пользователя. `POST /api/v1/forgejo-users/{user_id}/pat`
принимает `{"pat": "<personal access token>"}` (поле `pat` не возвращается):
FEA проверяет PAT запросом `GET /api/v1/user` с
`Authorization: token <PAT>` и сверяет `login` с `forgejo_users.username`;
невалидный, просроченный или чужой PAT отклоняется с `400 INVALID_REQUEST`,
текущий сохранённый PAT при этом не меняется. Успешный ответ и DTO
пользователя Forgejo содержат только `has_pat: bool` и
`pat_checked_at` (ISO 8601). `DELETE .../pat` идемпотентно очищает PAT.
При смене логина пользователя Forgejo через обновление cookie старый PAT
автоматически очищается. Если PAT у пользователя Forgejo не задан, REST API
использует глобальный `forgejo_token`/`FEA_FORGEJO_TOKEN`, если он настроен.

Пример `POST /api/v1/forgejo-users` (или `.../cookie`): в поле `cookie`
передаётся значение cookie `session` аккаунта Forgejo, можно с префиксом
`Cookie:` и дополнительными cookie:

```json
{"cookie": "Cookie: session=3f9a2c7d1e8b4a60"}
```

Для живого стенда значение `session` берётся из cookie-файла
браузера/стенда (cookie-jar в репозиторий не входит), например:
`awk -F'\t' '$6=="session" {print "session="$7}' cookies.txt`.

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

`PATCH .../issues/{index}` (`issue.update: w`, а для поля `labels` —
`issue.label.write`) принимает `title`, `body`,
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
project.read, project.create, project.update, project.delete,
project.column.create, project.column.update, project.column.delete,
project.column.move, project.column.default,
project.issue.list, project.issue.add,
project.issue.remove, project.issue.move
```

Ключи claims YAML — явные allowlist'ы ресурсов: `repos: ["Owner/repo", "Other/*"]`
и `projects: ["Owner/1", "Owner/ProjectName"]`. Если ключ отсутствует или список
пуст, не разрешён ни один репозиторий/проект соответственно (deny-by-default);
для действий над репозиторием/проектом ресурс нужно перечислить явно.
Шаблоны обязаны содержать `/` с непустыми owner и name/id: голые имена и ID
(`app`, `Board`, `1`) отклоняются при создании/изменении/валидации claims с
`400 INVALID_REQUEST`; матчинг идёт только по `owner/name`, `owner/id` или
`owner/title`. Действует и ACL Forgejo-аккаунта.

### Проекты

В Forgejo 17.0.4 REST API проектов отсутствует, поэтому перечисленные проектные
эндпоинты FEA реализуются через фиксированные браузерные маршруты web-адаптера
(см. [forgejo-browser-api.md](forgejo-browser-api.md), раздел 4).

```text
# проекты организации
GET    /api/v1/orgs/{org}/projects
POST   /api/v1/orgs/{org}/projects
GET    /api/v1/orgs/{org}/projects/{project_id}
PATCH  /api/v1/orgs/{org}/projects/{project_id}
DELETE /api/v1/orgs/{org}/projects/{project_id}
GET    /api/v1/orgs/{org}/projects/{project_id}/issues
POST   /api/v1/orgs/{org}/projects/{project_id}/issues
DELETE /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}?repo={repo}
POST   /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}/move
POST   /api/v1/orgs/{org}/projects/{project_id}/columns
POST   /api/v1/orgs/{org}/projects/{project_id}/columns/move
PUT    /api/v1/orgs/{org}/projects/{project_id}/columns/{column_id}
DELETE /api/v1/orgs/{org}/projects/{project_id}/columns/{column_id}
POST   /api/v1/orgs/{org}/projects/{project_id}/columns/{column_id}/default

# проекты уровня пользователя Forgejo (не организации)
GET    /api/v1/users/{username}/projects
POST   /api/v1/users/{username}/projects
GET    /api/v1/users/{username}/projects/{project_id}
PATCH  /api/v1/users/{username}/projects/{project_id}
DELETE /api/v1/users/{username}/projects/{project_id}
GET    /api/v1/users/{username}/projects/{project_id}/issues
POST   /api/v1/users/{username}/projects/{project_id}/issues
DELETE /api/v1/users/{username}/projects/{project_id}/issues/{issue_index}?repo={repo}
POST   /api/v1/users/{username}/projects/{project_id}/issues/{issue_index}/move
POST   /api/v1/users/{username}/projects/{project_id}/columns
POST   /api/v1/users/{username}/projects/{project_id}/columns/move
PUT    /api/v1/users/{username}/projects/{project_id}/columns/{column_id}
DELETE /api/v1/users/{username}/projects/{project_id}/columns/{column_id}
POST   /api/v1/users/{username}/projects/{project_id}/columns/{column_id}/default
```

Оба набора используют общую сервисную логику и браузерные маршруты Forgejo
`/{owner}/-/projects...`; репозиторий в `repo` должен принадлежать тому же
владельцу, что и проект. Карточки на доске (`GET .../projects/{id}`) и в списке
ишуев (`GET .../projects/{id}/issues`) фильтруются по allowlist `repos`:
права `project.read`/`project.issue.list` не раскрывают карточки репозиториев
вне `repos`; явный `?repo=` для неразрешённого репозитория даёт `403`.

Доступность по `forgejo_mode`:

| Режим | REST API ишуев/комментариев/лейблов | Проекты (web) | Cookie-операции | PAT (REST API) |
|---|---|---|---|---|
| `hybrid` | ✅ | ✅ | ✅ | ✅ |
| `api` | ✅ | ❌ (маршруты удалены) | ❌ (маршруты удалены/`400`) | ✅ |
| `web` | ❌ (маршруты удалены) | ✅ (внутренний ID ишуя — web `/{owner}/{repo}/issues/{index}/info`) | ✅ | не используется (REST отключён) |

`GET /api/v1/forgejo-users` (список/чтение метаданных) остаётся доступен во
всех режимах; добавление/обновление/проверка cookie в `api` недоступны.
В `web`-режиме action-токены по-прежнему работают для `/api/v1/me` и проектных
эндпоинтов. PAT-эндпоинты проверяют токен напрямую через Forgejo
`GET /api/v1/user` и доступны в `hybrid`/`api` (и технически в `web`, но там
REST-адаптер отключён и PAT не применяется).

Управление проектами и колонками (все операции — через web-адаптер; результат
проверяется повторным чтением доски/списка/формы, при неподтверждённой
операции возвращается `502 UPSTREAM_ERROR`):

- `POST .../projects` (`project.create: w`): тело
  `{"title", "description", "template_type": "none|basic_kanban|bug_triage",
  "card_type": "text_only|images_and_text"}`. Forgejo создаёт проект и
  отвечает редиректом без id, поэтому FEA находит созданный id сравнением
  списка проектов до/после. Allowlist `projects` проверяется по заголовку
  нового проекта (`Owner/Title` или `Owner/*`).
- `PATCH .../projects/{project_id}` (`project.update: w`): `title`,
  `description`, `card_type` (web-форма редактирования) и/или `state`
  (`open`/`closed`, маршруты Forgejo `/open` и `/close`). Ответ — `BoardOut`.
- `DELETE .../projects/{project_id}` (`project.delete: w`): удаляет проект и
  проверяет, что он исчез из списков open/closed. Ответ —
  `{"project_id": ..., "deleted": true}`.
- `POST .../projects/{project_id}/columns` (`project.column.create: w`):
  `{"title", "color"}`; цвет — только `#rrggbb` (нормализуется в нижний
  регистр), пустой/`null` очищает. Ответ — `ProjectColumnOut` (с `sorting`,
  `color`, `default`, `issues`).
- `PUT .../projects/{project_id}/columns/{column_id}`
  (`project.column.update: w`): `title` и/или `color`.
- `DELETE .../projects/{project_id}/columns/{column_id}`
  (`project.column.delete: w`): ответ
  `{"project_id": ..., "column_id": ..., "deleted": true}`. Колонку по
  умолчанию удалить нельзя (Forgejo 17.0.4 отвечает HTTP 500), поэтому FEA
  возвращает `409 CONFLICT`; сначала назначьте колонкой по умолчанию другую.
- `POST .../projects/{project_id}/columns/{column_id}/default`
  (`project.column.default: w`): делает колонку колонкой по умолчанию
  (идемпотентно).
- `POST .../projects/{project_id}/columns/move` (`project.column.move: w`):
  тело `{"column_ids": [int, ...]}` — полный порядок всех колонок проекта
  ровно по одному разу; иначе `400`. Ответ — `BoardOut`.

Добавление ишуя в проект:

```http
POST /api/v1/orgs/Acme/projects/1/issues
```

```json
{
  "repo": "app",
  "issue_index": 4,
  "column_id": 2
}
```

`repo` — имя репозитория в той же организации (или `Owner/repo`);
`column_id` необязателен — без него ишуй попадает в колонку проекта по
умолчанию. FEA проверяет право `project.issue.add` для организации, проекта и
репозитория, получает внутренний `id` ишуя через официальный REST API (в
`forgejo_mode=web` — через web `GET /{owner}/{repo}/issues/{index}/info`),
выполняет операцию через web-адаптер (пока нет API) и возвращает
нормализованный `ProjectIssue` DTO:

```json
{
  "project_id": 1,
  "column_id": 1,
  "column_title": "Backlog",
  "repo": "Acme/app",
  "issue_index": 4,
  "title": "Заголовок",
  "url": "/Acme/app/issues/4"
}
```

Удаление: `DELETE /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}?repo=...`
(`project.issue.remove: w`), идемпотентно — ответ содержит `"removed": true|false`.
Перемещение между колонками (`project.issue.move: w`):

```json
POST /api/v1/orgs/Acme/projects/1/issues/4/move
{"repo": "app", "column_id": 2, "sorting": 0}
```

Если ишуй уже в проекте, повторное добавление — no-op без лишнего web-запроса.
Если указан `column_id`, после привязки выполняется перемещение карточки в
указанную колонку. Внутренний ID ишуя FEA получает через REST API
(`hybrid`/`api`) или web `GET .../issues/{index}/info` (`web`).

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
| создать проект | `POST /{owner}/-/projects/new` | form-urlencoded: `title`, `content`, `template_type`, `card_type`; ответ — редирект без id |
| изменить проект | `POST /{owner}/-/projects/{id}/edit` | форма `title`, `content`, `card_type`; открыть/закрыть — `POST .../{id}/open` и `/close` |
| удалить проект | `POST /{owner}/-/projects/{id}/delete` | проверка исчезновения из списков open/closed |
| колонки проекта | `POST /{owner}/-/projects/{id}` (создать), `PUT/DELETE .../{id}/{columnID}`, `POST .../{id}/{columnID}/default`, `POST .../{id}/move` | `PUT` колонки — только form-urlencoded (`sorting` в форме даёт HTTP 500); порядок — JSON `{"columns":[{"columnID":...,"sorting":...}]}` |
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
- Лимит размера тела (например, 1 MiB) считается по фактически прочитанным
  байтам, включая `Transfer-Encoding: chunked` без `Content-Length`; при
  превышении — ранний `413` без чтения тела целиком. Некорректный
  `Content-Length` — `400`.
- Таймауты и ограничение параллелизма.
- Rate limit: login по IP+username и IP, action API по токену и IP, control API
  по IP и пользователю/токену; `X-Forwarded-For` не доверяется.
- Автоматические повторы POST запрещены (отдельного idempotency-key пока нет;
  идемпотентны проектные добавление/удаление, отзыв токена и logout).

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
