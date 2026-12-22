# Архитектура FEA

## Компоненты

- **FEA API** — HTTPS-сервис с собственными токенами агентов.
- **Модуль аутентификации** — проверка FEA-токена, срока действия, отзыва, rate limit.
- **Модуль авторизации** — проверка action-based прав на конкретные ресурсы.
- **Модуль действий** — описание разрешённых операций и их валидация.
- **Forgejo-адаптер**:
  - **API-адаптер** — запросы через официальный REST API Forgejo с PAT привязанного пользователя Forgejo (fallback — глобальный `forgejo_token`/`FEA_FORGEJO_TOKEN`);
  - **Web-адаптер** — запросы через веб-сессию Forgejo для операций, которых нет в API.
- **Web-UI FEA** — управление пользователями Forgejo, токенами и claims;
  работает через `/api/v1`, публикует OpenAPI.
- **Модуль FEA-пользователей** — JWT-аутентификация, роли `admin`/`user`,
  первичный администратор, регистрация администратором.
- **Хранилище FEA** — SQLite в WAL-режиме: FEA-пользователи, пользователи
  Forgejo, токены, аудит; PostgreSQL — возможное расширение в будущем.
- **Административный CLI** — выпуск/отзыв токенов, импорт cookie
  пользователя Forgejo, bootstrap, диагностика. (PAT можно задать через
  web-UI/control API, без пересоздания контейнера.)

## Схема

```text
+--------+      FEA-токен       +---------------------+      PAT/сессия      +---------+
| Агент  | -------------------> |        FEA          | -------------------> | Forgejo |
+--------+                      |  auth + authz + DTO |                      +---------+
                                |  audit + rate limit |
                                +---------------------+
                                           |
                                           v
                                  SQLite (WAL)
                                  tokens, sessions, audit
```

## Поток запроса

1. Агент отправляет запрос в FEA API с заголовком
   `Authorization: Bearer <action token>`. Web-UI использует JWT
   FEA-пользователя, автоматизация управления — `control token`.
2. FEA аутентифицирует токен:
   - определяет плоскость по префиксу (`fea_act_`/`fea_ctl_`) и не пускает
     токен в чужой API;
   - находит запись по `token_id`/префиксу;
   - сравнивает хэш секрета в constant-time;
   - проверяет статус (active/revoked), срок действия, rate limit;
   - для JWT/cookie дополнительно проверяет наличие и активность сессии в
     `fea_sessions` (отзыв, ротация, срок).
3. FEA проверяет право на действие и ресурсы:
   - репозиторий;
   - организация;
   - проект;
   - колонка;
   - ишуй.
4. FEA выбирает привязанного пользователя Forgejo (upstream-аккаунт), его
   зашифрованный PAT/сессию (для REST API — PAT пользователя, иначе
   fallback на глобальный токен).
5. FEA выполняет операцию в Forgejo:
   - через официальный API с `Authorization: token <PAT пользователя>`, если
     операция поддерживается;
   - через web-адаптер с Cookie Jar и same-origin заголовками
     (`Sec-Fetch-Site: same-origin` или совпадающий `Origin`), если операции
     нет в API.
6. FEA преобразует ответ Forgejo в собственный DTO и отдаёт только разрешённые поля.
7. FEA пишет запись в аудит-лог и возвращает ответ агенту.

Лимит тела проверяется по фактически прочитанным байтам (`request.stream()`,
включая chunked без `Content-Length`) до вызова обработчика: при превышении
сразу возвращается `413`, тело целиком не читается. Rate limit ведётся в
памяти процесса: login — по IP+username и IP, control API — по IP и
пользователю/токену, action API — по токену и IP; `X-Forwarded-For` не
доверяется. При превышении — `429` с `Retry-After`.

## API-адаптер

Предпочтительный путь. Использует официальный REST API Forgejo и PAT
пользователя Forgejo, привязанного к action-токену (`ctx.forgejo_user_id`).
PAT хранится в `forgejo_users.pat_ciphertext` в AES-GCM с отдельным AAD
`fea-forgejo-pat-v1`, задаётся через web-UI/control API
(`POST/DELETE /api/v1/forgejo-users/{id}/pat` или `forgejo_pat` в
создании/обновлении action-токена) и проверяется через Forgejo
`GET /api/v1/user` (логин должен совпадать с `forgejo_users.username`).
Если у пользователя Forgejo PAT нет, используется глобальный
`forgejo_token`/`FEA_FORGEJO_TOKEN` (обратная совместимость для CLI/стендов).
Диагностика пишет только `token_configured` (bool), без значения PAT.

Плюсы:
- стабильный контракт;
- нормальные коды ошибок;
- не нужно парсить HTML и поддерживать браузерную сессию;
- проще тестировать.

Минусы:
- покрытие API неполное (в частности, проекты в Forgejo 17.0.4).

## Режимы `forgejo_mode`

- `hybrid` (по умолчанию) — доступны REST API и web-адаптер (проекты,
  cookie-операции).
- `api` — web-адаптер не создаётся; проектные маршруты и cookie-операции
  (`POST /api/v1/forgejo-users`, `.../cookie`, `.../check`, CLI `fj-user
  add/check`) отключены; REST API ишуев/комментариев/лейблов работает.
