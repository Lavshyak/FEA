# Находки и проблемы

Файл для фиксации найденных проблем/багов/обходов сразу по мере обнаружения.
Ошибки пока не исправляются — только описываются с контекстом для последующего разбора.

---

## 1. FEA не может проверить/добавить Forgejo-пользователя по cookie на реальном Forgejo 17.0.4

**Статус:** найдено 2026-12-21, **исправлено 2026-12-21**.
**Где:** `fea/forgejo/web.py` → `verify_cookie()` → `GET /api/v1/user` с cookie-сессией.

**Исправление:** `verify_cookie` проверяет веб-маршрут `GET /user/settings`,
парсит `input name="name"` (`value`/`data-name`) и отличает редирект на
`/user/login`; mock Forgejo приведён к поведению 17.0.4 (`/api/v1/user` не
принимает cookie, `/user/settings` отдаёт HTML/редирект). Регрессионный тест:
`test_verify_cookie_uses_web_settings_not_api`.

### Симптом

Команда:

```bash
python3 -m fea --config /tmp/opencode/fea-live/config.yml \
  fj-user add --cookie "session=<валидная_сессия_Forgejo>"
```

падает с ошибкой:

```text
Cookie validation failed: Forgejo rejected the session (HTTP 401)
```

При этом та же самая cookie работает на веб-страницах Forgejo:

```bash
curl -H "Cookie: session=<...>" http://127.0.0.1:3002/Acme/-/projects
# 200
```

### Причина

В Forgejo 17.0.4 API (`/api/v1/...`) не принимает веб-сессию (session cookie)
как способ аутентификации.

- В `routers/api/shared/middleware.go` (`buildAuthGroup`, строки ~49–68)
  перечислены `OAuth2`, `HTTPSign`, `AccessToken`, `ActionRuntimeToken`,
  `ActionTaskToken`, `AuthorizedIntegration`, `Basic` — метода `Session` среди
  них нет.
- Поэтому запрос с одной только cookie остаётся неаутентифицированным, и
  `reqToken()` (`routers/api/v1/permissions/req_token.go`) возвращает:
  `401 {"message":"token is required"}`.
- FEA же ожидает, что `GET /api/v1/user` с cookie вернёт логин пользователя
  (см. `verify_cookie` в `fea/forgejo/web.py:58-99`).

### Почему не ловится тестами

`tests/mock_forgejo.py` принимает cookie на `/api/v1/user`, поэтому юнит-тесты
проходят. На реальном Forgejo 17.0.4 поведение другое.

### Стенд, на котором воспроизведено

- Forgejo: `17.0.4+gitea-1.22.0`, бинарник
  `/tmp/opencode/forgejo-live/forgejo`, слушает `http://127.0.0.1:3002`.
  Конфиг `/tmp/opencode/fj-live/conf/app.ini`, лог
  `/tmp/opencode/fj-live/server.log`.
- Бот-аккаунт Forgejo: `feabot` (id 2), PAT со scope `write:issue`, `read:user`.
- Сессия бота получена логином `POST http://127.0.0.1:3002/user/login`;
  cookie `session=...`.
- Проверка:
  ```bash
  curl -i -H "Cookie: session=<...>" http://127.0.0.1:3002/api/v1/user
  # HTTP/1.1 401 Unauthorized
  # {"message":"token is required",...}
  ```

### Обходной путь, использованный для поднятия стенда

Запись `forgejo_users` создана напрямую через FEA-код (без `verify_cookie`):

```python
from fea.config import load_settings
from fea.db import Database
from fea.crypto import encrypt_json

s = load_settings('/tmp/opencode/fea-live/config.yml')
db = Database(s.db_path)
ciphertext = encrypt_json(s.cookie_key_bytes(), {'session': '<cookie>'})
db.create_forgejo_user(s.forgejo_base_url, 'feabot', ciphertext)
```

После этого FEA сможет использовать зашифрованную cookie в web-адаптере
(проектные операции), но штатные `fj-user add` / обновление/проверка cookie
через control API работать не будут.

### Влияние

