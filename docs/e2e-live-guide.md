# E2E-тесты на живом стенде Forgejo + FEA: шпаргалка

Практический справочник для написания e2e-тестов против уже поднятых
Forgejo 17.0.4 и FEA. Состояние фикстур зафиксировано на 2026-12-21;
стенд локальный, одноразовый, без HTTPS/Docker.

- Автотесты и план покрытия — [`tests/test_e2e_live.py`](../tests/test_e2e_live.py), [`tasks/e2e-live-tests.md`](tasks/e2e-live-tests.md)
- Что и как проверялось вручную — [`verification-live-2026-12-21.md`](verification-live-2026-12-21.md)
- Найденные баги и их влияние — [`findings.md`](findings.md) (№1–9)
- Требования и контракты — [`api.md`](api.md), [`permissions.md`](permissions.md), [`security.md`](security.md)

Секреты в этот файл намеренно не входят. Для локального стенда они лежат
во временном `env`-файле вне репозитория:
`/tmp/opencode/fea-live/e2e.env` (права `600`).

---

## 1. Топология и запуск

| Компонент | Адрес | Где конфиг/логи/pid |
|---|---|---|
| Forgejo `17.0.4+gitea-1.22.0` | `http://127.0.0.1:3002` | `/tmp/opencode/fj-live/conf/app.ini`, `server.log`, `server.pid` |
| FEA `0.2.0` | `http://127.0.0.1:18088` | `/tmp/opencode/fea-live/config.yml`, `server.log`, `server.pid` |
| SQLite FEA | — | `/tmp/opencode/fea-live/fea.db` |
| Ключ шифрования FEA | — | `/tmp/opencode/fea-live/cookie.key` |
| Бинарь Forgejo | — | `/tmp/opencode/forgejo-live/forgejo` |

Проверка живости:

```bash
curl -sS http://127.0.0.1:3002/api/v1/version
# {"version":"17.0.4+gitea-1.22.0"}

curl -sS http://127.0.0.1:18088/api/v1/healthz
# {"status":"ok","version":"0.2.0"}
```

Перезапуск (Docker в окружении недоступен, оба процесса запущены бинарниками):

```bash
# Forgejo
cd /tmp/opencode/fj-live
nohup /tmp/opencode/forgejo-live/forgejo \
  --config /tmp/opencode/fj-live/conf/app.ini web \
  >> /tmp/opencode/fj-live/server.log 2>&1 &
echo $! > /tmp/opencode/fj-live/server.pid

# FEA
cd /mnt/FEA
nohup python3 -m fea --config /tmp/opencode/fea-live/config.yml serve \
  >> /tmp/opencode/fea-live/server.log 2>&1 &
echo $! > /tmp/opencode/fea-live/server.pid
```

### Конфиг FEA на стенде

```yaml
listen_addr: 127.0.0.1:18088
root_path: ""
db_path: /tmp/opencode/fea-live/fea.db
forgejo_base_url: http://127.0.0.1:3002
forgejo_token: "<PAT feabot>"
forgejo_version: "17.0.4"
forgejo_mode: hybrid          # api | web | hybrid; см. docs/api.md
encryption_key_file: /tmp/opencode/fea-live/cookie.key
max_body_bytes: 1048576
max_response_bytes: 2097152
default_rate_limit: 1000      # высокий, чтобы не мешать функциональным тестам
request_timeout: 10
audit_enabled: true
cookie_secure: false          # стенд по HTTP
primary_admin_username: admin
```

Полезные особенности:

- Rate limit хранится в памяти процесса (сбрасывается рестартом FEA):
  `default_rate_limit` действует на action/control-токены, control API по
  JWT/cookie (по IP и FEA-пользователю), а также как общий лимит; отдельно
  работают `login_rate_limit` (по умолчанию 10/мин на IP+username) и
  `login_ip_rate_limit` (30/мин на IP). В стенде они не переопределены —
  при массовых e2e-логинах учитывайте `429`/`Retry-After` или поднимайте
  отдельный экземпляр с большими значениями. `X-Forwarded-For` не
  учитывается.
- `jwt_ttl_seconds` по умолчанию `900` с; старый `admin.jwt` быстро истекает,
  логиньтесь заново в каждом прогоне.
- `cookie_secure: false`, поэтому cookie-сессия работает по HTTP; в
  браузерном тесте не требуется HTTPS.
- `root_path: ""`. Если захотите проверить префикс `/fea`, нужен отдельный
  экземпляр/конфиг (и помните про base path в UI/API).

---

## 2. Фикстуры

### 2.1. Forgejo

Пользователи:

| ID | Логин | Роль |
|---|---|---|
| 1 | `fjadmin` | администратор Forgejo (basic-auth) |
| 2 | `feabot` | бот FEA (PAT + web-cookie) |
| 3 | `Acme` | теневой пользователь организации `Acme` |

Организация: `Acme` (id 3 в таблице пользователей Forgejo).

Команды организации:

| ID | Название | Права | Состав |
|---|---|---|---|
| 1 | `Owners` | owner | `fjadmin` |
| 3 | `writers2` | write (`repo.code`, `repo.issues`, `repo.pulls`, `repo.projects`) | `feabot` |
| 4 | `readers` | read | пусто |

