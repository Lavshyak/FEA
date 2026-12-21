# Живая проверка FEA + Forgejo (2026-12-21)

Отчёт о том, что и как проверялось на реальном стенде FEA + Forgejo.
Найденные проблемы и их разбор — в [`findings.md`](findings.md) (пункты 1–9).
Код по итогам проверки не исправлялся.

> **Обновление 2026-12-21:** находки №1–9 исправлены и покрыты тестами
> (см. [`findings.md`](findings.md), [`fix-notes.md`](fix-notes.md));
> этот отчёт описывает состояние стенда **до** исправлений и оставлен как
> исторический протокол воспроизведения.

Секреты (пароли, PAT, cookie, токены) в этом файле намеренно не приводятся;
они лежат во временных файлах вне репозитория (`/tmp/opencode/...`).

---

## 1. Стенд

- **Forgejo:** версия `17.0.4+gitea-1.22.0`, запущен бинарником
  (Docker/`dockerd` в окружении недоступен), слушает `http://127.0.0.1:3002`.
  Конфиг: `/tmp/opencode/fj-live/conf/app.ini`, лог:
  `/tmp/opencode/fj-live/server.log`.
- **FEA:** `python3 -m fea --config /tmp/opencode/fea-live/config.yml serve`,
  слушает `http://127.0.0.1:18088`, лог:
  `/tmp/opencode/fea-live/server.log`, БД:
  `/tmp/opencode/fea-live/fea.db`.
- **Конфиг FEA для стенда:**
  - `forgejo_mode: hybrid`
  - `forgejo_version: "17.0.4"`
  - `max_body_bytes: 1048576` (1 МиБ)
  - `default_rate_limit: 1000` (для основного прогона; отдельный лимит
    проверялся на копии с `5`)
  - `audit_enabled: true`
  - `cookie_secure: false` (локальный HTTP-стенд)
- **Данные Forgejo:**
  - админ `fjadmin`, бот `feabot` (id 2);
  - организация `Acme`, репозитории `Acme/app`, `Acme/secret`,
    `feabot/botrepo`, `feabot/app`;
  - команды: `writers2` (id 3, write + все репозитории), `readers`
    (id 4, read-only);
  - PAT бота со scope `write:issue`, `read:user`;
  - веб-сессия бота (`session=...`) и админа сохранены в cookie-jar;
  - проекты: `Board` (org `Acme`, id 1), `SecretBoard` (org `Acme`, id 2),
    пользовательский `Board` (`feabot`, id 3).
- **Данные FEA:**
  - первичный админ `admin` создан при первом старте, временный пароль из
    stdout сменён через `POST /api/v1/auth/password`;
  - запись `forgejo_users` id 1 (`feabot`, `active`) создана напрямую через
    `Database.create_forgejo_user` + `encrypt_json`, потому что штатная
    проверка cookie не работает на Forgejo 17.0.4 (см. findings №1);
  - через API выпущены action-токены с разными claims (`full`, `readonly`,
    `writeonly`, `emptyres`, `otherrepo`, `otherproj`, `repoonly`,
    `r_issueupdate`, `w_issueupdate`, `read_claim_w`, `rw_readonly` и др.)
    и control-токен администратора.
- **Временные артефакты** (вне репозитория): `/tmp/opencode/fj-live`,
  `/tmp/opencode/fea-live`, `/tmp/opencode/fea-live-rl` (копия БД/конфига для
  rate-limit и `forgejo_mode`). В них могут быть секреты.

### Как запускалось

```bash
# Forgejo (бинарник, конфиг /tmp/opencode/fj-live/conf/app.ini)
# ... запущен на 127.0.0.1:3002

# FEA
cd /mnt/FEA
python3 -m fea --config /tmp/opencode/fea-live/config.yml serve

# healthcheck
curl -sS http://127.0.0.1:18088/api/v1/healthz
# {"status":"ok","version":"0.2.0"}
```

