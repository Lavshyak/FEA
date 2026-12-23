# Находки и исправления

> Открытый инцидент по живому стенду:
> [`incidents/2026-12-22-action-api-upstream-404.md`](incidents/2026-12-22-action-api-upstream-404.md)
> (FEA action API → 404 `Upstream resource not found` для репозиториев организации).
>
> Открытые проблемы живого стенда:
> [`known-issues.md`](known-issues.md).

Журнал найденных проблем. Все находки ниже закрыты в коде и покрыты
регрессионными тестами; неочевидные детали реализации также зафиксированы в
[`../AGENTS_MEMORY.MD`](../AGENTS_MEMORY.MD).

## 1. Проверка cookie Forgejo через `/api/v1/user`

- **Статус:** исправлено 2026-12-21.
- **Проблема:** Forgejo 17.0.4 не принимает session-cookie на
  `/api/v1/...` (`401 token is required`), поэтому `verify_cookie` падал на
  живом стенде.
- **Исправление:** проверка идёт через web `GET /user/settings` с разбором
  логина из `input name="name"` (`value` или `data-name`) и распознаванием
  редиректа на `/user/login`; mock Forgejo повторяет поведение 17.0.4.
- **Тест:** `test_verify_cookie_uses_web_settings_not_api`.

## 2. Заголовок проекта из ссылки «Edit»

- **Статус:** исправлено 2026-12-21.
- **Проблема:** в HTML списка проектов Forgejo у проекта две ссылки с одним
  `href` (название и `Edit`); парсер брал последнюю, из-за чего `title`
  становился `Edit` и allowlist `projects` по названию работал неверно.
- **Исправление:** `_ProjectsListParser` сохраняет первую непустую ссылку и
  игнорирует `Edit`; mock-список содержит `Edit`.
- **Тест:**
  `test_projects_list_ignores_edit_link_and_enforces_title_allowlist`.

## 3. Обход лимита тела chunked-запросом

- **Статус:** исправлено 2026-12-21.
- **Проблема:** middleware проверял только `Content-Length`; chunked-тело без
  заголовка (или с некорректным значением) читалось целиком сверх
  `max_body_bytes`.
- **Исправление:** `guard_and_audit` читает `request.stream()` с накоплением
  до лимита, сразу отдаёт `413` при превышении и кэширует принятое тело в
  `request._body`; некорректный/отрицательный `Content-Length` → `400`,
  завышенный → `413`.
- **Тест:**
  `TestBodyLimit.test_chunked_body_limit_and_invalid_content_length`.

## 4. Голые имена в `repos`/`projects`

- **Статус:** исправлено 2026-12-21.
- **Проблема:** шаблоны без `/` (`app`, `Board`, `1`) матчились без владельца,
  расширяя allowlist на одноимённые ресурсы чужих владельцев.
- **Исправление:** `_validate_resource_list` требует `/` и непустые части;
  матчинг идёт только по `owner/name` / `owner/id` / `owner/title`; вручную
  собранные claims с голыми шаблонами ничего не матчат.
- **Тесты:** `test_bare_resource_patterns_are_rejected`,
  `test_manually_constructed_bare_patterns_do_not_match`,
  `test_bare_resource_claims_are_rejected`.

## 5. Rate limit входа и control API

- **Статус:** исправлено 2026-12-21.
- **Проблема:** `POST /api/v1/auth/login` и JWT/cookie-запросы к control API
  не ограничивались по частоте; перебор пароля и DoS были неограниченны.
- **Исправление:** login ограничивается по IP+normalized username
  (`login_rate_limit`, env `FEA_LOGIN_RATE_LIMIT`) и по IP
  (`login_ip_rate_limit`, env `FEA_LOGIN_IP_RATE_LIMIT`); control API
  (JWT/cookie) — по IP и FEA-пользователю, action/control-токены — по
  токену/пользователю и IP. Ответ `429 RATE_LIMITED` с `Retry-After`;
  `X-Forwarded-For` не доверяется (`request.client.host`, у uvicorn
  `proxy_headers=False`). Попытки входа (включая `429`) пишутся в аудит с
  `actor_id=fea_login:<username>` без пароля.
- **Тесты:** `TestLoginRateLimit`, `TestControlApiRateLimit`.