- `web` — REST-маршруты `/api/v1/repos/...` удалены; проектные операции
  работают через web-адаптер, внутренний ID ишуя берётся через web
  `GET /{owner}/{repo}/issues/{index}/info`; PAT не используется, т.к.
  REST-адаптер отключён.

## Web-адаптер

Используется только для операций, отсутствующих в API.

Требования:
- cookie сессии хранится в зашифрованном виде (AES-GCM/secretbox, ключ отдельно);
- FEA хранит Cookie Jar и при необходимости обновляет его из `Set-Cookie`;
- FEA отправляет сохранённую cookie сессии и для небезопасных методов
  (`POST`/`PUT`/`DELETE`/`PATCH`) заголовок `Sec-Fetch-Site: same-origin`
  (либо `Origin`, совпадающий с базовым URL Forgejo); `_csrf`-токена в
  Forgejo 17.0.4 нет, Forgejo использует Go `http.CrossOriginProtection`;
- cookie и заголовки/данные web-сессии никогда не возвращаются агенту и не
  пишутся в логи;
- маршруты web-адаптера жёстко зашиты в коде: метод + конкретный путь Forgejo +
  ожидаемые поля формы; произвольный путь от агента не принимается;
- FEA валидирует параметры формы (`project_id`, `column_id`, `issue_ids`, repo и т.п.)
  по правам токена;
- если Forgejo вернул 401/403/редирект на логин, сессия помечается истёкшей,
  FEA возвращает `503 upstream_session_expired` и пишет алерт; тихий вход под
  другим аккаунтом запрещён.

Каталог допустимых web-маршрутов, форматов тел и механика запросов:
[`forgejo-browser-api.md`](forgejo-browser-api.md).

После появления нужного API в Forgejo web-адаптер для этой операции отключается.

## Изоляция upstream

- Базовый URL Forgejo берётся только из конфига, не из запроса клиента.
- Никаких произвольных `Host`/URL/HTTP-методов от клиента.
- Forgejo доступен FEA по localhost/unix-socket или защищённой сети.
- Таймауты connect/read/write, лимит размера тела запроса и ответа.
- POST не повторяется автоматически при неоднозначной ошибке.
- Для GET допустим ограниченный retry.

## Хранилище

Минимальные таблицы:

```text
fea_users
  id, username, password_hash, role, status, must_change_password,
  created_at, updated_at, last_login_at

fea_sessions                     # серверный реестр JWT-сессий (jti)
  jti, user_id, created_at, expires_at, revoked_at

forgejo_users
  id, base_url, username, session_ciphertext,
  pat_ciphertext, pat_checked_at,
  status, expires_at, created_at, updated_at

tokens
  id, kind, name, description, token_prefix, token_hash, claims_yaml,
  owner, owner_user_id, forgejo_user_id,
  created_at, expires_at, revoked_at, last_used_at

audit_log
  id, ts, token_id, actor_id, action, resource, method, path, outcome,
  status, error_code, latency_ms, ip
```

`kind` — `action` или `control`; `owner` — строковая метка владельца,
`owner_user_id` — ссылка на `fea_users.id` (token owner); `forgejo_user_id` —
только для action token. `claims_yaml` — канонический разрежённый YAML
(см. [`vision.md`](vision.md)).

Отдельное поле для CSRF-токена не требуется: в Forgejo 17.0.4 CSRF-токен не
используется (см. [`forgejo-browser-api.md`](forgejo-browser-api.md), §3.2).

Для 2 ГБ VDS используется SQLite в WAL-режиме. PostgreSQL — возможное
расширение в будущем (в текущей реализации не поддерживается).
Ключ шифрования cookie и PAT хранится вне БД (env/secret file с правами
`600`); для cookie и PAT используются разные AAD (`fea-forgejo-cookie-v1` и
`fea-forgejo-pat-v1`), поэтому шифротексты не взаимозаменяемы.

## Конфигурация

Пример параметров (значения-заглушки):

```yaml
listen_addr: 127.0.0.1:8088
forgejo_base_url: http://127.0.0.1:3000
forgejo_mode: hybrid        # api | web | hybrid
db_path: /var/lib/fea/fea.db
encryption_key_file: /etc/fea/cookie.key
max_body_bytes: 1048576
default_rate_limit: 60/min
login_rate_limit: 10/min       # на IP+username
login_ip_rate_limit: 30/min    # на IP
audit_log: /var/log/fea/audit.log
```

## Деплой на VDS 2 ГБ

Текущая реализация v0.2 — Python/FastAPI + uvicorn + SQLite, один процесс:
по замерам занимает **~80 МБ RSS в idle**, **~134 МБ пик при старте** и
**~85–87 МБ после запросов**; web-UI отдаётся тем же процессом, отдельного
сервера статики/Node нет. Для размещения достаточно закладывать ~128–256 МБ
RAM с запасом. Go-сервис (один бинарник, десятки МБ RAM) остаётся
альтернативой для последующей версии (ADR-006, ADR-012).

```text
Caddy/nginx (443)
  ├── /fea/*  -> FEA 127.0.0.1:8088
  └── /       -> Forgejo 127.0.0.1:3000
```

- Forgejo слушает localhost/unix-socket.
- FEA и Forgejo запускаются под разными системными пользователями.
- Наружу публикуется только HTTPS-вход.
- Бэкап БД FEA и ключа шифрования — раздельно.
- FEA не должен иметь прав на файлы репозиториев Forgejo.
