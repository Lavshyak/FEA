# Статус реализации FEA

Обновлено: 2026-12-21. Текущая версия: **v0.2**.

Обозначения: ✅ — реализовано и покрыто тестами, 🚧 — частично / ограничение
текущей версии, ⏳ — запланировано, ❌ — вне рамок.

## v0.2 — что уже реализовано

### Web-UI, FEA-пользователи и сессии

| Возможность | Статус | Где |
| --- | --- | --- |
| Web-UI без сборщика (`/`, `/static/*`): вход, смена пароля, токены, пользователи FEA, пользователи Forgejo, аудит | ✅ | `fea/static/`, `fea/app.py` |
| FEA-пользователи (`feaUser`): таблица `fea_users`, роли `admin`/`user`, статус `active`/`disabled` | ✅ | `fea/db.py`, `fea/services/control.py` |
| Пароли только как argon2id-хэш; политика длины и генерация временного пароля | ✅ | `fea/passwords.py` |
| Первичный администратор при первом запуске: пароль печатается один раз в stdout, в БД только хэш, обязательная смена при входе | ✅ | `fea/services/control.py`, `fea/app.py` |
| Регистрация пользователей администратором (самостоятельная регистрация отключена), сброс пароля, блокировка | ✅ | `POST/PATCH /api/v1/fea-users`, `POST .../reset-password` |
| JWT FEA-пользователя (HS256, short-lived), HttpOnly/SameSite=Lax cookie `fea_session`; серверный реестр сессий `fea_sessions` с проверкой отзыва | ✅ | `fea/jwt_auth.py`, `fea/auth.py`, `fea/db.py`, `fea/app.py` |
| `POST /api/v1/auth/login`, `GET /auth/session`, `POST /auth/refresh` (ротация с отзывом старой сессии), `POST /auth/logout` (отзыв сессии), `POST /auth/password` (отзыв всех сессий пользователя) | ✅ | `fea/app.py`, `fea/services/control.py`, `fea/db.py` |
| CSRF `X-FEA-CSRF` для изменяющих cookie-запросов, авто-refresh сессии в UI | ✅ | `fea/auth.py`, `fea/static/app.js` |
| Пока пароль не сменён — control API отвечает `403 PASSWORD_CHANGE_REQUIRED` | ✅ | `fea/auth.py` |
| Защита от потери последнего активного администратора; проверка и обновление атомарны (`BEGIN IMMEDIATE`) | ✅ | `fea/services/control.py`, `fea/db.py` |

### Control API

| Возможность | Статус | Эндпоинт |
| --- | --- | --- |
| Список/создание/изменение/сброс пароля FEA-пользователей | ✅ | `/api/v1/fea-users...` |
| Список/чтение/добавление по cookie/обновление cookie/проверка сессии пользователей Forgejo (доступно всем FEA-пользователям); проверка cookie через web `GET /user/settings`; в `forgejo_mode=api` cookie-операции отключены | ✅ | `/api/v1/forgejo-users...`, `fea/forgejo/web.py` |
| Action- и control-токены: список, создание (action — любой FEA-пользователь, control — только `admin`), изменение, перевыпуск (в т.ч. отозванного и с `ttl_minutes` = `now + X`), обратимый отзыв, безвозвратное удаление | ✅ | `/api/v1/tokens...` |
| Серверная валидация YAML claims с номерами строк, канонизация (`x` опускается) | ✅ | `POST /api/v1/tokens/validate` |
| Секрет токена и временный пароль показываются один раз; `token_hash`/cookie/ciphertext не попадают в DTO и аудит | ✅ | `fea/services/control.py`, `fea/dto.py` |
| Роль `user` добавляет/обновляет пользователей Forgejo, создаёт action-токены и видит/меняет только свои токены (имя/описание, перевыпуск, отзыв, удаление); control-токены создаёт только `admin`, claims и привязка к Forgejo у существующего токена — только `admin` | ✅ | `fea/services/control.py`, `fea/static/app.js` |
| Аудит без секретов, endpoint только для `admin` | ✅ | `GET /api/v1/audit` |
| Разделение плоскостей: action token не принимается в control API, control token — в action API | ✅ | `fea/auth.py` |

### Токены, права и action API

| Возможность | Статус | Где |
| --- | --- | --- |
| Action-токены `fea_act_<id>_<secret>`, SHA-256 секрета, constant-time сравнение, срок, отзыв, перевыпуск | ✅ | `fea/crypto.py`, `fea/db.py`, `fea/auth.py` |
| Control-токены `fea_ctl_<id>_<secret>`, привязаны к FEA-пользователю (`owner_id`/`owner_user_id`) | ✅ | `fea/services/control.py`, `fea/auth.py` |
| Claims YAML: `.NET`-даты, `r`/`w`/`rw`/`x`, запрет неизвестных claims/дубликатов/якорей/алиасов | ✅ | `fea/claims.py` |
| Allowlist-ресурсы `repos` и `projects` (scope, fnmatch): пустой список = запрет всех ресурсов, deny-by-default; шаблоны без `/` отклоняются с `400`, матчинг только `owner/name` / `owner/id` / `owner/title` | ✅ | `fea/claims.py`, `fea/authz.py` |
| Rate limit: login по IP+username и IP, action API по токену и IP, control API по IP и пользователю/токену (`429` + `Retry-After`, `X-Forwarded-For` не доверяется); единый формат ошибок, лимит тела по фактически прочитанным байтам (включая chunked), нормализация пути | ✅ | `fea/auth.py`, `fea/app.py`, `fea/config.py` |
| Ишуи, комментарии, лейблы через официальный REST API Forgejo + DTO allowlist | ✅ | `fea/services/issues.py`, `fea/dto.py` |

