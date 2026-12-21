# Статус реализации FEA

Обновлено: 2026-12-21. Текущая версия: **v0.1**.

Обозначения: ✅ — реализовано и покрыто тестами, 🚧 — частично / ограничение
текущей версии, ⏳ — запланировано, ❌ — вне рамок.

## v0.1 — что уже реализовано

### Токены и права

| Возможность | Статус | Где |
| --- | --- | --- |
| Action-токены `fea_act_<id>_<secret>` | ✅ | `fea/crypto.py`, `fea/db.py`, `fea/auth.py` |
| Хранение только SHA-256 секрета, constant-time сравнение | ✅ | `fea/crypto.py`, `fea/auth.py` |
| Срок действия, отзыв, перевыпуск секрета | ✅ | `fea/db.py`, `fea/cli.py` |
| Control-токены `fea_ctl_*` (выпуск и хранение) | 🚧 | выпускаются CLI, но control API и web-UI ещё нет; в action API не допускаются |
| Claims YAML: `.NET`-даты, `r`/`w`/`rw`/`x` | ✅ | `fea/claims.py` |
| Запрет неизвестных claims, дубликатов, якорей и алиасов | ✅ | `fea/claims.py` |
| Ограничения `repos` и `projects` (scope, fnmatch) | ✅ | `fea/claims.py`, `fea/authz.py` |
| Deny-by-default проверка прав на действие | ✅ | `fea/authz.py` |
| Rate limit по токену | ✅ | `fea/auth.py` |
| Квалифицированный нейминг (`fjUser`, `feaUser`, `owner`, `actToken`, `ctlToken`) | 🚧 | используется в коде/документации; сущности `feaUser` появятся с web-UI |

### Ишуи, комментарии, лейблы (официальный REST API Forgejo)

| Возможность | Статус | Эндпоинт |
| --- | --- | --- |
| Список ишуев с фильтрами и пагинацией | ✅ | `GET /api/v1/repos/{owner}/{repo}/issues` |
| Чтение ишуя | ✅ | `GET /api/v1/repos/{owner}/{repo}/issues/{index}` |
| Создание ишуя | ✅ | `POST /api/v1/repos/{owner}/{repo}/issues` |
| Обновление, закрытие и переоткрытие | ✅ | `PATCH /api/v1/repos/{owner}/{repo}/issues/{index}` |
| Удаление ишуя | ✅ | `DELETE /api/v1/repos/{owner}/{repo}/issues/{index}` |
| Список/создание/редактирование/удаление комментариев | ✅ | `.../issues/{index}/comments`, `.../comments/{id}` |
| Список лейблов репозитория | ✅ | `GET /api/v1/repos/{owner}/{repo}/labels` |
| Замена/добавление/снятие лейблов ишуя | ✅ | `PUT/POST/DELETE .../issues/{index}/labels...` |
| DTO allowlist (сырые поля Forgejo не отдаются) | ✅ | `fea/dto.py`, `fea/schemas.py` |

### Проекты и доски (web-адаптер для Forgejo 17.0.4)

| Возможность | Статус | Эндпоинт |
| --- | --- | --- |
| Список проектов организации (`open`/`closed`/`all`, фильтр по claims) | ✅ | `GET /api/v1/orgs/{org}/projects` |
| Доска проекта: колонки и карточки | ✅ | `GET /api/v1/orgs/{org}/projects/{project_id}` |
| Список ишуев проекта (фильтр по репозиторию) | ✅ | `GET /api/v1/orgs/{org}/projects/{project_id}/issues` |
| Добавление ишуя в проект (по внутреннему `id` из REST API) | ✅ | `POST /api/v1/orgs/{org}/projects/{project_id}/issues` |
| Добавление сразу в выбранную колонку (`column_id`) | ✅ | тот же эндпоинт + move |
| Перемещение между колонками | ✅ | `POST /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}/move` |
| Удаление из проекта (идемпотентно) | ✅ | `DELETE /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}?repo=...` |
| Проверка результата по HTML-доске (защита от «проглоченного» `200 {"ok":true}`) | ✅ | `fea/services/projects.py` |
| Шифрование cookie AES-GCM, Cookie Jar, `Sec-Fetch-Site`/`Origin` | ✅ | `fea/forgejo/web.py`, `fea/crypto.py` |
| Истёкшая сессия → `expired` + `503 UPSTREAM_SESSION_EXPIRED` | ✅ | `fea/forgejo/web.py` |
| Проекты уровня пользователя (не организации) | ⏳ | в v0.1 только `/{org}/-/projects` |
| Официальный Project API Forgejo | ⏳ | ждём релиз Forgejo с `read:project`/`write:project` |