Проверки выполнялись HTTP-запросами (`curl --path-as-is`, Python `httpx`) и
точечными запросами в SQLite стенда для контроля состояния/секретов.
Для запросов с телом > лимита использовался `httpx` с обычным
`Content-Length` и с генератором чанков (chunked).

---

## 2. Что проверено

### 2.1. Аутентификация, токены и разделение плоскостей

**Как:** `POST /api/v1/auth/login`, `POST /api/v1/auth/password`,
`GET /api/v1/auth/session`, `POST /api/v1/tokens`, `GET /api/v1/me`,
`POST /api/v1/tokens/{id}/reissue`, `DELETE /api/v1/tokens/{id}`;
запросы с action-токеном в control API и с control-токеном в action API.

**Результат:**

- До смены временного пароля control API отвечал
  `403 PASSWORD_CHANGE_REQUIRED`; после смены — `200`.
- `POST /api/v1/auth/login` возвращает JWT, CSRF и ставит cookie
  `fea_session` с `HttpOnly; Max-Age=900; Path=/; SameSite=lax`
  (атрибут `Secure` в локальном HTTP-конфиге отсутствует).
- `GET /api/v1/me` с action-токеном возвращает метаданные и claims, но не
  сам секрет.
- **Разделение плоскостей работает:**
  - action-токен на `GET /api/v1/tokens`, `/fea-users`, `/forgejo-users`,
    `/audit` → `403`;
  - control-токен на `GET /api/v1/me` → `403`, на control-эндпоинты → `200`.
- **Жизненный цикл токена:**
  - короткоживущий токен (4 с): до истечения `200`, через 5 с —
    `401 Token has expired`;
  - отзыв: `DELETE` → `200`, повторный `DELETE` идемпотентно `200`; старый
    токен → `401 Token has been revoked`;
  - перевыпуск: старый секрет → `401 Invalid FEA token`, новый → `200`;
  - искажённые/неизвестные токены (подмена символа, неверная длина,
    нечисловой/нулевой id, пустой секрет, подмена префикса `act`/`ctl`,
    чужой id) — все отклонены.
- **Валидация claims** (`POST /api/v1/tokens/validate`): неизвестный claim,
  отсутствие `expiresAt`, прошедшая дата, дата без таймзоны, неверное
  значение, дубликат ключа, YAML anchor/alias, нестроковый ключ,
  `repos` не списком, неверная версия, пустой/не-mapping YAML — `400`.
- Нормализация значений подтверждена: у read-only действий `rw → r`,
  `w → отсутствие права`; у write-only `rw → w`, `r → отсутствие права`;
  `x` отбрасывается.

---

### 2.2. Claims, allowlist и действия над репозиториями/ишуями

**Как:** выпущены токены с разными наборами claims и проверены успешные и
запрещённые операции по всем маршрутам `issues`, `comments`, `labels`,
`projects`.

**Результат:**

- **`readonly`**: чтение ишуев/комментариев/лейблов/проектов → `200`;
  создание/изменение/удаление ишуя, комментариев, лейблов, проектных
  операций → `403`.
- **`writeonly`**: `POST` ишуя → `201`; чтение ишуя, `PATCH`, `DELETE` →
  `403`. Удаление ишуя также упирается в ACL Forgejo (у бота нет прав
  администратора на удаление).
- **Пустые/отсутствующие `repos`/`projects`**: доступ к соответствующим
  репозиториям/проектам запрещён (`403`).
- **`repos: [Acme/secret]` + `projects: [Acme/1]`**: `Acme/secret` → `200`,
  `Acme/app` → `403`; проект 1 → `200`, проект 2 → `403`.
- **`projects: [Acme/2]`**: проект 1 → `403`, проект 2 → `200`.
- **`issue.update`**:
  - `issue.update: r` — чтение ишуя `200`, `PATCH` `403`;
  - `issue.update: w` — чтение `403`, `PATCH` `200`;
  - `issue.read: w` / `issue.create: r` — нормализуются в отсутствие права
    и не дают доступа.