Репозитории (все private):

| ID | Полное имя |
|---|---|
| 1 | `Acme/app` |
| 2 | `Acme/secret` |
| 3 | `feabot/botrepo` |
| 4 | `feabot/app` |

Проекты/доски:

| ID | Владелец | Название | Примечание |
|---|---|---|---|
| 1 | org `Acme` | `Board` | основная доска для тестов |
| 2 | org `Acme` | `SecretBoard` | «чужой» проект |
| 3 | user `feabot` | `Board` | пользовательский проект |

Колонки доски `Acme/1` (Board):

| ID | Название | sorting |
|---|---|---|
| 1 | `Backlog` | 0 (колонка по умолчанию) |
| 2 | `To do` | 1 |
| 3 | `In progress` | 2 |
| 4 | `Done` | 3 |

Ишуи/лейблы:

- `Acme/app#1` — `Seed issue 1`, open, не в проекте.
- `Acme/app#2` — `FEA live issue v2`, open, **в проекте 1 (Backlog)**;
  используется для чтения доски и карточек.
- `Acme/app#4` — `writeonly issue`, open.
- `Acme/app#5` — `rw token issue`, open.
- `Acme/app#3` удалён.
- Лейбл `Acme/app`: id 1, имя `bug`, цвет `#d73a4a`.
- Остальные репозитории пустые.

> Индексы и количество ишуев меняются после ручных/автотестов. В тестах не
> завязывайтесь на конкретные новые индексы: берите `index` из ответа
> `POST /issues` или создавайте свои ишуи с уникальным префиксом.

### 2.2. FEA

FEA-пользователи:

| ID | Логин | Роль | Статус |
|---|---|---|---|
| 1 | `admin` | `admin` | `active`, пароль уже сменён |
| 2 | `bob` | `user` | `active` |

Подключённый пользователь Forgejo:

| ID | username | base_url | статус |
|---|---|---|---|
| 1 | `feabot` | `http://127.0.0.1:3002` | `active` |

Запись `forgejo_users` была создана до исправления findings №1; теперь
`fj-user add`/`POST /api/v1/forgejo-users` штатно проверяют cookie через
веб-маршрут Forgejo `GET /user/settings` (разбор `input name="name"`), а не
через `/api/v1/user`. Cookie валидна для браузерных/HTML-маршрутов Forgejo,
которые и использует web-адаптер FEA.

Стандартные action/control-токены стенда лежат в
`/tmp/opencode/fea-live/tokens.json` (там же полные секреты; **не печатать**):

| Ключ | ID | Что разрешено |
|---|---|---|
| `full` | 1 | `Acme/app`, `Acme/1` + все действия |
| `readonly` | 2 | `Acme/app`, `Acme/1` + только чтение |
| `writeonly` | 3 | `Acme/app`, `Acme/1` + `issue.create`, `issue.delete` |
| `emptyres` | 4 | все claims, но без `repos`/`projects` (всё запрещено) |
| `otherrepo` | 5 | `Acme/secret`, `Acme/1` + действия |
| `otherproj` | 6 | `Acme/app`, `Acme/2` + действия |
| `r_issueupdate` | 7 | `Acme/app`, `issue.read: r`, `issue.update: r` (нормализуется в отсутствие права) |
| `w_issueupdate` | 8 | `Acme/app`, `issue.create: w`, `issue.update: w` |
| `read_claim_w` | 9 | `Acme/app` без действий (проверка нормализации/отказа) |
| `rw_readonly` | 10 | `Acme/app`, `issue.read: r`, `issue.create: w`, `issue.update: w` |
| `control` | 11 | control-токен администратора (`fea_ctl_11_...`) |

В БД могут быть и другие токены (созданные при ручных проверках, id ≥ 12);
не рассчитывайте на неизменность списка `/api/v1/tokens`.

### 2.3. Файлы артефактов

| Файл | Содержимое |
|---|---|
| `/tmp/opencode/fj-live/bot.pat` | PAT бота (`feabot`), scopes примерно `write:issue`,`read:user` |
| `/tmp/opencode/fj-live/feabot.cookies` | Netscape cookie-jar с `session=...` бота |
| `/tmp/opencode/fj-live/fjadmin.cookies` | cookie-jar админа Forgejo |
| `/tmp/opencode/fea-live/tokens.json` | action/control-токены стенда |
| `/tmp/opencode/fea-live/admin.jwt` | JWT админа (короткоживущий) |
| `/tmp/opencode/fea-live/admin.csrf` | CSRF для cookie/JWT админа |
| `/tmp/opencode/fea-live/e2e.env` | локальные логины/пароли для стенда (600) |

---

## 3. Аутентификация в тестах

### 3.1. FEA: JWT, cookie, CSRF

`POST /api/v1/auth/login` с `{"username": "...", "password": "..."}`:

- `200`: `access_token` (JWT), `expires_at`, `csrf_token`, `fea_user`,
  а также `Set-Cookie: fea_session=<JWT>; HttpOnly; ...; SameSite=lax`.