## 6. Отзыв JWT/cookie-сессий

- **Статус:** исправлено 2026-12-21.
- **Проблема:** JWT был stateless; старые JWT/cookie продолжали работать
  после logout, refresh, смены/сброса пароля, смены роли и disable.
- **Исправление:** таблица `fea_sessions` (`jti`, владелец, срок, `revoked_at`).
  Запись создаётся при login/refresh, проверяется на каждом запросе;
  `refresh` ротирует сессию и отзывает старую, `logout` отзывает текущую,
  смена/сброс пароля/роли/disable отзывают все сессии пользователя.
  JWT/cookie без записи в `fea_sessions` отклоняются.
- **Тесты:** `TestSessionRevocation`.

## 7. Карточки проектов и allowlist `repos`

- **Статус:** исправлено 2026-12-21.
- **Проблема:** доска проекта и список ишуев проекта раскрывали карточки
  репозиториев вне allowlist `repos`.
- **Исправление:** `get_project` и `list_project_issues` (включая `?repo=`)
  пропускают только карточки с `claims.allows_repo(owner, repo)`; явный
  `?repo=` для неразрешённого репозитория даёт `403`.
- **Тесты:** проектные тесты в `tests/test_api.py`, `tests/test_modes.py`.

## 8. Гонка при изменении администраторов

- **Статус:** исправлено 2026-12-21.
- **Проблема:** проверка количества активных администраторов и обновление были
  раздельными операциями; конкурентные запросы могли оставить FEA без
  активного администратора.
- **Исправление:** `update_fea_user_protecting_admins` выполняет чтение,
  подсчёт и `UPDATE` в одной транзакции `BEGIN IMMEDIATE` и возвращает
  `updated`/`conflict`/`not_found`; конфликт маппится в `409 CONFLICT`.
- **Тесты:** `TestConcurrentAdminUpdates` (потоки и два HTTP-клиента).

## 9. Настройка `forgejo_mode`

- **Статус:** исправлено 2026-12-21.
- **Проблема:** значение `forgejo_mode` (`api`/`web`/`hybrid`) не влияло на
  доступность адаптеров и маршрутов.
- **Исправление:** `api` не создаёт web-адаптер и удаляет проектные маршруты и
  cookie-мутации `/forgejo-users`; `web` удаляет REST-маршруты
  `/api/v1/repos/...` и получает внутренний ID ишуя через web
  `GET /{owner}/{repo}/issues/{index}/info`; `hybrid` использует оба пути.
  Защита повторена в сервисах, адаптерах и CLI. `GET
  /api/v1/forgejo-users` остаётся доступен во всех режимах.
- **Тесты:** `tests/test_modes.py`.

## 10. Диагностика 404 апстрима и нормализация `forgejo_base_url`

- **Статус:** исправлено 2026-12-22 (помогает расследовать открытый инцидент
  [`incidents/2026-12-22-action-api-upstream-404.md`](incidents/2026-12-22-action-api-upstream-404.md)).
- **Проблема:** `_handle_response` превращал любой `404` Forgejo в
  `not_found("Upstream resource not found")` без записи URL/статуса в лог;
  по ответу нельзя было отличить неверный `forgejo_base_url`, отсутствующий
  `forgejo_token` (Forgejo отдаёт `404` на приватный репозиторий без
  аутентификации) и отсутствие прав у бота. Кроме того, скопированный
  `forgejo_base_url` с суффиксом `/api/v1` давал запросы
  `.../api/v1/api/v1/...` → `404`.
- **Исправление:** `forgejo_base_url` нормализуется (убираются хвостовой `/` и
  суффикс `/api/v1` с предупреждением в лог); `ForgejoAPIClient` и
  `WebSessionManager` логируют метод, URL, статус, `token_configured`
  (только для API) и фрагмент тела ошибки апстрима, наружу по-прежнему
  отдаётся общий `Upstream resource not found`; при пустом `forgejo_token`
  пишется предупреждение при старте. Подпуть в `forgejo_base_url` httpx
  сохраняет (проверено тестом).
- **Тесты:** `TestForgejoBaseUrlAndDiagnostics`,
  `test_upstream_404_returns_generic_error_and_logs_url`.
