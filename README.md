# FEA — Forgejo Extended API

Статус: v0.2 — реализованы action/control API, web-UI FEA-пользователей,
управление токенами и пользователями Forgejo, а также проекты уровня
организации и уровня пользователя Forgejo (включая создание/изменение/удаление
проектов и управление их колонками).

> **Статус:** проект находится в рабочем состоянии и покрыт тестами
> (юнит/интеграционные тесты на mock Forgejo и FastAPI TestClient, а также
> e2e-набор для живого стенда, который пропускается при отсутствии стенда).
> Ожидается стабильная работа без неожиданного поведения.
>
> **Происхождение кода:** код преимущественно сгенерирован ИИ и не проходил
> полноценную проверку человеком — используйте с осторожностью и проверяйте
> перед применением в критичных сценариях.
>
> **Версия Forgejo:** **17.0.4** (см. `forgejo_version` в `config.yml` и
> `forgejoAPIVersion` в claims).
>
> **Важно:** FEA активно развивается. В будущем API, формат claims,
> поведение и внутренняя структура могут существенно измениться;
> обратная совместимость не гарантируется.

FEA — отдельный сервис-шлюз перед Forgejo, который даёт ИИ-агентам и автоматизации
ограниченный API-доступ к возможностям Forgejo, включая те, для которых в текущей
версии Forgejo нет официального REST API (например, добавление ишуя в проект/на доску).

Агент не получает cookie, пароль или персональный токен Forgejo. Агент получает
собственный токен FEA, у которого есть только явно выданные права на действия
и ресурсы. FEA от имени заранее настроенного аккаунта Forgejo (обычно отдельного
бот-аккаунта) ходит в Forgejo и возвращает агенту только разрешённые данные.

## Зачем это нужно

- В Forgejo токены доступа имеют крупные route-scope права: `write:issue` позволяет
  не только создать ишуй, но и редактировать/закрывать/удалять ишуи, менять лейблы
  и майлстоуны.
- В Forgejo 17.0.4 нет REST API для проектов/досок, поэтому добавить ишуй в проект
  можно только через веб-сессию и браузерный web-маршрут
  `POST .../{issues|pulls}/projects` (защита cross-origin — по заголовкам
  `Sec-Fetch-Site`/`Origin`, без `_csrf`-токена).
- Давать ИИ-агенту cookie пользователя нельзя: это полная сессия со всеми правами.
- Прозрачный reverse proxy с проверкой cookie решает только часть проблемы и легко
  обходится, если Forgejo доступен напрямую или если whitelist проверяет только URL.

FEA решает это как action-based шлюз: агент видит только собственные токены и
ограниченные действия, а не произвольные URL Forgejo и не cookie.

## Ключевые принципы

- **Deny by default**: без явного права на действие и явно разрешённого ресурса
  (`repos`/`projects`) действие запрещено.
- **Action-based API**: FEA предоставляет ограниченные действия, а не прозрачный
  прокси произвольных URL Forgejo.
- **Агент никогда не видит cookie/сессию Forgejo и внутренние данные web-адаптера.**
- **Официальный API Forgejo — в приоритете.** Веб-сессия используется только как
  адаптер для операций, которых нет в API.
- **Второй контур защиты — ACL Forgejo.** FEA работает от отдельного бот-аккаунта
  с минимальной ролью в организации/команде.
- **FEA не заменяет штатную авторизацию Forgejo для людей.**

## Краткий поток запроса

```text
Агент --(FEA-токен)--> FEA API --(проверка прав)--> Forgejo
                                              |-- официальный REST API (PAT пользователя Forgejo / глобальный)
                                              `-- web-сессия + cross-origin заголовки (только для gap-операций)
```

1. Агент отправляет запрос в FEA API с `Authorization: Bearer <FEA-токен>`.
2. FEA аутентифицирует токен: префикс, хэш секрета, срок действия, отзыв, rate limit.
3. FEA проверяет право на конкретное действие и ресурсы.
4. FEA выбирает привязанного пользователя Forgejo (upstream-аккаунт), его PAT для REST API и сессию для web-адаптера.
5. FEA выполняет операцию в Forgejo через официальный API или web-адаптер.
6. FEA преобразует ответ в собственный DTO и отдаёт только разрешённые поля.
7. FEA пишет запись в аудит-лог.

## Быстрый старт

Требуется Python 3.11+ (зависимости: FastAPI, uvicorn, httpx, PyYAML,
cryptography, argon2-cffi, PyJWT). Текущая реализация v0.2 написана на
Python/FastAPI + SQLite (см. `docs/decisions.md`, ADR-012); Go-бинарник из
ADR-006 остаётся альтернативой для последующей версии.

```bash
pip install -r requirements.txt