- `401`: неверный логин/пароль или пользователь disabled.
- Ошибка всегда в конверте `{"error": {"code": "...", "message": "..."}}`.
- Если `fea_user.must_change_password == true`, control API (кроме
  `/auth/password` и `/auth/session`?) отвечает
  `403 PASSWORD_CHANGE_REQUIRED` до смены пароля.

Заголовок `Authorization` имеет приоритет над cookie: если он передан и
невалиден, cookie не подхватится. Для cookie-аутентификации **все**
небезопасные методы (`POST`/`PUT`/`PATCH`/`DELETE`) требуют
`X-FEA-CSRF: <csrf_token>`; без него или с неверным — `403 PERMISSION_DENIED`.
Для `GET/HEAD/OPTIONS` CSRF не нужен.

JWT проверяется не только по подписи/сроку, но и по записи в серверном
реестре сессий `fea_sessions`, а также по текущим `role`/`username`
пользователя. `refresh` ротирует сессию (старый JWT/cookie сразу `401`),
`logout` отзывает текущую, смена/сброс пароля, смена роли и `disabled`
отзывают все сессии пользователя. JWT/cookie, выданные до обновления FEA
(без записи в `fea_sessions`), отклоняются — нужен повторный вход.

### 3.2. Разделение плоскостей

- Action-токен `fea_act_<id>_<64hex>` — только action API
  (`/api/v1/me`, `/api/v1/repos/...`, `/api/v1/orgs/.../projects...`,
  `/api/v1/users/.../projects...`).
- Control-токен `fea_ctl_<id>_<64hex>` — только control API
  (`/api/v1/fea-users`, `/forgejo-users`, `/tokens`, `/audit`, `/auth/*`).
- Control-токен нельзя обменять на сессию через `/auth/refresh`
  (`403`); JWT/cookie нельзя использовать в action API
  (`401 Missing/invalid FEA token`).
- Control-токен не привязан к Forgejo-пользователю; action-токен обязан
  иметь `forgejo_user_id`.

### 3.3. Forgejo

- Админ: HTTP Basic `fjadmin:<пароль>` на `/api/v1/...` (создание/удаление
  сущностей, просмотр команд, чистка ишуев).
- Бот через API: `Authorization: token <bot.pat>`; может читать `/user`,
  создавать/комментировать ишуи, но удаление ишуя возвращает `403`
  (Forgejo требует admin-права).
- Бот через web-сессию: `Cookie: session=<...>` (из `feabot.cookies`) плюс
  для `POST`/`PUT`/`DELETE`/`PATCH` браузерных маршрутов FEA/web-адаптер
  шлёт `Sec-Fetch-Site: same-origin`. В Forgejo 17.0.4 `_csrf`-токена нет,
  проверка — `http.NewCrossOriginProtection`.

---

## 4. Быстрый старт: Python-хелперы

```python
import json
import os
from pathlib import Path

import httpx

FEA = os.environ.get("FEA_BASE_URL", "http://127.0.0.1:18088")
FJ = os.environ.get("FORGEJO_BASE_URL", "http://127.0.0.1:3002")

FEA_ADMIN_USER = os.environ.get("FEA_ADMIN_USERNAME", "admin")
FEA_ADMIN_PASSWORD = os.environ["FEA_ADMIN_PASSWORD"]
FJ_ADMIN_USER = os.environ.get("FORGEJO_ADMIN_USERNAME", "fjadmin")
FJ_ADMIN_PASSWORD = os.environ["FORGEJO_ADMIN_PASSWORD"]

TOKENS_FILE = Path("/tmp/opencode/fea-live/tokens.json")
BOT_PAT = Path("/tmp/opencode/fj-live/bot.pat").read_text().strip()


def fea_login(username: str, password: str) -> tuple[httpx.Client, str, str]:
    """Возвращает клиент с cookie-сессией, JWT и CSRF."""
    client = httpx.Client(base_url=FEA, timeout=20)
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    r.raise_for_status()
    data = r.json()
    return client, data["access_token"], data["csrf_token"]


def admin_headers() -> dict[str, str]:
    _, jwt, _ = fea_login(FEA_ADMIN_USER, FEA_ADMIN_PASSWORD)
    return {"Authorization": f"Bearer {jwt}"}


def create_token(
    headers: dict[str, str],
    *,
    name: str,
    claims_yaml: str,
    kind: str = "action",
    forgejo_user_id: int | None = 1,
) -> dict:
    payload: dict = {"kind": kind, "name": name, "claims_yaml": claims_yaml}
    if kind == "action":
        payload["forgejo_user_id"] = forgejo_user_id
    r = httpx.post(f"{FEA}/api/v1/tokens", headers=headers, json=payload, timeout=20)
    assert r.status_code == 201, r.text
    return r.json()  # token — полный секрет, остальное — DTO


def action_client(token: str) -> httpx.Client:
    return httpx.Client(
        base_url=FEA,
        timeout=20,
        headers={"Authorization": f"Bearer {token}"},
    )


def forgejo_admin() -> httpx.Client:
    return httpx.Client(
        base_url=FJ,
        auth=(FJ_ADMIN_USER, FJ_ADMIN_PASSWORD),
        timeout=20,
    )


def forgejo_bot_api() -> httpx.Client:
    return httpx.Client(
        base_url=FJ,
        timeout=20,
        headers={"Authorization": f"token {BOT_PAT}"},
    )


def load_token(name: str) -> str:
    return json.loads(TOKENS_FILE.read_text())[name]["token"]
```