На реальном Forgejo 17.0.4 нельзя штатно:
- добавить Forgejo-пользователя по cookie (`fj-user add`, `POST /api/v1/forgejo-users`);
- обновить cookie (`POST /api/v1/forgejo-users/{id}/cookie`);
- проверить сессию (`fj-user check`, `POST /api/v1/forgejo-users/{id}/check`).

То есть web-адаптер проектов остаётся без штатного способа привязки сессии.

### Возможное направление исправления (на потом)

Проверять cookie не через API-эндпоинт, а через веб-маршрут Forgejo
(например, страницу настроек/профиля, доступную только авторизованному
пользователю, с разбором логина), либо иным способом, не требующим
session-auth в `/api/v1`. Перед фиксом — тест на реальном Forgejo 17.0.4.

---

## 2. Парсер списка проектов берёт заголовок из ссылки «Edit» → обход фильтра projects

**Статус:** найдено 2026-12-21, **исправлено 2026-12-21**.
**Где:** `fea/forgejo/parse.py` → `_ProjectsListParser` / `parse_projects_list`

**Исправление:** парсер сохраняет первую непустую ссылку на проект и
игнорирует ссылку `Edit`; mock-список проектов содержит `Edit` для регрессии.
Тест: `test_projects_list_ignores_edit_link_and_enforces_title_allowlist`.
(строки 15–70); используется в `fea/services/projects.py` → `list_projects`.

### Симптом

`GET /api/v1/orgs/Acme/projects` для реального Forgejo 17.0.4 возвращает
проекты с заголовком `"Edit"` вместо `Board` / `SecretBoard`:

```json
{"items":[{"id":1,"owner":"Acme","title":"Edit","state":"open","url":"/Acme/-/projects/1"}]}
```

При этом `GET /api/v1/orgs/Acme/projects/1` (доска) возвращает правильный
заголовок `Board`.

### Причина

В HTML списка проектов Forgejo на каждый проект есть две ссылки с одинаковым
`href="/Acme/-/projects/{id}"`: сначала ссылка с названием проекта, затем
ссылка-кнопка `Edit` (с SVG-иконкой). Парсер `_ProjectsListParser` при каждом
закрытии `<a>` перезаписывает `title`, поэтому последняя ссылка (`Edit`)
затирает настоящее название.

Подтверждение из `/Acme/-/projects?state=open`:

```html
<a class="muted tw-break-anywhere" href="/Acme/-/projects/1">Board</a>
...
<a ... href="/Acme/-/projects/1">...svg...Edit</a>
```

### Последствия для allowlist `projects` (проверено)

`list_projects` фильтрует проекты через `Claims.allows_project(owner, id, title)`
по title из парсера, то есть по строке `Edit`:

- токен с `projects: ["Acme/Edit"]` и `project.read: r`:
  - `GET /api/v1/orgs/Acme/projects` → **200, показывает ВСЕ проекты**
    (`Acme/1` и `Acme/2`), хотя ни один из них не разрешён по id/title;
  - `GET /api/v1/orgs/Acme/projects/1` и `/2` → 403 (там title парсится из
    доски правильно — `Board`/`SecretBoard`).
  Итог: обход фильтрации списка проектов (утечка id/названий чужих проектов).
- токен с `projects: ["Acme/Board"]`:
  - `GET /api/v1/orgs/Acme/projects` → `200 {"items":[]}` (разрешённый проект
    не виден в списке);
  - `GET /api/v1/orgs/Acme/projects/1` → 200 (доска доступна).
  Итог: несогласованность list vs get при allowlist по названию проекта.

### Возможное направление исправления (на потом)

Не перезаписывать title при повторной ссылке на тот же проект (брать первую
непустую ссылку / игнорировать ссылки с текстом `Edit`), либо парсить заголовок
из отдельного элемента, а не из всех `<a href=...>`; добавить тест на реальном
HTML Forgejo со ссылкой Edit.

---

## 3. Лимит размера тела (`max_body_bytes`) обходится chunked-запросом без Content-Length

**Статус:** найдено 2026-12-21, **исправлено 2026-12-21**.
**Где:** `fea/app.py` → middleware `guard_and_audit` (строки ~490–498):