# ключ шифрования cookie (права 600)
python -m fea keygen --path ./cookie.key

cp config.example.yml config.yml
export FEA_CONFIG=./config.yml

# добавить пользователя Forgejo по cookie (cookie проверится через web-маршрут
# Forgejo GET /user/settings и дальше хранится только в зашифрованном виде;
# недоступно при forgejo_mode=api)
# Пример формата (подставьте значение cookie session своего аккаунта Forgejo):
#   session=3f9a2c7d1e8b4a60
# Можно вставлять как полный заголовок целиком (префикс Cookie: допускается):
python -m fea fj-user add --cookie "Cookie: session=3f9a2c7d1e8b4a60"

# выпустить action token под YAML claims
python -m fea token create --name agent-issues --owner agent-issues \
  --forgejo-user 1 --claims-file claims.example.yml

# запустить сервис; при первом запуске создастся первичный администратор FEA
# (логин admin, временный пароль печатается в stdout один раз — при входе его
# нужно сменить)
python -m fea serve

# web-UI: http://127.0.0.1:8088/   (Swagger UI: /api/v1/docs)
```

PAT Forgejo для REST API можно не задавать в `.env`: его можно вставить в
web-UI FEA у пользователя Forgejo или в редакторе action-токена (поле
`forgejo_pat` в control API). PAT проверяется запросом к Forgejo
`GET /api/v1/user`, хранится только в зашифрованном виде и не показывается
после сохранения; `forgejo_token`/`FEA_FORGEJO_TOKEN` остаётся fallback.

### Запуск в Docker

```bash
cp .env.example .env   # при необходимости поправьте FEA_FORGEJO_BASE_URL/TOKEN
docker compose up -d --build
docker compose logs -f fea   # временный пароль admin печатается один раз при старте
```

- Образ: `Dockerfile` (Python 3.12 slim, непривилегированный пользователь `fea`,
  healthcheck на `/api/v1/healthz`). Сборка получает теги `fea:<версия>`
  (сейчас `fea:0.2.9`) и `fea:latest`.
- Данные (`fea.db`) и ключ шифрования (`cookie.key`) лежат в `/data`
  (в `docker-compose.caddy.yml` — в volume `fea-data`; в `docker-compose.yml`
  можно раскомментировать отдельный volume `fea-data`). Если `FEA_ENCRYPTION_KEY`
  не задан, ключ генерируется один раз при первом старте.
- По умолчанию порт публикуется только на `127.0.0.1:8088` (для reverse proxy
  Caddy/nginx). Изменить: `FEA_BIND_ADDR=0.0.0.0 FEA_PORT=8088`.
- `FEA_FORGEJO_BASE_URL` по умолчанию — `http://host.docker.internal:3000`
  (Forgejo на хосте); если Forgejo в Docker-сети, укажите его имя/адрес.
  Это базовый URL Forgejo **без** `/api/v1` (суффикс `/api/v1` отбрасывается
  с предупреждением); префикс развёртывания сохраняется, например
  `https://host/dev/forgejo`. При ошибках апстрима FEA пишет в лог URL,
  статус и `token_configured` (без секрета PAT).
- Корневой URL-префикс: `FEA_ROOT_PATH=/fea` (по умолчанию пусто — корень
  домена). Работает и для web-UI/OpenAPI, и для action/control API; в Caddy
  то же значение маршрутизирует только `/fea` (см. `Caddyfile`).
- CLI-команды в контейнере: `docker compose exec fea fj-user list`,
  `docker compose exec fea token list` и т.д.

Пример с Caddy (автоматический HTTPS, порты 80/443):

```bash
# в .env: FEA_DOMAIN=fea.example.com
docker compose -f docker-compose.caddy.yml up -d --build
```

Caddy проксирует `https://$FEA_DOMAIN` (или `https://$FEA_DOMAIN$FEA_ROOT_PATH/`,
если задан `FEA_ROOT_PATH`, например `/fea`) на `fea:8088`, сертификаты
хранятся в volume `caddy-data`; `FEA_COOKIE_SECURE` по умолчанию `true`. Для
локальной проверки можно указать `FEA_DOMAIN=localhost` (Caddy выпустит
внутренний сертификат).

Управлять FEA можно через web-UI или control API: JWT FEA-пользователя,
`Authorization: Bearer fea_ctl_...` (control token привязан к FEA-пользователю)
или cookie-сессию с заголовком `X-FEA-CSRF`. Action-токен в control API не
принимается, control-токен — в action API.

Пример работы с API:

```bash
export FEA_TOKEN=fea_act_1_...

# создать ишуй
curl -sS -X POST http://127.0.0.1:8088/api/v1/repos/Acme/app/issues \
  -H "Authorization: Bearer $FEA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title":"Заголовок","body":"Описание"}'

# привязать ишуй к проекту организации (по умолчанию — в колонку проекта по умолчанию)
curl -sS -X POST http://127.0.0.1:8088/api/v1/orgs/Acme/projects/1/issues \
  -H "Authorization: Bearer $FEA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo":"app","issue_index":1}'

# удалить ишуй из проекта
curl -sS -X DELETE "http://127.0.0.1:8088/api/v1/orgs/Acme/projects/1/issues/1?repo=app" \
  -H "Authorization: Bearer $FEA_TOKEN"

# создать проект (id определяется по списку проектов Forgejo)
curl -sS -X POST http://127.0.0.1:8088/api/v1/orgs/Acme/projects \
  -H "Authorization: Bearer $FEA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title":"Agent board","template_type":"basic_kanban"}'

# создать колонку и переставить колонки (полный порядок)
curl -sS -X POST http://127.0.0.1:8088/api/v1/orgs/Acme/projects/1/columns \
  -H "Authorization: Bearer $FEA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title":"Review","color":"#c320f6"}'
curl -sS -X POST http://127.0.0.1:8088/api/v1/orgs/Acme/projects/1/columns/move \
  -H "Authorization: Bearer $FEA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"column_ids":[2,1]}'
```

OpenAPI: сгенерированная схема сохранена в репозитории —
[`docs/openapi.json`](docs/openapi.json), обновляется командой
`python -m fea openapi --output docs/openapi.json` и отдаётся по
`GET /api/v1/openapi.json` (Swagger UI — `/api/v1/docs`, корень `/` отдаёт
web-UI). Схема содержит auth/control API, action API, проекты организации и
пользователя, схемы запросов/ответов, единый формат ошибок и security-схемы
`ActionToken`, `ControlToken`, `FeaJWT`, `CookieSession`. Полный список ручек и
DTO — в `docs/api.md`, статус и ограничения — ниже.

Проекты уровня пользователя доступны по `/api/v1/users/{username}/projects...`
(через браузерные маршруты Forgejo `/{username}/-/projects`), org-эндпоинты
`/api/v1/orgs/{org}/projects...` сохранены.

## Потребление памяти

Замеры реализации v0.2 (Python/FastAPI + uvicorn, SQLite, один процесс на
Linux):

- сразу после запуска (idle): **~80 МБ RSS** (приватная память `RssAnon` ~54 МБ);
- пик при старте: **~134 МБ** (`VmHWM`);
- после серии запросов к API/UI: **~85–87 МБ RSS**;
- виртуальная память (`VSZ`): ~270 МБ — это адресное пространство, физически
  не занято.

Web-UI не создаёт отдельного серверного процесса: `index.html`, `app.js` и
`app.css` (~92 КБ на диске) отдаёт то же FastAPI-приложение. Поэтому
приведённые цифры — это суммарное потребление API, control API и серверной
части web-UI; память браузера на стороне клиента не учитывается. Значения
ориентировочные и зависят от версии Python/зависимостей и нагрузки; для
небольшого VDS достаточно закладывать ~128–256 МБ с запасом.

## Документация

- [docs/vision.md](docs/vision.md) — виденье продукта: нейминг, web-UI, YAML прав, доступ в FEA.
- [docs/screenshots/](docs/screenshots/) — скриншоты web-UI FEA.
- [docs/architecture.md](docs/architecture.md) — архитектура, компоненты, поток запроса, деплой.
- [docs/permissions.md](docs/permissions.md) — FEA-токены, права, бот-аккаунт, жизненный цикл.
- [docs/claims.md](docs/claims.md) — подробный разбор каждого claim: значения `r`/`w`/`rw`/`x`, эндпоинты, ресурсы, примеры и FAQ.
- [docs/api.md](docs/api.md) — API FEA, ошибки, эндпоинты, фильтрация ответов.
- [docs/security.md](docs/security.md) — модель угроз, cookie/cross-origin защита, аудит, тесты.
- [docs/forgejo-notes.md](docs/forgejo-notes.md) — ограничения Forgejo и статус Project API.
- [docs/forgejo-browser-api.md](docs/forgejo-browser-api.md) — полный каталог браузерных маршрутов Forgejo 17.0.4 (CSV/JSON), механика web-запросов и gap-анализ.
- [docs/decisions.md](docs/decisions.md) — принятые архитектурные решения.
- [docs/findings.md](docs/findings.md) — журнал найденных и исправленных проблем.
- [docs/known-issues.md](docs/known-issues.md) — открытые проблемы, обнаруженные на живом стенде.

## Статус

Текущая версия: **v0.2**. Реализовано:

- action/control-токены `fea_act_*`/`fea_ctl_*` (SHA-256 секрета, срок,
  отзыв, перевыпуск, безвозвратное удаление, rate limit) и разделение
  плоскостей action/control API;