### Минимальный claims YAML

`expiresAt` обязателен и должен быть в будущем; версия — строка:

```yaml
expiresAt: 2027-03-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
repos:
  - Acme/app
projects:
  - Acme/1
issue.read: r
issue.create: w
issue.update: w
issue.comment.read: r
issue.comment.create: w
issue.label.read: r
issue.label.write: w
project.read: r
project.issue.list: r
project.issue.add: w
project.issue.remove: w
project.issue.move: w
```

Проверить/нормализовать YAML без выпуска токена:

```python
httpx.post(
    f"{FEA}/api/v1/tokens/validate",
    headers=headers,
    json={"claims_yaml": yaml_text},
)
# 200 -> {"claims": {...}, "claims_yaml": "..."}
```

Правила, на которые можно опираться в e2e:

- Нет `expiresAt`, дата в прошлом, дата без timezone, неизвестный claim,
  дубль ключа, YAML anchor/alias, нестроковый ключ, неверный тип
  `repos`/`projects`/режима → `400 INVALID_REQUEST`.
- Режимы: `r` — чтение, `w` — запись, `rw` — оба, `x` — отсутствие права.
  У read-only действий (`issue.read`, `issue.comment.read`,
  `issue.label.read`, `project.read`, `project.issue.list`) `rw` → `r`,
  `w` отбрасывается. У write-only (`issue.create`, `issue.delete`,
  `issue.comment.create/update/delete`, `issue.label.write`,
  `project.issue.add/remove/move`) `rw` → `w`, `r` отбрасывается.
- Пустой или отсутствующий `repos` запрещает все репозитории; так же
  `projects` — все проекты.
- `repos: [Acme/app]` и `projects: [Acme/1]` — обязательная форма. Шаблоны
  без `/` (голые имена/ID `app`, `Board`, `1`) отклоняются с
  `400 INVALID_REQUEST` при создании/изменении/валидации claims; матчинг
  только по `owner/name` / `owner/id` / `owner/title`.

### Как выпустить токены, если стандартных не хватает

```python
headers = admin_headers()
tok = create_token(headers, name="e2e-my-token", claims_yaml=yaml_text)
token = tok["token"]           # fea_act_<id>_<secret>
token_id = tok["id"]
```

Control-токен: `create_token(headers, name="e2e-ctl", claims_yaml=..., kind="control", forgejo_user_id=None)`.

### Управление FEA-пользователями (для тестов ролей/логина)

```python
# создать (201, temporary_password показывается один раз)
r = httpx.post(f"{FEA}/api/v1/fea-users", headers=headers,
               json={"username": "alice", "role": "user"})
temp = r.json()["temporary_password"]

# первый вход -> must_change_password=true; сменить пароль:
c, jwt, csrf = fea_login("alice", temp)
r = c.post("/api/v1/auth/password",
           headers={"X-FEA-CSRF": csrf},
           json={"current_password": temp,
                 "new_password": "Alice-NewPass-2026!"})
# 200; дальше control API доступен

# сброс пароля (admin): вернёт новый temporary_password
r = httpx.post(f"{FEA}/api/v1/fea-users/{uid}/reset-password", headers=headers)

# роль/статус
httpx.patch(f"{FEA}/api/v1/fea-users/{uid}", headers=headers,
            json={"role": "admin"})         # или {"status": "disabled"}
```

---

## 5. Шпаргалка по API

Базовый префикс — `/api/v1`. Ошибки:

```json
{"error": {"code": "PERMISSION_DENIED", "message": "..."}}
```

Частые коды: `INVALID_REQUEST` (400/422), `UNAUTHENTICATED` (401),
`PERMISSION_DENIED` (403), `PASSWORD_CHANGE_REQUIRED` (403), `NOT_FOUND` (404),
`CONFLICT` (409), `RATE_LIMITED` (429), `UPSTREAM_ERROR` (502),
`UPSTREAM_UNAVAILABLE` (503), `UPSTREAM_SESSION_EXPIRED` (503).

### Action API (action-токен)