**Исправление:** middleware читает тело через `request.stream()` с накоплением
до `max_body_bytes`, при превышении сразу возвращает `413` (не читая тело
целиком) и кэширует принятое тело в `request._body`; некорректный/отрицательный
`Content-Length` даёт `400`, завышенный — `413`. Работает и для chunked-запросов
без `Content-Length`. Тест: `TestBodyLimit.test_chunked_body_limit_and_invalid_content_length`.
проверяется только заголовок `Content-Length`:

```python
try:
    content_length = int(request.headers.get("content-length", "0") or "0")
except ValueError:
    content_length = 0
if content_length > settings.max_body_bytes:
    early = _error_response(413, ..., "Request body is too large")
```

**Конфиг стенда:** `max_body_bytes: 1048576` (1 МиБ).

### Симптом (воспроизведено)

С `Content-Length`:

```text
POST /api/v1/tokens/validate, Content-Length ~2 МиБ
→ 413 {"error":{"code":"INVALID_REQUEST","message":"Request body is too large"}}
```

Тот же запрос через `Transfer-Encoding: chunked` (без `Content-Length`):

```text
POST /api/v1/tokens/validate, chunked ~2 МиБ
→ 200 {"claims":{...},"claims_yaml":"..."}
```

То есть тело больше лимита было полностью прочитано, распарсено и обработано.

### Причина

При отсутствии `Content-Length` `content_length` считается равным `0`,
проверка не срабатывает; фактический размер тела при чтении нигде не
ограничивается. Аналогично обходятся запросы с некорректным/нечисловым
`Content-Length` (`except ValueError: content_length = 0`).

### Влияние

- DoS/исчерпание памяти и CPU на разбор больших JSON/YAML.
- `max_body_bytes` не является гарантией: любой клиент может прислать
  произвольно большой chunked-body.
- То же ограничение относится к `claims_yaml` (лимит 64 КиБ проверяется
  внутри `parse_claims` уже после чтения всего тела; впрочем, для claims он
  срабатывает как 400, но общий лимит тела — нет).

### Возможное направление исправления (на потом)

Считать байты тела по факту (обёртка над `receive`/стриминг с лимитом,
либо ASGI-middleware, читающая тело с ограничением), а не доверять только
`Content-Length`; при превышении — 413 и обрыв соединения.

---

## 4. Голые имена в `repos`/`projects` матчатся у любого владельца (шире, чем задокументировано)

**Статус:** найдено 2026-12-21; **исправлено 2026-12-21** (решение пользователя:
запретить при валидации — требовать явный `owner/name` и `owner/id`, шаблоны
без `/` отклонять с `400`).

**Исправление:** `_validate_resource_list` требует `/` и непустые owner/name;
`allows_repo`/`allows_project` матчат только `owner/name` / `owner/id` /
`owner/title` и больше не матчат голые имена/ID. Тесты: `test_claims.py`
(`test_bare_resource_patterns_are_rejected`,
`test_manually_constructed_bare_patterns_do_not_match`) и
`test_control.py` (`test_bare_resource_claims_are_rejected`).
**Где:** `fea/claims.py`:
- `Claims.allows_repo` (строки ~176–187): если в шаблоне нет `/`, то
  `fnmatch(full, pattern)` не сработает, но затем проверяется
  `fnmatch(repo.lower(), p)` — **без owner**;
- `Claims.allows_project` (строки ~189–210): в кандидаты добавляются
  `str(project_id)` и `title` **без owner**.

В `docs/permissions.md` и примерах allowlist описан как
`repos: ["Acme/app"]`, `projects: ["Acme/1"]`; про голые имена/ID и матчинг
по любому владельцу не сказано.

### Что проверено на стенде

1. Создан репозиторий `feabot/app` (то же имя `app`, другой владелец), плюс
   уже был `Acme/app`. Токен с `repos: [app]` и `issue.read: r`:
   - `GET /api/v1/repos/Acme/app/issues` → 200 (ожидаемо по задумке владельца);
   - `GET /api/v1/repos/feabot/app/issues` → **200** (неожиданно: другой
     владелец, но то же имя репозитория);
   - `GET /api/v1/repos/feabot/botrepo/issues` → 403 (не матчится).