### Проекты и доски (web-адаптер для Forgejo 17.0.4)

| Возможность | Статус | Эндпоинт |
| --- | --- | --- |
| Проекты организации: список, доска, ишуи, добавление, перемещение, удаление | ✅ | `/api/v1/orgs/{org}/projects...` |
| Проекты уровня пользователя Forgejo: список, доска, ишуи, добавление, перемещение, удаление | ✅ | `/api/v1/users/{username}/projects...` |
| Web-маршруты Forgejo `/{owner}/-/projects`, `/{owner}/-/projects/{id}`, `POST /{owner}/{repo}/issues/projects`; внутренний ID ишуя в `web`-режиме — через `/{owner}/{repo}/issues/{index}/info` | ✅ | `fea/services/projects.py`, `fea/forgejo/web.py` |
| Проверка результата повторным чтением HTML-доски (защита от «проглоченного» `200 {"ok":true}`); парсер списка проектов игнорирует ссылку `Edit`; карточки доски/списка фильтруются по allowlist `repos` | ✅ | `fea/services/projects.py`, `fea/forgejo/parse.py` |
| Режимы `forgejo_mode`: `hybrid` (API+web), `api` (web-адаптер, проекты и cookie-операции отключены), `web` (только web-адаптер, `/api/v1/repos/...` отключён) | ✅ | `fea/app.py`, `fea/config.py`, `fea/services/projects.py`, `fea/forgejo/` |
| Шифрование cookie AES-GCM, Cookie Jar, `Sec-Fetch-Site: same-origin`/`Origin`, `expired` + `503 UPSTREAM_SESSION_EXPIRED` | ✅ | `fea/forgejo/web.py`, `fea/crypto.py` |
| Официальный Project API Forgejo | ⏳ | ждём релиз Forgejo с `read:project`/`write:project` |

### OpenAPI, CLI и проверка

| Возможность | Статус | Где |
| --- | --- | --- |
| Сгенерированный OpenAPI лежит в репозитории: `docs/openapi.json` | ✅ | `fea/openapi.py`, `docs/openapi.json` |
| Генерация/обновление схемы: `python -m fea openapi --output docs/openapi.json` | ✅ | `fea/cli.py` |
| `/api/v1/openapi.json` и Swagger UI `/api/v1/docs`; схема содержит auth, control API, action API и user-level проекты | ✅ | `fea/app.py` |
| Web-UI редактор токена: тумблеры `r`/`w`, сводка выдачи прав, YAML с номерами строк и двусторонней синхронизацией, блокировка сохранения при ошибке | ✅ | `fea/static/index.html`, `fea/static/app.js` |
| CLI: `keygen`, `serve`, `openapi`, `fj-user ...`, `fea-user ...`, `token ...`, `audit list` | ✅ | `fea/cli.py` |
| Тесты (mock Forgejo 17.0.4 + FastAPI TestClient) | ✅ | `tests/` |

### Ограничения v0.2

- Rate limit хранится в памяти процесса (сбрасывается рестартом FEA) и
  считается по `request.client.host`; доверенных reverse-proxy с
  `X-Forwarded-For` пока нет.
- Отдельного idempotency-key для POST нет (идемпотентны только проектные
  добавление/удаление и отзыв токена).
- HTML-доска Forgejo парсится ограниченным набором правил под 17.0.4.
- Web-UI не требует сборщика и собирается из статических файлов.
- После внедрения серверного реестра сессий старые JWT/cookie (выданные до
  обновления) отклоняются — требуется повторный вход.

## v0.3 — запланировано

- [ ] Переход проектных операций на официальный API Forgejo, когда выйдет
  релиз с Project API; отключение web-адаптера для этих операций.
- [ ] Метрики (Prometheus) и расширенный healthcheck.
- [ ] Idempotency key для POST-запросов.
- [ ] Конфигурация доверенных reverse-proxy для учёта `X-Forwarded-For` (сейчас заголовок игнорируется).
- [ ] Возможная поддержка Gitea как второго upstream.
- [ ] Упаковка в один Go-бинарник (ADR-006) при необходимости.

## Вне рамок

- замена аутентификации/ACL Forgejo для людей;
- произвольный reverse proxy всех запросов Forgejo;
- push кода, создание PR, управление настройками репозитория;
- хранение паролей пользователей Forgejo (только cookie/PAT upstream-аккаунта);
- сложная система ролей и групп внутри FEA (на старте — `admin`/`user` и
  claims токенов).

## Как проверить

```bash
python3 -m unittest discover -s tests -v

# перегенерировать OpenAPI-артефакт в репозитории
python3 -m fea openapi --output docs/openapi.json

# запустить сервис и открыть web-UI / Swagger UI
python3 -m fea serve
# http://127.0.0.1:8088/                — web-UI FEA
# http://127.0.0.1:8088/api/v1/docs     — Swagger UI
```