| Метод и путь | Что делает / нужный claim |
|---|---|
| `GET /api/v1/me` | метаданные токена и claims |
| `GET /api/v1/repos/{owner}/{repo}/issues` | список (`issue.read`); query: `state=open|closed|all`, `page`, `limit` (1..100), `q`, `labels`, `type=issues|pulls` и др. |
| `POST /api/v1/repos/{owner}/{repo}/issues` | создать (`issue.create`); body `{"title": "...", "body": "...", "labels": [1], "assignees": ["feabot"]}` → `201` с `index` |
| `GET /api/v1/repos/{owner}/{repo}/issues/{index}` | получить (`issue.read`) |
| `PATCH /api/v1/repos/{owner}/{repo}/issues/{index}` | изменить (`issue.update`); поля `title`, `body`, `state`, `labels`, `assignees`, ... ; для `labels` дополнительно нужен `issue.label.write` |
| `DELETE /api/v1/repos/{owner}/{repo}/issues/{index}` | удалить (`issue.delete`) → `204`; через бота Forgejo вернёт `403` (нужен `fjadmin`) |
| `GET .../issues/{index}/comments` | список комментариев (`issue.comment.read` или `issue.read`) |
| `POST .../issues/{index}/comments` | создать (`issue.comment.create`), body `{"body": "..."}` → `201` |
| `PATCH .../issues/{index}/comments/{comment_id}` | изменить (`issue.comment.update`) |
| `DELETE .../issues/{index}/comments/{comment_id}` | удалить (`issue.comment.delete`) → `204` |
| `GET /api/v1/repos/{owner}/{repo}/labels` | лейблы репо (`issue.label.read` или `issue.read`) |
| `PUT .../issues/{index}/labels` | заменить набор (`issue.label.write` или `issue.update`), body `{"labels": [1, "bug"]}` |
| `POST .../issues/{index}/labels` | добавить лейблы (тот же claim), body `{"labels": [...]}` |
| `DELETE .../issues/{index}/labels/{label_id}` | снять лейбл |
| `GET /api/v1/orgs/{org}/projects` | список проектов org (`project.read`, фильтр по `projects`) |
| `GET /api/v1/orgs/{org}/projects/{id}` | доска с колонками и карточками (`project.read`) |
| `GET /api/v1/orgs/{org}/projects/{id}/issues` | карточки (`project.issue.list`), `?repo=` опционально |
| `POST /api/v1/orgs/{org}/projects/{id}/issues` | добавить ишуй (`project.issue.add` + доступ к репо), body `{"repo": "app", "issue_index": 2, "column_id": 2}` |
| `DELETE /api/v1/orgs/{org}/projects/{id}/issues/{index}?repo=app` | убрать (`project.issue.remove`), ответ `removed: true|false` |
| `POST /api/v1/orgs/{org}/projects/{id}/issues/{index}/move` | переместить (`project.issue.move`), body `{"repo":"app","column_id":2,"sorting":0}` |
| `/api/v1/users/{username}/projects...` | то же для пользовательских проектов (`feabot/Board`, id 3) |

Нюансы проектных операций:

- `repo` в org-проекте должен принадлежать этой организации, в user-проекте —
  пользователю. `app` и `Acme/app` допустимы; `feabot/botrepo` в org-проекте
  `Acme` → `400 Repository must belong to the project owner`.
- `DELETE .../issues/{index}` требует query `repo` (иначе `422`).
- Повторное удаление идемпотентно (`removed: false`), повторное добавление —
  no-op/подтверждённая карточка.
- Web-адаптер после мутации перечитывает доску и при несоответствии отдаёт
  `502 UPSTREAM_ERROR`.
- Карточки доски `GET .../projects/{id}` и списка `GET .../projects/{id}/issues`
  фильтруются по allowlist `repos` (включая `?repo=`); карточки чужих
  репозиториев не отдаются, явный `?repo=` для неразрешённого репозитория
  даёт `403`.
- Список проектов `GET /orgs/{org}/projects` отдаёт корректный `title`
  (`Board`, `SecretBoard`), ссылка `Edit` в HTML игнорируется; allowlist
  `projects` работает и по `id`, и по названию.

### Control API (JWT, cookie+CSRF или control-токен)

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `POST /api/v1/auth/login` | без auth | JWT + CSRF + cookie |
| `GET /api/v1/auth/session` | любой control | кто я, CSRF, `via` (`jwt`/`cookie`) |
| `POST /api/v1/auth/refresh` | JWT/cookie | новый JWT/CSRF/cookie; старая сессия отзывается |
| `POST /api/v1/auth/logout` | JWT/cookie | `200 {"ok":true}`, отзывает сессию и удаляет cookie |
| `POST /api/v1/auth/password` | JWT/cookie | смена пароля, body `{"current_password","new_password"}`; отзывает все сессии |
| `GET/POST /api/v1/fea-users` | admin | список/создание (POST → `201` + `temporary_password`) |
| `PATCH /api/v1/fea-users/{id}` | admin | `role`/`status`; попытка оставить 0 админов → `409` (проверка и обновление атомарны, конкурентно тоже) |
| `POST /api/v1/fea-users/{id}/reset-password` | admin | новый temp-пароль, `must_change_password=true` |
| `GET /api/v1/forgejo-users` | admin | список без cookie/шифртекста |
| `POST /api/v1/forgejo-users` | admin | добавить по cookie (проверка через web `GET /user/settings`; недоступно в `forgejo_mode=api`) |
| `POST /api/v1/forgejo-users/{id}/cookie` | admin | обновить cookie (то же) |
| `POST /api/v1/forgejo-users/{id}/check` | admin | проверить cookie (то же) |
| `GET /api/v1/tokens` | admin — все, `user` — свои | фильтры `kind`, `forgejo_user_id` |
| `POST /api/v1/tokens` | admin | выпуск action/control токена; секрет один раз в ответе |
| `GET/PATCH /api/v1/tokens/{id}` | admin — любой, `user` — свой | у `user` чужой токен → `404`; менять claims/привязку может только admin |
| `POST /api/v1/tokens/{id}/reissue` | admin — любой, `user` — свой | новый секрет, старый сразу невалиден; без тела сохраняет срок, `{"ttl_minutes": X}` ставит `now + X` минут; отозванный токен снова активен |
| `DELETE /api/v1/tokens/{id}` | admin — любой, `user` — свой | отзыв, идемпотентно (`{"revoked": false}` повторно); токен можно редактировать и перевыпустить |
| `POST /api/v1/tokens/{id}/delete` | admin — любой, `user` — свой | безвозвратное удаление, секрет сразу `401` (алиас `DELETE .../permanent`) |
| `POST /api/v1/tokens/validate` | любой control | проверка/нормализация claims |
| `GET /api/v1/audit?limit=N` | admin | записи аудита, `limit` 1..500 |