2. Создан проект `Board` у пользователя `feabot` (id 3) в дополнение к
   `Acme/Board` (id 1). Токен с `projects: [Board]` и `project.read: r`:
   - `GET /api/v1/orgs/Acme/projects/1` → 200;
   - `GET /api/v1/users/feabot/projects/3` → **200** (другой владелец).
   Аналогично `projects: ["1"]` матчится по глобальному `project_id` без
   привязки к владельцу (ID проектов в Forgejo глобальные, поэтому эффект
   ограничен, но семантика «allowlist ресурса» размывается).

### Влияние

Если администратор FEA выдаёт токен с голым именем (`repos: [app]`,
`projects: [Board]`), думая, что ограничивает его своим owner/org, токен
получает доступ к одноимённым ресурсам **любого** владельца (в пределах ACL
Forgejo-аккаунта). Это расширение области доступа относительно ожиданий и
документации; для `projects` дополнительно ломается/ведёт себя странно в
сочетании с находкой №2.

### Возможное направление исправления (на потом)

Либо запретить шаблоны без `/` в `repos`/`projects` (валидация claims),
либо документировать их как глобальные имена; либо при матчинге без `/`
явно требовать owner из контекста (но тогда непонятно, какой owner у
`/users/{username}/projects` и `/orgs/{org}/projects` — он известен в
запросе, можно передавать owner и матчить только `owner/name`).

---

## 5. Нет rate limit на `POST /api/v1/auth/login` (и перебора пароля)

**Статус:** найдено 2026-12-21, **исправлено 2026-12-21**.
**Где:** `fea/app.py` → `auth_login` / `fea/services/control.py` → `login`;

**Исправление:** добавлены rate limit'ы: `POST /api/v1/auth/login` — по
IP+normalized username (`login_rate_limit`, env `FEA_LOGIN_RATE_LIMIT`) и общий
по IP (`login_ip_rate_limit`, env `FEA_LOGIN_IP_RATE_LIMIT`); control API
(JWT/cookie) — по IP и FEA-пользователю; control/action-токены — по токену и
IP. При превышении — `429 RATE_LIMITED` с `Retry-After`. `X-Forwarded-For` не
доверяется (используется `request.client.host`). Попытки входа (включая `429`)
пишутся в аудит с `actor_id=fea_login:<username>` без пароля. Тесты:
`TestLoginRateLimit`, `TestControlApiRateLimit`.
`RateLimiter` вызывается только в `authenticate_action` (`fea/auth.py:126`)
и `_control_token_context` (`fea/auth.py:229`), но не в `login`,
`authenticate_control` (JWT/cookie) и не по IP.

Документ `docs/security.md` требует: «Вход: rate limit по IP и логину,
аудит успешных и неуспешных попыток», «Rate limit по токену и IP».
(В `docs/status.md` есть оговорка, что rate limit сейчас только по токену,
но для входа ограничения нет вообще.)

### Симптом (воспроизведено на живом FEA)

30 подряд неудачных `POST /api/v1/auth/login` с `username=admin` и разными
неверными паролями:

```text
статусы: [401, 401, ..., 401]  (все 30)
429 / Retry-After: нет
несуществующий пользователь: 401
```

То есть пароль можно перебирать без ограничений частоты; также нет
задержки/блокировки после серии неудач.

### Аудит

Попытки логируются (в `/api/v1/audit` есть строки
`POST /api/v1/auth/login` с `outcome=allow/deny`, `status=200/401`), но без
имени пользователя (`actor_id=null`), что затрудняет расследование перебора.

Дополнительно `RateLimiter` не вызывается для JWT/cookie-аутентификации в
`authenticate_control` (`fea/auth.py:249-280`): ограничение действует только
на `action`-токены (`token:<id>`) и `control`-токены
(`control-token:<id>`). Запросы с JWT/cookie к control API (включая
`/api/v1/auth/login`, `/api/v1/auth/refresh`, `/api/v1/tokens`) не имеют
лимита ни по токену/сессии, ни по IP.

### Влияние