### Сервис, безопасность, наблюдаемость

| Возможность | Статус | Где |
| --- | --- | --- |
| Единый формат ошибок `{"error": {"code", "message"}}` | ✅ | `fea/errors.py`, `fea/app.py` |
| Аудит каждого запроса без секретов | ✅ | `fea/app.py`, `fea/db.py` |
| Лимит тела запроса (`413`) | ✅ | `fea/app.py` (по `Content-Length`) |
| Нормализация/валидация пути, запрет `X-HTTP-Method-Override` и `Upgrade` | ✅ | `fea/app.py` |
| OpenAPI `/api/v1/openapi.json`, Swagger UI `/api/v1/docs` | ✅ | `fea/app.py` |
| Описания эндпоинтов, теги, схемы ответов и Bearer-аутентификация в OpenAPI | ✅ | `fea/app.py`, `fea/schemas.py` |
| SQLite в WAL-режиме (`forgejo_users`, `tokens`, `audit_log`) | ✅ | `fea/db.py` |
| CLI: `keygen`, `serve`, `fj-user add/list/check`, `token create/list/revoke/reissue`, `audit list` | ✅ | `fea/cli.py` |
| Тесты на mock-сервере Forgejo (API + HTML-доски) | ✅ | `tests/` |

### Ограничения v0.1

- Web-UI, FEA-пользователи (`feaUser`) и JWT-аутентификация не реализованы.
- Control API (`fea_ctl_*`) не реализован — токены только выпускаются CLI.
- Rate limit считается по action-токену, не по IP.
- Лимит тела проверяется по заголовку `Content-Length`.
- Проекты поддерживаются только на уровне организации.
- Один upstream-аккаунт Forgejo на action-токен.
- Отдельного idempotency-key для POST нет (идемпотентны только проектные
  добавление/удаление).

## v0.2 — запланировано

- [ ] Web-UI FEA и собственные FEA-пользователи: JWT, роли `admin`/`user`,
  первичный администратор, регистрация только администратором.
- [ ] Control API на `fea_ctl_*`: пользователи Forgejo, токены, claims,
  аудит.
- [ ] Редактор токена: тумблеры claims, сводка выдачи прав, YAML с
  двусторонней синхронизацией и серверной валидацией, клонирование токена.
- [ ] Список пользователей Forgejo с токенами, добавление/перепривязка cookie.
- [ ] Несколько upstream-аккаунтов Forgejo.
- [ ] Метрики (Prometheus) и расширенный healthcheck.
- [ ] Idempotency key для POST-запросов.
- [ ] Более гибкие правила пагинации и лимитов.
- [ ] Rate limit по IP в дополнение к лимиту по токену.
- [ ] Проекты уровня пользователя (если появятся в Forgejo 17.x).

## v0.3 — запланировано

- [ ] Переход проектных операций на официальный API Forgejo, когда выйдет
  релиз с Project API; отключение web-адаптера для этих операций.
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

# OpenAPI и Swagger UI (после `python -m fea serve`)
curl -sS http://127.0.0.1:8088/api/v1/openapi.json | python3 -m json.tool | head
# браузер: http://127.0.0.1:8088/api/v1/docs
```