---

## 6. Что полезно покрыть в e2e

1. **Auth и плоскости**: login/logout/refresh/password; `must_change_password`;
   action ↔ control; JWT/cookie/CSRF; disabled-пользователь; скрытие чужих
   токенов от роли `user`.
2. **Жизненный цикл токена**: выпуск, просрочка (`expiresAt` через несколько
   секунд), отзыв, перевыпуск, битые префиксы/секреты/ID, подмена `act`↔`ctl`.
3. **Claims**: обязательность `expiresAt`, неизвестные/дублирующие claims,
   anchor/alias, типы, нормализация `r/w/rw/x`, пустые allowlist,
   `?repo=`/`?project=` фильтрация.
4. **Ишуи/комментарии/лейблы**: CRUD, закрытие/переоткрытие, фильтры списка,
   лейблы по ID и имени, привязка комментария к ишую, `403` при отсутствии
   каждого claim.
5. **Проекты** (web-адаптер): чтение досок org/user, добавление/перемещение/
   удаление карточки, `repo` traversal/чужой owner, идемпотентность,
   второй контур ACL (удаление бота из `writers2` → `404`, возврат → `200`).
6. **Защитные проверки**: path traversal (`..`, `%2e%2e`, `//`, `;`,
   `%5c`), `X-HTTP-Method-Override`, `Upgrade`, CSRF, chunked body больше
   `max_body_bytes` → `413` (как и с `Content-Length`), некорректный
   `Content-Length` → `400`.
7. **Rate limit**: login — по IP+username и по IP (`429` + `Retry-After`,
   `X-Forwarded-For` не помогает), action/control API — по токену/пользователю
   и IP; для разрушительных проверок — отдельный экземпляр с малыми
   лимитами (`default_rate_limit`, `login_rate_limit`, `login_ip_rate_limit`).
8. **Аудит и утечки**: есть записи для успешных/неуспешных запросов;
   в аудите/ответах/логах нет cookie/PAT/секретов токенов/паролей; DTO не
   содержат сырых полей Forgejo.
9. **FEA-пользователи и гонки**: создание/сброс/дизейбл, запрет понизить
   последнего администратора (`409`), конкурентный тест (оба запроса
   одновременно: один `200`, второй `401`/`409`, активный админ остаётся;
   всё равно выполняйте на копии и восстанавливайте фикстуры).
10. **Web-UI** (если браузерные e2e): вход, принудительная смена пароля,
    вкладки токенов/пользователей/аудита, редактор claims, показ секрета
    один раз.

---

## 7. Известные особенности и обходы для e2e

Находки №1–9 исправлены (см. `docs/findings.md`); в e2e учитывайте
актуальные особенности:

| Тема | Актуальное поведение |
|---|---|
| Cookie | `POST /api/v1/forgejo-users`/`check`/`cookie` и `fj-user add/check` проверяют cookie через web `GET /user/settings`; в `forgejo_mode=api` отключены. |
| Список проектов | `GET /orgs/{org}/projects` отдаёт корректный `title`; `Edit` игнорируется; allowlist `projects` работает по `id`/`title`. |
| Лимит тела | `max_body_bytes` применяется к фактически прочитанным байтам, включая chunked; некорректный `Content-Length` → `400`. |
| Allowlist | Шаблоны `repos`/`projects` без `/` отклоняются с `400`; используйте `Owner/name`, `Owner/id`. |
| Rate limit | Login — IP+username и IP; control API — IP и пользователь/токен; `429` + `Retry-After`; `X-Forwarded-For` игнорируется; счётчики in-memory. |
| Сессии | Refresh/logout/смена пароля/роль/disable отзывают JWT/cookie; JWT без записи в `fea_sessions` (до обновления) отклоняется. |
| Карточки проектов | Доска и список ишуев проекта фильтруются по `repos`; `?repo=` для чужого репозитория → `403`. |
| Администраторы | Проверка последнего активного админа атомарна (`BEGIN IMMEDIATE`), конкурентный `PATCH` → один `200`, второй `401`/`409`. |
| `forgejo_mode` | `api`: web/проекты/cookie отключены; `web`: `/api/v1/repos/...` отключён, проекты через web `/issues/{index}/info`; `hybrid`: оба пути. |

Дополнительные нюансы:

- **Удаление ишуя**: бот не может удалить ишуй через Forgejo API (`403`);
  для очистки используйте `fjadmin`:

  ```python
  with forgejo_admin() as fj:
      r = fj.delete(f"/api/v1/repos/Acme/app/issues/{index}")
      assert r.status_code == 204
  ```

  Через FEA `DELETE /api/v1/repos/.../issues/{index}` с action-токеном
  приводит к отказу Forgejo (403, нехватка admin-прав у `feabot`) и ошибке
  апстрима на стороне FEA; для очистки используйте `fjadmin`.
- **Web-адаптер и ACL**: если удалить `feabot` из `writers2`, FEA начнёт
  отвечать `404 Project not found` / `404 Upstream resource not found` на
  проектные/репозиторные запросы, хотя `forgejo_users.status` останется
  `active`. Возвращайте бота в команду 3 в `finally`:

  ```bash
  FJ=http://127.0.0.1:3002
  curl -sS -u "$FJ_ADMIN" -X DELETE "$FJ/api/v1/teams/3/members/feabot"
  curl -sS -u "$FJ_ADMIN" -X PUT    "$FJ/api/v1/teams/3/members/feabot"
  ```

  (В живом стенде `feabot` должен быть в `writers2` (id 3) для работы
  проектных тестов; в `readers` (id 4) его быть не должно.)
- **Чужие/несуществующие ресурсы**: `user`-роль на чужой токен получает
  `404`, а не `403`; FEA намеренно скрывает существование чужого токена.
- **`%2f` в пути**: Starlette декодирует `%2f` в `/`; `/api/v1/repos/Acme%2fapp/issues`
  может дойти до обработчика. Для path traversal используйте сырые пути с
  `--path-as-is`/`httpx` и ожидайте `400`. `%5c` в имени репозитория
  отклоняется валидацией имени (`400 INVALID_REQUEST`).
- **Некорректный `Content-Length`**: `Content-Length: abc` uvicorn отклоняет
  сам, до ASGI: `400 text/plain` (`Invalid HTTP request received.`), без
  JSON-конверта FEA.
- **Сырой HTTP через socket**: не делайте `shutdown(SHUT_WR)` сразу после
  отправки запроса — на части путей (например с `%5c`) uvicorn закрывает
  соединение без ответа. Отправляйте `Connection: close` и читайте до EOF.
- **Пользовательские проекты**: `GET /api/v1/users/{username}/projects/{id}`
  ищет проект пользователя; org-проект (`Acme/1`) по этому пути даёт `404`.
  В `POST .../users/feabot/projects/3/issues` поле `repo` без owner означает
  `feabot/<repo>`: репозиторий вне allowlist → `403`, явный чужой owner
  (`Acme/...`) → `400`.
- **Лимит логина на основном стенде**: `10`/мин на IP+username и `30`/мин
  на IP. Полный live-прогон `test_e2e_live` делает около `8` попыток логина;
  при слишком частых перезапусках подождите минуту (или используйте
  изолированный экземпляр).
- **Двойной заголовок `Cookie`/несколько клиентов**: для cookie-тестов
  берите отдельный `httpx.Client` с собственным cookie-jar; не смешивайте
  `Authorization` и cookie в одном запросе.
- **Первичный админ при чистой БД**: при первом старте FEA печатает в
  stdout `username=... temporary_password=...` один раз; пароль нужно
  сменить через `/auth/password` до доступа к control API. Для нового
  экземпляра перехватывайте stdout или читайте его из `server.log`.

### Сидирование `forgejo_users` напрямую (если нужно)

Штатный путь — `POST /api/v1/forgejo-users` или `fj-user add`; прямая запись
в БД остаётся запасным вариантом (сервер можно не останавливать, но лучше до
старта или с последующим рестартом):

```python
import re
from pathlib import Path

from fea.config import load_settings
from fea.crypto import encrypt_json
from fea.db import Database

settings = load_settings("/tmp/opencode/fea-live/config.yml")
key = settings.cookie_key_bytes()
jar = Path("/tmp/opencode/fj-live/feabot.cookies").read_text()
session = re.search(r"\tsession\t(\S+)", jar).group(1)
db = Database(settings.db_path)
# Важно: payload — словарь {"session": "..."}, как ожидает web-адаптер.
db.create_forgejo_user(
    base_url=settings.forgejo_base_url,
    username="feabot",
    session_ciphertext=encrypt_json(key, {"session": session}),
)
```

(Для живого стенда запись уже создана; значение cookie нигде в
документации не приводится, берите его из
`/tmp/opencode/fj-live/feabot.cookies`.)

### Изоляция и восстановление

- **Не мутируйте общие фикстуры без восстановления.** После тестов ACL
  возвращайте `feabot` в `writers2`; после тестов ролей — `admin` активный
  админ, `bob` — `user`; после тестов паролей не оставляйте пользователя с
  неизвестным паролем (или создавайте одноразовых пользователей с
  уникальными именами).
- **Уникальные имена**: новые ишуи/комментарии/пользователи — с префиксом
  запуска (`e2e-<runid>-...`), чтобы не конфликтовать с прошлыми прогонами.