- Онлайн-перебор паролей FEA-пользователей (в т.ч. администратора) с
  неограниченной скоростью.
- DoS по CPU: каждый неверный вход проверяет argon2id-хэш, что делает
  перебор ещё и ресурсоёмким для сервера.
- Нет ограничения частоты запросов с украденным JWT/cookie (можно быстро
  перебирать/эксплуатировать control API, создавать токены, смотреть аудит).
- Требования `docs/security.md` не выполнены.

### Возможное направление исправления (на потом)

Добавить отдельный лимитер на `POST /api/v1/auth/login` по ключу
`login:<ip>:<normalized_username>` (и общий по IP), возвращать 429 с
`Retry-After`; логировать в аудит имя пользователя/причину отказа (без
пароля). Ввести лимит по IP для control API и/или по сессии/JWT (`jti`/user).
Учесть `X-Forwarded-For` только от доверенного прокси.

---

## 6. Logout / refresh / смена пароля не отзывают старые JWT и cookie-сессии

**Статус:** найдено 2026-12-21, **исправлено 2026-12-21**.
**Где:** `fea/app.py` → `auth_logout`, `auth_refresh`, `auth_change_password`;

**Исправление:** таблица `fea_sessions` хранит `jti`, пользователя, срок и
`revoked_at`; `authenticate_control`/cookie проверяют активность сессии. При
`refresh` выпускается новая сессия и отзывается старая; `logout` отзывает
текущую; смена/сброс пароля, смена роли и `disabled` отзывают все сессии
пользователя. JWT/cookie без записи в `fea_sessions` (выданные до обновления)
отклоняются. Тесты: `TestSessionRevocation`.
`fea/jwt_auth.py` → `issue_access_token`/`decode_access_token`;
`fea/auth.py` → `_from_session_cookie`, `authenticate_control`.
JWT stateless и нигде не хранится список отозванных `jti`/сессий; cookie
содержит тот же JWT.

### Симптомы (воспроизведено)

1. `POST /api/v1/auth/refresh` с действующим JWT выдаёт новый JWT и новый
   `csrf_token` (`jti` новый), но **старый JWT продолжает работать**:
   ```text
   old jwt GET /api/v1/tokens до refresh  -> 200
   POST /api/v1/auth/refresh             -> 200 (новый JWT/CSRF)
   old jwt GET /api/v1/tokens после      -> 200
   ```
2. `POST /api/v1/auth/logout` с cookie + `X-FEA-CSRF` возвращает 200 и
   очищает cookie у клиента, но **старое значение cookie остаётся валидным**:
   ```text
   после logout клиент без cookie GET /auth/session -> 401
   повтор Cookie: fea_session=<старое> GET /auth/session -> 200
   Cookie: fea_session=<старое> + старый X-FEA-CSRF POST /tokens -> 201
   ```
   То есть отзыв сессии не происходит, logout — только удаление cookie на
   клиенте.
3. После смены пароля (`POST /api/v1/auth/password`, проверено на `bob`)
   старые JWT и старая cookie-сессия продолжают проходить
   `GET /api/v1/auth/session` и `GET /api/v1/tokens` с прежними правами.

### Влияние

- Украденный JWT/cookie остаётся действующим до `exp` (по умолчанию 900 с,
  настраивается `jwt_ttl_seconds`) даже после явного logout, refresh или
  смены пароля.
- `docs/security.md` заявляет «refresh с ротацией и отзывом» и «отзыв
  сессий» — фактически ни ротации с отзывом старого, ни отзыва при logout
  нет. При смене пароля/подозрении на компрометацию нельзя инвалидировать
  сессии без отключения пользователя/смены `jwt_secret`.

### Возможное направление исправления (на потом)

Хранить `jti`/session id с отзывом в БД (или серверную таблицу сессий),
при refresh/logout/смене пароля отзывать старые `jti` (и cookie), проверять
отзыв в `decode_access_token`/`authenticate_control`; при смене пароля
инвалидировать все сессии пользователя; `auth_refresh` должен ротировать
сессию с отзывом предыдущей.

---

## 7. Доска/ишуи проекта раскрывают карточки ишуев из репозиториев вне allowlist `repos`

