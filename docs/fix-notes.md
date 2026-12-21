# Заметки по исправлению findings (2026-12-21)

Рабочий файл для сохранения решений и промежуточных выводов, чтобы не терять
контекст. Секреты сюда не записывать.

## Решения пользователя

- **№4 (голые имена в `repos`/`projects`)**: запрещать при валидации.
  Требовать явный `owner/name` и `owner/id` (шаблон должен содержать `/` и
  непустые части); шаблоны без `/` отклонять с `400` при создании/изменении/
  валидации claims. Матчинг только по `owner/name` / `owner/id` / `owner/title`.
- **№7 (карточки проекта и allowlist `repos`)**: фильтровать карточки на доске
  и в списке ишуев проекта через `claims.allows_repo(repo_owner, repo)`.
  `project.read`/`project.issue.list` открывают проект, но не карточки
  репозиториев вне `repos`.
- **№9 (`forgejo_mode`)**: реализовать режимы:
  - `hybrid` — API + web (как сейчас);
  - `api` — web-адаптер отключён: проектные эндпоинты и проверка/использование
    cookie недоступны;
  - `web` — только web-адаптер: проектные операции работают (внутренний ID
    ишуя получаем через web `/{owner}/{repo}/issues/{index}/info`),
    REST-эндпоинты ишуев/комментариев/лейблов отключены.

## Что уже выяснено по коду/стенду

- Базовый прогон тестов до правок: `python3 -m unittest discover -s tests` —
  51 тест, OK (~45 с).
- Стенд запущен: Forgejo 17.0.4 на `127.0.0.1:3002`, FEA на
  `127.0.0.1:18088`; временные файлы в `/tmp/opencode/fea-live`,
  `/tmp/opencode/fj-live` (там могут быть секреты).
- **№1**: на реальном Forgejo `GET /api/v1/user` с одной cookie → 401.
  `GET /user/settings` с валидной cookie → 200, в HTML есть
  `<input name="name" value="feabot" data-name="feabot" ...>`.
  С невалидной cookie `GET /user/settings` → 303 `Location: /user/login`.
  План: `verify_cookie` проверяет `/user/settings`, парсит input `name=name`;
  mock Forgejo переделать так, чтобы `/api/v1/user` не принимал cookie, а
  `/user/settings` отдавал HTML/редирект как реальный Forgejo.
- **№3**: `guard_and_audit` — `BaseHTTPMiddleware`; в Starlette 1.10
  `_CachedRequest` кэширует тело, если middleware вызывает `request.body()`.
  План: в middleware читать `request.stream()` с накоплением до лимита и
  записывать `request._body` для downstream; при превышении — ранний 413.
  Также отклонять некорректный/нечисловой `Content-Length`. Проверить
  chunked-телом через TestClient/httpx и, желательно, на живом uvicorn.
- **№6**: JWT stateless (`jti` есть, но нигде не хранится). План: таблица
  сессий/`jti` в SQLite, запись при выпуске, проверка отзыва в
  `authenticate_control`/cookie, отзыв при logout/refresh, отзыв всех сессий
  пользователя при смене/сбросе пароля (и, вероятно, при disable).
- **№8**: гонка между `count_active_admins()` и `update_fea_user` в
  `fea/services/control.py`. План: атомарная транзакция `BEGIN IMMEDIATE`
  (чтение цели и подсчёт админов + update под блокировкой) или условный SQL;
  конкурентный тест через `threading.Barrier`/два клиента.

## План правок по остальным пунктам

- №2: `_ProjectsListParser` не должен перезаписывать title ссылкой «Edit»;
  брать первую непустую ссылку/игнорировать `Edit`; mock списка проектов
  должен содержать ссылку «Edit» для регрессионного теста.
- №5: rate limit на login по `ip + normalized_username` и общий по IP;
  `429` + `Retry-After`; в аудит писать имя пользователя/причину отказа без
  пароля. Добавить rate limit по IP (и/или сессии/JWT) для control API.
  Учесть `X-Forwarded-For` только при доверенном прокси (в текущей схеме —
  `request.client.host`, без доверия заголовку).
- Документация: обновить `docs/findings.md` (статусы/решения), `docs/status.md`,
  `docs/api.md`, `docs/permissions.md`, `docs/security.md`, OpenAPI и
  `docs/openapi.json`, при необходимости `docs/e2e-live-guide.md` и
  `AGENTS_MEMORY.MD`.

## Итог реализации (2026-12-21)

Все находки №1–9 исправлены в коде и покрыты регрессионными тестами
(`python3 -m unittest discover -s tests` — 73 теста, OK).

- №1: `verify_cookie` → `GET /user/settings`, разбор `input name="name"`;
  mock Forgejo повторяет поведение 17.0.4.
- №2: `_ProjectsListParser` игнорирует `Edit` и сохраняет первую непустую
  ссылку; mock-список содержит `Edit`.
- №3: middleware читает тело потоково с лимитом `max_body_bytes`, ранний
  `413`, кэш тела в `request._body`; некорректный `Content-Length` → `400`.
- №4: шаблоны `repos`/`projects` без `/` отклоняются с `400`; матчинг только
  по `owner/name` / `owner/id` / `owner/title`.
- №5: rate limit login по IP+username и IP; control API по IP и
  пользователю/токену; `429` + `Retry-After`; аудит попыток входа с username
  без пароля; `X-Forwarded-For` игнорируется.
- №6: таблица `fea_sessions`; проверка отзыва; ротация при refresh; отзыв при
  logout, смене/сбросе пароля, смене роли и disable. Старые JWT/cookie без
  записи в `fea_sessions` перестают работать после обновления.
- №7: карточки доски и списка ишуев проекта фильтруются по `repos`.
- №8: `update_fea_user_protecting_admins` — атомарно под `BEGIN IMMEDIATE`;
  конкурентные тесты БД и HTTP.
- №9: `forgejo_mode` реализован: `api` отключает web-адаптер, проектные
  маршруты и cookie-операции; `web` отключает `/api/v1/repos/...`, проектные
  операции работают через web `/issues/{index}/info`; `hybrid` — оба пути.

Тесты: `tests/test_claims.py`, `tests/test_api.py` (`TestBodyLimit`,
`TestLoginRateLimit`, `TestControlApiRateLimit`, проектные тесты),
`tests/test_control.py` (`TestSessionRevocation`, `TestConcurrentAdminUpdates`,
`test_bare_resource_claims_are_rejected`), `tests/test_modes.py`,
`tests/test_cli.py`. OpenAPI перегенерирован.