- **`issue.update` с полем `labels`** дополнительно требует
  `issue.label.write` (`403` без него).
- **Ишуи/комментарии/лейблы (happy path):** создание ишуя (`201`, index 2),
  чтение, `PATCH` заголовка/закрытие/переоткрытие, создание/список/
  редактирование/удаление комментария, список лейблов, добавление/полная
  замена/снятие лейбла — работают на реальном Forgejo.
- **Проекты (web-адаптер):** чтение досок, добавление ишуя в проект,
  список ишуев проекта, перемещение по колонкам, удаление из проекта —
  выполняются; повторное удаление идемпотентно. Пользовательский проект
  `feabot/Board` (id 3) доступен по `/api/v1/users/feabot/projects/3`.
- **Аргумент `repo` в проектных операциях:** traversal-значения
  (`app/../../feabot/botrepo`, `..`, URL-encoded вариант), чужой владелец
  (`feabot/botrepo` в org-проекте `Acme`) → `400 Invalid repository` /
  `Repository must belong to the project owner`.
- **Найдены и зафиксированы проблемы:** №2 (парсер заголовка проекта
  «Edit» → обход фильтра `projects`), №4 (голые имена матчатся у любого
  владельца), №7 (карточки ишуев из репозиториев вне `repos` на доске).

---

### 2.3. Path traversal, методы, заголовки, лимит тела

**Как:** `curl --path-as-is` и `httpx` с сырыми путями/заголовками/телом.

**Результат:**

- Сырой путь с `..`, `%2e%2e`, `//`, `;`, двойным URL-кодированием
  traversal → `400 Invalid request path`.
- Экранированный слэш `%2f` в корректном маршруте декодируется ASGI в
  обычный путь и проходит обычные проверки авторизации; backslash/`%5c`
  отклоняется (`404`/`400`).
- `X-HTTP-Method-Override: PATCH` на `POST` → `400 Method override is not
  allowed`; `X-Method-Override` не учитывается (запрос получает `405`).
- `Upgrade: websocket` без `Connection: Upgrade` → `400 Protocol upgrade is
  not allowed`; попытка WebSocket-подключения к HTTP-маршруту не
  устанавливает соединение (uvicorn отвечает `400`).
- **Лимит тела:**
  - `POST /api/v1/tokens/validate` с ~2 МиБ и `Content-Length` → `413
    {"error":{"code":"INVALID_REQUEST","message":"Request body is too large"}}`;
  - тот же объём через `Transfer-Encoding: chunked` без `Content-Length`
    → `200` и тело обработано (findings №3).
- **CSRF (cookie-сессия):**
  - `GET /api/v1/auth/session` с cookie → `200`;
  - `POST /api/v1/tokens/validate` с cookie без `X-FEA-CSRF` → `403
    Invalid or missing CSRF token`;
  - с неверным `X-FEA-CSRF` → `403`;
  - с правильным `X-FEA-CSRF` → `200`;
  - с `X-HTTP-Method-Override: GET` → `400 Method override is not allowed`;
  - с `?_method=GET` без CSRF → `403` (метод не подменяется);
  - tampered cookie / отсутствие cookie / невалидный Bearer → `401`.

---

### 2.4. Rate limit

**Как:** основной стенд имел `default_rate_limit: 1000`; для проверки
сделана копия БД и конфига `/tmp/opencode/fea-live-rl` с
`default_rate_limit: 5` и портом `18089`. Затем 8 запросов одним action-
токеном и 1 запрос другим.

**Результат:**

```text
full token: 200, 200, 200, 200, 200, 429, 429, 429
6-й ответ: {"error":{"code":"RATE_LIMITED","message":"Rate limit exceeded"}}
Retry-After: 60
другой токен после лимита: 200
```