**Статус:** найдено 2026-12-21; **исправлено 2026-12-21** (решение пользователя:
фильтровать карточки по allowlist `repos`).

**Исправление:** `get_project` и `list_project_issues` фильтруют карточки
через `claims.allows_repo(repo_owner, repo)`; `?repo=` по-прежнему проверяет
allowlist и даёт `403` для неразрешённого репозитория. Тест:
`test_project_cards_filtered_by_repo_allowlist`.
**Где:** `fea/services/projects.py` → `get_project` (`board_dto`),
`list_project_issues` (строки ~100–145); проверяется только
`project.read`/`project.issue.list` и `require_project` по `projects`, но не
`repos` для карточек, попавших на доску.

### Симптом (воспроизведено)

Создан action-токен:

```yaml
expiresAt: 2027-03-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
projects: [Acme/1]
project.read: r
project.issue.list: r
# repos отсутствует (пустой allowlist)
```

На доске `Acme/1` есть карточка ишуя `Acme/app#2`:

- `GET /api/v1/orgs/Acme/projects/1` → **200**, в колонке `Backlog` отдаётся
  карточка с `repo: "Acme/app"`, `issue_index: 2`, `title` и `url`
  (ишуй из репозитория, которого нет в `repos`);
- `GET /api/v1/orgs/Acme/projects/1/issues` → **200**, тот же список карточек;
- при этом прямой доступ к репозиторию запрещён:
  `GET /api/v1/repos/Acme/app/issues` и `/issues/2` → 403
  (`Token has no issue.read permission` / repo allowlist).

Аналогично с `repos: [Acme/secret]` (разрешён другой репо):
- `GET .../projects/1` и `GET .../projects/1/issues` → 200 с карточкой
  `Acme/app`;
- фильтр `?repo=secret` → 200 `items: []`;
- фильтр `?repo=app` → 403 `Token has no permission for repository Acme/app`.
То есть без query-параметра токен видит карточки всех репозиториев доски,
а с `?repo=app` — получает 403 за попытку отфильтровать уже показанные
данные.

### Влияние

- Утечка метаданных ишуев (repo, номер, заголовок, колонка, URL) из
  репозиториев, не разрешённых в `repos`; токену с правом только на проект
  доступны данные чужих репозиториев, если они добавлены в проект.
- Обход согласованной модели allowlist из `docs/permissions.md`: «действия
  над репозиторием/проектом требуют подходящей записи в соответствующем
  списке»; фильтрация по `repos` применяется к `?repo=`, но не к самой
  выдаче.

### Возможное направление исправления (на потом)

Либо фильтровать карточки в `get_project`/`list_project_issues` через
`ctx.claims.allows_repo(owner, repo_name)` (скрывать/не отдавать
неразрешённые), либо явно задокументировать, что `project.read`/
`project.issue.list` даёт доступ ко всем карточкам проекта независимо от
`repos`, и убрать противоречивое поведение `?repo=` (при явном фильтре
также учитывать `repos`).

---

## 8. Гонка при изменении ролей/статусов FEA-пользователей оставляет FEA без активного администратора

**Статус:** найдено 2026-12-21, **исправлено 2026-12-21**.
**Где:** `fea/services/control.py` → `update_fea_user` (строки ~175–200):

**Исправление:** проверка последнего активного администратора и обновление
выполняются атомарно в `db.update_fea_user_protecting_admins` под
`BEGIN IMMEDIATE`; при нарушении инварианта — `409 CONFLICT`. Тесты:
`TestConcurrentAdminUpdates` (два потока/два HTTP-запроса).

```python
if removing_active_admin and state.db.count_active_admins() <= 1:
    raise conflict("At least one active admin is required")
updated = state.db.update_fea_user(user_id, role=..., status=...)
```

Проверка «остался ли ещё администратор» (`SELECT COUNT(*)`) и обновление
роли/статуса — отдельные SQLite-транзакции без блокировки/`BEGIN IMMEDIATE`;
между ними нет атомарности и нет проверки условия в самом `UPDATE`.
Синхронные FastAPI-эндпоинты выполняются в threadpool, поэтому запросы
реально параллельны.