- FEA-пользователи (`feaUser`): argon2id-пароли, роли `admin`/`user`,
  первичный администратор с одноразовым временным паролем, JWT + HttpOnly
  cookie `fea_session` (скользящая сессия 7 дней), серверный реестр сессий
  `fea_sessions` (продление при refresh/активности, отзыв при logout, смене
  пароля/роли, disable), CSRF `X-FEA-CSRF`, rate limit входа и control API;
- web-UI без сборщика: главный экран пользователей Forgejo с action-токенами,
  добавление/обновление cookie, задание/замена/очистка PAT Forgejo (в модалке
  пользователя Forgejo и в редакторе action-токена; секрет не показывается,
  статус «PAT задан/не задан»), редактор токена с тумблерами `r`/`w`,
  сводкой выдачи прав и YAML-редактором с двусторонней синхронизацией,
  пользователи FEA, аудит; версия FEA выводится в логах запуска и в верхней
  панели web-UI после входа; скриншоты — в [`docs/screenshots/`](docs/screenshots/);
- control API: FEA-пользователи, пользователи Forgejo (cookie и PAT), токены,
  валидация YAML claims, аудит;
- PAT Forgejo хранится в `forgejo_users` в AES-GCM (отдельный AAD
  `fea-forgejo-pat-v1`), проверяется через `GET /api/v1/user` со сверкой
  логина; каждый REST-запрос action-токена берёт PAT привязанного
  пользователя Forgejo, при отсутствии — fallback `forgejo_token`;
- claims YAML с валидацией (`.NET`-даты, `r`/`w`/`rw`/`x`, нормализация по
  категориям действий read-only/write-only, запрет неизвестных claims,
  дубликатов, якорей/алиасов; `repos`/`projects` — явные allowlist'ы с
  обязательным `owner/` в шаблоне; пустой список запрещает все ресурсы);
- Forgejo API-адаптер (ишуи, комментарии, лейблы; PAT пользователя Forgejo
  или глобальный fallback) и web-адаптер для проектов уровня организации и
  уровня пользователя Forgejo 17.0.4 (список, доска, создание/изменение/
  удаление проекта, создание/изменение/удаление/перемещение/назначение
  колонки по умолчанию, добавление/удаление/перемещение ишуев); режимы
  `forgejo_mode` (`api`/`web`/`hybrid`); карточки проектов фильтруются по
  allowlist `repos`;
- DTO allowlist, единый формат ошибок, аудит без секретов, лимит тела по
  фактически прочитанным байтам (включая chunked), нормализация пути;
- OpenAPI: артефакт `docs/openapi.json` в репозитории + `/api/v1/openapi.json`
  и Swagger UI `/api/v1/docs`;
- CLI: `keygen`, `serve`, `openapi`, `fj-user ...`, `fea-user ...`,
  `token ...`, `audit list`.

Ограничения v0.2:

- rate limit хранится в памяти процесса и считается по `request.client.host`;
  доверенных reverse-proxy и `X-Forwarded-For` нет;
- отдельного idempotency-key для POST нет (идемпотентны проектные
  добавление/удаление, отзыв токена и logout);
- HTML-доска и формы проекта/колонок Forgejo парсятся ограниченным набором
  правил под 17.0.4; создание проекта не возвращает id в ответе Forgejo,
  поэтому FEA находит созданный проект сравнением списка проектов до/после;
- изменение порядка колонок требует передать полный список `column_ids`
  (все колонки проекта ровно один раз);
- web-UI статический, без сборщика и отдельного сервера;
- JWT/cookie, выданные до появления `fea_sessions`, отклоняются — нужен
  повторный вход.

Не реализовано (следующие шаги): несколько upstream-аккаунтов, официальный
Project API (после обновления Forgejo), метрики/расширенный healthcheck,
idempotency-key, конфигурация доверенных reverse-proxy, поддержка Gitea,
упаковка в один Go-бинарник, PostgreSQL.

Тесты (mock Forgejo + FastAPI TestClient):

```bash
python3 -m unittest discover -s tests -v
```

### Live E2E-тесты

`tests/test_e2e_live.py` пропускаются без стенда. Полный прогон против
поднятых Forgejo 17.0.4 и FEA:

```bash
FEA_E2E_ENV_FILE=/path/to/e2e.env \
  python3 -m unittest discover -s tests -v
```

Без `FEA_E2E_ENV_FILE` можно экспортировать переменные из `e2e.env`; без
`FEA_BASE_URL` live-классы пропускаются. Изолированные проверки rate limit и
`forgejo_mode` по умолчанию запускаются при наличии `FEA_CONFIG` и
`FEA_TOKENS_FILE` (отключаются `FEA_E2E_ISOLATED=0`).