- Rate limit по action-токену работает ([token_id] отдельный bucket).
- **Логин:** 30 подряд неудачных `POST /api/v1/auth/login` с одним
  логином — все `401`, ни одного `429`/`Retry-After` (findings №5).
- По коду и проверкам: `RateLimiter` вызывается только для action- и
  control-токенов; для JWT/cookie в `authenticate_control` лимита нет
  (отражено в findings №5).

---

### 2.5. Аудит, утечка секретов, DTO allowlist

**Как:** чтение `GET /api/v1/audit`, прямой запрос к таблице `audit_log` в
SQLite, поиск секретов в ответах API, аудите и `server.log`; анализ полей
ответов `/me`, issues, issues/{index}, comments, labels, projects.

**Результат:**

- `GET /api/v1/audit` доступен администратору (`200`), для роли `user` —
  `403`. Записи содержат время, `token_id`, `actor_id`, `action`,
  `resource`, `method`, `path`, `outcome`, `status`, `error_code`,
  `latency_ms`, `ip`.
- В аудит попадают и успешные, и неудачные запросы, включая
  `POST /api/v1/auth/login` (`allow`/`deny`, статусы `200`/`401`); имя
  пользователя в записях логина не сохраняется (`actor_id=null`) — отмечено
  в findings №5.
- **Секреты не найдены** в `audit_log`, в ответе `/api/v1/audit`, в ответах
  `/me`, `/tokens`, `/fea-users`, `/forgejo-users`, `/auth/session` и в
  `server.log`: проверялись cookie-сессия, PAT бота, action/control-токены,
  временные и новые пароли. Исключение — штатно напечатанный один раз при
  первом старте временный пароль первичного админа в `server.log`.
- В DTO не обнаружены запрещённые сырые поля Forgejo:
  `repository`, `original_author`, `assets`, `email`, `password_hash`,
  `session_ciphertext`, `token_hash`, `cookie` и т.п.

---

### 2.6. Второй контур защиты (ACL Forgejo)

**Как:** бот `feabot` удалялся из команд и переводился в read-only через
API Forgejo (`DELETE/PUT /api/v1/teams/{id}/members/feabot`), после чего
проверялись прямой доступ к веб-странице Forgejo с cookie бота и доступ
через FEA. В конце бот возвращён в `writers2`.

**Результат:**

- Бот в read-only команде `readers`: `GET` доски через FEA `200`;
  попытки add/move через web-маршруты Forgejo отклоняются (`404`,
  изменений на доске нет).
- Бот удалён из всех команд:
  - прямой `GET http://127.0.0.1:3002/Acme/-/projects/1` с cookie бота →
    `404`;
  - FEA `GET /api/v1/repos/Acme/app/issues` → `404 Upstream resource not
    found`;
  - FEA `GET /api/v1/orgs/Acme/projects/1` → `404 Project not found`.
  - `forgejo_users.status` при этом остаётся `active` (cookie-сессия жива;
    Forgejo отдаёт 404 из-за ACL).
- Прямое удаление ишуя PAT бота → `403` (Forgejo требует admin-права),
  удаление от имени `fjadmin` → `204`. Второй контур работает.

---

### 2.7. FEA-пользователи, роли и защита последнего администратора

**Как:** `POST/GET/PATCH /api/v1/fea-users`, `reset-password`, вход под
созданным пользователем `bob`, проверка его прав; затем конкурентный тест
двух администраторов через два HTTP-клиента с `threading.Barrier`.

**Результат:**

- Создание `bob` (`role=user`) → `201` с временным паролем; повторное имя →
  `409`; слабый пароль → `400`.
- Вход с временным паролем, `must_change_password=true`, control API
  `403 PASSWORD_CHANGE_REQUIRED`; после смены пароля — `200`.
