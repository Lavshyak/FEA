# FEA — Forgejo Extended API

Статус: v0.1 — реализовано управление ишуями, комментариями, лейблами и
привязка ишуев к проектам через ограниченный FEA-токен.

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

- **Deny by default**: без явного права действие запрещено.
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
                                              |-- официальный REST API (PAT бота)
                                              `-- web-сессия + cross-origin заголовки (только для gap-операций)
```

1. Агент отправляет запрос в FEA API с `Authorization: Bearer <FEA-токен>`.
2. FEA аутентифицирует токен: префикс, хэш секрета, срок действия, отзыв, rate limit.
3. FEA проверяет право на конкретное действие и ресурсы.
4. FEA выбирает привязанного пользователя Forgejo (upstream-аккаунт) и сессию.
5. FEA выполняет операцию в Forgejo через официальный API или web-адаптер.
6. FEA преобразует ответ в собственный DTO и отдаёт только разрешённые поля.
7. FEA пишет запись в аудит-лог.

## Быстрый старт

Требуется Python 3.11+ (зависимости: FastAPI, uvicorn, httpx, PyYAML,
cryptography). Текущая реализация v0.1 написана на Python/FastAPI + SQLite
(см. `docs/decisions.md`, ADR-012); Go-бинарник из ADR-006 остаётся
альтернативой для последующей версии.

```bash
pip install -r requirements.txt

# ключ шифрования cookie (права 600)
python -m fea keygen --path ./cookie.key

cp config.example.yml config.yml
export FEA_CONFIG=./config.yml

# добавить пользователя Forgejo по cookie (cookie проверится через /api/v1/user
# и дальше хранится только в зашифрованном виде)
python -m fea fj-user add --cookie "session=..."

# выпустить action token под YAML claims
python -m fea token create --name agent-issues --owner agent-issues \
  --forgejo-user 1 --claims-file claims.example.yml

# запустить сервис
python -m fea serve
```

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
```

OpenAPI: `GET /api/v1/openapi.json` (Swagger UI — `/api/v1/docs`, корень `/`
редиректит на неё). Схема содержит описание сервиса, теги по группам,
описания эндпоинтов и параметров, схемы запросов/ответов, единый формат
ошибок и Bearer-аутентификацию (`ActionToken`). Полный список ручек и DTO —
в `docs/api.md`, чек-лист реализованного и запланированного — в
`docs/status.md`.

## Документация

- [docs/vision.md](docs/vision.md) — виденье продукта: нейминг, web-UI, YAML прав, доступ в FEA.
- [docs/architecture.md](docs/architecture.md) — архитектура, компоненты, поток запроса, деплой.
- [docs/permissions.md](docs/permissions.md) — FEA-токены, права, бот-аккаунт, жизненный цикл.
- [docs/status.md](docs/status.md) — что реализовано в v0.1, ограничения и план (v0.2/v0.3).
- [docs/api.md](docs/api.md) — API FEA, ошибки, эндпоинты, фильтрация ответов.
- [docs/security.md](docs/security.md) — модель угроз, cookie/cross-origin защита, аудит, тесты.
- [docs/forgejo-notes.md](docs/forgejo-notes.md) — ограничения Forgejo и статус Project API.
- [docs/forgejo-browser-api.md](docs/forgejo-browser-api.md) — полный каталог браузерных маршрутов Forgejo 17.0.4 (CSV/JSON), механика web-запросов и gap-анализ.
- [docs/decisions.md](docs/decisions.md) — принятые архитектурные решения.
- [docs/roadmap.md](docs/roadmap.md) — рамки первой версии и дальнейшие шаги.
- [forgejo_extended_api.txt](forgejo_extended_api.txt) — исходная краткая формулировка.

## Статус

Подробный список реализованного и запланированного: [docs/status.md](docs/status.md).

Реализовано в v0.1:

- action tokens `fea_act_<id>_<secret>` (SHA-256 в БД, constant-time
  сравнение, срок действия, отзыв, перевыпуск, rate limit);
- claims YAML с валидацией (`.NET`-даты, `r`/`w`/`rw`/`x`, запрет
  неизвестных claims/дубликатов/якорей/алиасов, опциональные ограничения
  `repos` и `projects`);
- Forgejo API-адаптер: ишуи (список/чтение/создание/обновление/закрытие/
  удаление), комментарии, лейблы;
- web-адаптер для проектов Forgejo 17.0.4 (шифрованная cookie, Cookie Jar,
  `Sec-Fetch-Site: same-origin`/`Origin`, проверка результата по HTML-доске):
  список проектов/доска, ишуи проекта, добавление/удаление/перемещение ишуя,
  выбор колонки;
- DTO allowlist, единый формат ошибок, аудит без секретов, лимит тела,
  нормализация пути, OpenAPI;
- CLI: `keygen`, `fj-user add/list/check`, `token create/list/revoke/reissue`,
  `audit list`, `serve`.

Не реализовано в v0.1 (следующие шаги): web-UI и FEA-пользователи с JWT,
control API, несколько upstream-аккаунтов, официальный Project API (после
обновления Forgejo), PostgreSQL.

Тесты (mock Forgejo + FastAPI TestClient):

```bash
python3 -m unittest discover -s tests -v
```