- **Очистка ишуев**: удаляйте через `fjadmin`
  `DELETE /api/v1/repos/Acme/app/issues/{index}`; удаление ишуя также
  убирает его комментарии/лейблы/карточки проекта.
- **Отдельный экземпляр для разрушительных/лимитных тестов**: скопируйте
  `config.yml`, `fea.db` (лучше через `sqlite3` backup API или при
  остановленном FEA), поменяйте `listen_addr` (например,
  `127.0.0.1:18089`), `db_path` и `default_rate_limit`; ключ шифрования
  можно переиспользовать (`cookie.key`). Forgejo при этом общий.
- **Сброс FEA-стенда**: остановить FEA, удалить `fea.db*` и (опционально)
  `cookie.key`, запустить заново — создастся новый первичный админ, но
  токены/пользователей/`forgejo_users` придётся засеять заново.
- **Сброс Forgejo**: удалять `data/forgejo.db` и `repos/` не стоит без
  необходимости — фикстуры org/team/repo/project заново не создаются
  автоматически. Для чистых тестов создавайте новые репозитории/команды
  через API `fjadmin`.

---

## 8. Web-UI: что может пригодиться для Playwright/Selenium

- UI отдаётся на `GET /` (HTML + `/static/app.js`, `/static/app.css`).
  Авторизация — cookie `fea_session`; JS шлёт `credentials: "same-origin"`,
  а для не-GET добавляет `X-FEA-CSRF` из `state.csrf`.
- Ключевые элементы (`fea/static/index.html`):

  | Назначение | Селектор |
  |---|---|
  | форма входа | `#login-form`, `#login-username`, `#login-password`, `#login-submit` |
  | принудительная смена пароля | `#password-view`, `#password-form`, `#password-current`, `#password-new`, `#password-confirm`, `#password-submit` |
  | основное приложение | `#app-view`, `#current-username`, `#current-role`, `#logout-btn` |
  | вкладки | `#tab-tokens`, `#tab-fea-users-btn`, `#tab-audit-btn`, `[data-tab="tokens|fea-users|audit"]` |
  | список/создание FEA-пользователей | `#add-fea-user-btn`, `#fea-user-form`, `#fea-user-username`, `#fea-user-role`, `#fea-user-save` |
  | редактор токена | `#token-form`, `#token-name`, `#token-kind`, `#token-forgejo-user`, `#claim-toggles`, `#token-yaml`, `#token-save` |
  | модалка секрета | `#secret-modal`, `#secret-value`, `#secret-copy` |
  | модалка Forgejo cookie | `#forgejo-form`, `#forgejo-cookie`, `#forgejo-save` |
  | аудит | `#audit-body`, `#refresh-audit-btn` |

- Для «Добавить пользователя Forgejo» в поле `#forgejo-cookie` вставляется
  `Cookie`-заголовок с cookie `session` нужного аккаунта Forgejo, например
  `session=3f9a2c7d1e8b4a60` или `Cookie: session=3f9a2c7d1e8b4a60`
  (префикс `Cookie:` и дополнительные cookie вроде `lang` допустимы).
  На стенде значение удобно получить из cookie-jar:

  ```bash
  # для feabot; для админа Forgejo — fjadmin.cookies
  awk -F'\t' '$6=="session" {print "session="$7}' \
    /tmp/opencode/fj-live/feabot.cookies
  ```

  Полученную строку вставьте в `#forgejo-cookie`. Если запись `feabot` уже
  привязана, для проверки именно добавления используйте другой аккаунт
  Forgejo (например, `fjadmin.cookies`) или обновляйте cookie существующей
  записи через «Обновить cookie».

- Тексты/ошибки в UI на русском; для проверок удобнее ориентироваться на
  HTTP-статусы/JSON, а в UI — на видимые заголовки/`textContent`.
- При первом входе UI сам переключится на форму смены пароля; после смены
  пароля сервер отзывает все сессии пользователя, а `app.js` вызывает
  `loseSession()` и возвращает форму входа — нужен повторный вход с новым
  паролем.
- Для отладки запросов удобно смотреть `page.on("response")` и
  `page.on("console")`: FEA возвращает предсказуемый JSON ошибок.

---

## 9. Минимальный smoke-сценарий (копируемый)

```bash
source /tmp/opencode/fea-live/e2e.env

# 1) FEA жива
curl -sS http://127.0.0.1:18088/api/v1/healthz

# 2) Логин FEA-админа
curl -sS -X POST http://127.0.0.1:18088/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"$FEA_ADMIN_USERNAME\",\"password\":\"$FEA_ADMIN_PASSWORD\"}"

# 3) Forgejo жива и админ-доступ есть
curl -sS -u "$FORGEJO_ADMIN_USERNAME:$FORGEJO_ADMIN_PASSWORD" \
  http://127.0.0.1:3002/api/v1/version

# 4) Action-токен читает ишуй Acme/app#2
TOKEN=$(python3 -c 'import json;print(json.load(open("/tmp/opencode/fea-live/tokens.json"))["readonly"]["token"])')
curl -sS -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:18088/api/v1/repos/Acme/app/issues/2

# 5) Доска проекта Acme/1 отдаёт карточку #2
curl -sS -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:18088/api/v1/orgs/Acme/projects/1
```