- Роль `user`:
  - `GET/PATCH/DELETE /api/v1/tokens/{чужой id}` → `404` (скрыт);
  - `GET /tokens` возвращает только свои токены;
  - создание токена (`POST /tokens`) → `403 Admin role is required`;
  - `GET /fea-users`, `/forgejo-users`, `/audit` → `403`;
  - `PATCH` своей роли на `admin` → `403`.
- Защита последнего админа одиночными запросами: понижение роли или
  отключение единственного активного админа → `409`.
- **Конкурентный тест:** двум активным админам (`admin` и временно
  повышенному `bob`) одновременно отправлены `PATCH` друг другу на
  `role=user`; оба вернули `200`, в БД осталось `0` активных
  администраторов с первой попытки (findings №8). После теста роли
  восстановлены; `admin` снова активный админ, `bob` — пользователь.
- Отключение `bob` (`status=disabled`): его JWT → `401`, вход → `401`.
  После повторного включения старый JWT снова стал валиден (`200`) — это
  часть findings №6 (stateless JWT без отзыва).
- Сброс пароля `bob`: старый пароль → `401`, новый временный → `200` с
  `must_change_password=true`.
- Смена пароля, `refresh` и `logout` не инвалидируют старые JWT/cookie
  (findings №6).

---

### 2.8. `forgejo_mode` и отдельные режимы

**Как:** копия БД/конфига `/tmp/opencode/fea-live-rl`, порт `18089`,
`forgejo_mode: api`; запрос проектной доски.

**Результат:** `GET /api/v1/orgs/Acme/projects/1` всё равно вернул `200`
через web-адаптер. Поиск по коду показал, что `forgejo_mode` читается и
валидируется в `fea/config.py`, но больше нигде не используется
(findings №9).

---

## 3. Найденные проблемы (сводка)

Подробности, причины и направления исправления — в [`findings.md`](findings.md).

1. `verify_cookie` через `/api/v1/user` не работает на Forgejo 17.0.4:
   cookie-сессия не принимается API (`401 token is required`).
2. Парсер списка проектов берёт title из ссылки «Edit» → обход фильтра
   `projects`.
3. Лимит `max_body_bytes` обходится chunked-запросом без `Content-Length`.
4. Голые имена в `repos`/`projects` матчатся у любого владельца.
5. Нет rate limit на login (и на JWT/cookie control API); 30 попыток входа
   без `429`.
6. Logout/refresh/смена пароля (и disable→enable) не отзывают старые
   JWT/cookie.
7. Доска/ишуи проекта раскрывают карточки ишуев из репозиториев вне
   allowlist `repos`.
8. Гонка при проверке последнего активного администратора оставляет FEA
   без админов.
9. Настройка `forgejo_mode` не используется.

---

## 4. Что осталось непроверенным / ограничения

- Стенд работает по **HTTP на localhost**, без TLS/HTTPS и Caddy;
  `cookie_secure=false`, поэтому поведение `Secure`-cookie и реального
  reverse-proxy не проверялось.
- Docker в окружении недоступен — проверялся запуск бинарником
  Forgejo/Python, а не контейнерная сборка.
- Не создавались и не проверялись pull request-ы (`type=pulls`), поэтому
  доступ к PR-метаданным через `issue.read` отдельно не оценивался.
- Не выполнялись фаззинг HTML-парсера доски, YAML-бомбы/глубина вложенности
  сверх базовых запретов (anchor/alias/дубликаты), проверка таймаутов и
  `max_response_bytes` на больших ответах Forgejo, нагрузочное
  тестирование и проверка конкурентности вне гонки за последнего админа.
- Полный набор unit-тестов (`python3 -m unittest discover -s tests`) в
  рамках этого живого прогона не запускался; проверка была сфокусирована
  на HTTP-поведении реального Forgejo/FEA.
- Штатный `fj-user add` на живом Forgejo не проходит из-за findings №1;
  запись `forgejo_users` для стенда была создана в обход `verify_cookie`
  (см. раздел 1).