### Симптом (воспроизведено на живом FEA)

1. Создан второй активный администратор (`bob`). Оба администратора
   (`admin` и `bob`) получили JWT с `role=admin`.
2. Одновременно (через `threading.Barrier`, два HTTP-запроса) отправлены:
   - `admin` → `PATCH /api/v1/fea-users/{bob_id}` `{"role":"user"}`;
   - `bob` → `PATCH /api/v1/fea-users/{admin_id}` `{"role":"user"}`.
3. Результат с первой же попытки:
   ```text
   PATCH bob -> 200 {"role":"user", ...}
   PATCH admin -> 200 {"role":"user", ...}
   SQL: SELECT COUNT(*) FROM fea_users WHERE role='admin' AND status='active' = 0
   ```

Оба запроса увидели `count_active_admins() == 2`, прошли проверку и
понизили друг друга. В FEA не осталось ни одного активного администратора;
после этого control API для управления пользователями/токенами недоступен
(восстановление только правкой БД/CLI).

Аналогично может сработать комбинация «один понижает роль, второй
отключает статус».

### Влияние

- Нарушение инварианта «нельзя оставить FEA без хотя бы одного активного
  администратора» (`docs/api.md`, `docs/status.md`).
- Полная блокировка control API (DoS административного контура) двумя
  параллельными запросами с правами администратора.

### Возможное направление исправления (на потом)

Выполнять проверку и обновление в одной транзакции с блокировкой
(`BEGIN IMMEDIATE` в SQLite) либо одним атомарным SQL: например,
`UPDATE ... WHERE` с проверкой подзапроса количества активных админов
(или `SELECT ... FOR UPDATE` в PostgreSQL); при `rowcount==0` возвращать 409.
Добавить тест с конкурентными запросами.

---

## 9. Настройка `forgejo_mode` (`api` / `web` / `hybrid`) нигде не используется

**Статус:** найдено 2026-12-21; **исправлено 2026-12-21** (решение пользователя:
реализовать режимы: `hybrid` — API + web; `api` — web-адаптер и
cookie-операции отключены; `web` — только web-адаптер, REST-эндпоинты
ишуев/комментариев/лейблов отключены).

**Исправление:** `create_app` не создаёт `WebSessionManager` в `api` и удаляет
проектные маршруты и cookie-мутации `/forgejo-users`; в `web` удаляются
`/api/v1/repos/...`, проектные операции идут через web-адаптер, внутренний ID
ишуя берётся из web `/{owner}/{repo}/issues/{index}/info`. Сервисы и CLI
дополнительно запрещают cookie-операции в `api`. Тесты: `tests/test_modes.py`,
`test_cli.py::test_cookie_operations_disabled_in_api_mode`.
**Где:** `fea/config.py` (строки 40, 108, 175–176) — значение читается и
валидируется, но больше нигде в коде не применяется. `WebSessionManager` и
web-адаптер проектов подключаются в `create_app` всегда.

### Что проверено

Сделана копия БД/конфига (`/tmp/opencode/fea-live-rl`, порт `18089`) с
`forgejo_mode: api`; сервер запущен. Запрос:

```bash
curl -H "Authorization: Bearer $FULL_TOKEN" \
  http://127.0.0.1:18089/api/v1/orgs/Acme/projects/1
# HTTP 200, доска Board возвращена (через web-адаптер/cookie)
```

То есть в режиме `api` проектные операции всё равно доступны через
web-адаптер, а в режиме `web` API-адаптер ишуев, наоборот, не отключается.

### Влияние

- Оператор не может отключить web-адаптер/использование cookie-сессий
  настройкой `forgejo_mode`, хотя конфиг и документация
  (`docs/architecture.md`, `config.example.yml`) её предусматривают.
- Ожидания по безопасности (например, «работаем только через официальный
  REST API без cookie») не соответствуют фактическому поведению.

### Возможное направление исправления (на потом)

Либо реализовать ветвление по `forgejo_mode` (в `api` запрещать
web-адаптер/не принимать cookie-операции; в `web` — только web-адаптер),
либо удалить неиспользуемую настройку из конфига и документации.
