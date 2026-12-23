# Инцидент: FEA action API отдаёт 404 «Upstream resource not found» для репозиториев организации

- **Статус:** **закрыт (исправлено)** — проверено 2026-12-23 ~00:06 UTC:
  PAT настроен, репозитории доступны, чтение и создание issue через FEA
  работают (созданные ишуи authored by `<BOT>`).
- **Область:** живой стенд FEA v0.2.0 → Forgejo 17.0.4.
- **Влияние:** агент с action-токеном не может читать и создавать ишуи ни в одном
  из репозиториев организации, хотя сам action-токен валиден и `/api/v1/me`
  отрабатывает. Блокирует заведение задач агентом через FEA.

> **Маскирование:** серверные адреса, имена сертификатов, организаций,
> репозиториев, команд и пользователей заменены на плейсхолдеры вида
> `<...>`. Реальные значения — в конфигурации стенда, в репозиторий и документ
> не попадают.

## Обозначения

- `<FEA_URL>` — базовый URL живого FEA (с префиксом развёртывания);
  API — `<FEA_URL>/api/v1`.
- `<FORGEJO_URL>` — базовый URL живого Forgejo.
- `<CA_BUNDLE>` — корневой сертификат Caddy (self-signed), которым подписан
  стенд.
- `<ORG>` — организация Forgejo, в которой лежат репозитории.
- `<REPO_FRONTEND>`, `<REPO_BACKEND>`, `<REPO_THINKING>`, `<REPO_IDEA>` —
  приватные репозитории организации (`<REPO_IDEA>` — с опечаткой в имени,
  оригинальной).
- `<BOT>` — бот-аккаунт, от имени которого работает FEA.
- `<BOTS_TEAM>` — команда организации, в которой состоит `<BOT>`.
- `<TOKEN_OWNER>` — владелец action-токена в FEA.
- `<TOKEN_PREFIX>` — префикс action-токена вида `fea_act_<id>_`.
- `<USER_ADMIN>`, `<USER_OTHER>`, `<BOT_OTHER>` — прочие пользователи
  организации.
- `<DOC_BOT>` — имя бота из примеров документации.

## Контекст и окружение

- FEA: `<FEA_URL>`, `healthz` → `{"status":"ok","version":"0.2.0"}`.
  CA — `<CA_BUNDLE>` (self-signed, Caddy). Forgejo: `<FORGEJO_URL>`,
  `17.0.4+gitea-1.22.0`.
- Action-токены: `<TOKEN_PREFIX>...` (`token_id: <id>`, `name: main`,
  `owner: <TOKEN_OWNER>`, `forgejo_user_id: <id>`). Секрет в документ не входит.
  TTL выданного токена — около 10 минут. Два последовательных выпуска
  (в ~21:42 и ~21:57 UTC) дали одинаковый результат.
- Claims токена: `repos: ["<ORG>/*"]`, `projects: ["<ORG>/*"]`,
  `issue.read: r`, `issue.create: w`, `issue.update: w`,
  `issue.comment.read/create/update`, `issue.label.read/write`, `project.read`,
  `project.issue.list/add/move`.
- Организация `<ORG>`, приватные репозитории с включёнными issues:
  `<REPO_FRONTEND>`, `<REPO_BACKEND>`, `<REPO_THINKING>`, `<REPO_IDEA>`.
- Бот-аккаунт: `<BOT>`, состоит в организации и в команде `<BOTS_TEAM>`.
  В организации также есть `<USER_ADMIN>`, `<USER_OTHER>`, `<BOT_OTHER>`;
  пользователя `<DOC_BOT>` из примеров документации в этой инсталляции нет.
- Настройки команды `<BOTS_TEAM>` (id 3) по состоянию на 2026-12-22 (со слов
  пользователя, интерфейс Forgejo):
  - **Доступ к репозиториям:** «Конкретные репозитории» —
    `<ORG>/<REPO_FRONTEND>` (только этот).
  - **Разрешения:** Код — запись; Задачи — запись; Слияния — запись;
    Выпуски — чтение; Вики — запись; Внешняя вики — чтение; Внешние задачи —
    чтение; Проекты — чтение; Пакеты — чтение; Действия — чтение.
- Прямой обзор Forgejo API (в обход FEA) 2026-12-22 ~21:45 UTC показывал у
  команды `<BOTS_TEAM>` тот же единственный репозиторий `<REPO_FRONTEND>`;
  `<REPO_BACKEND>` в неё не входил.

## Симптомы и доказательства

- `GET <FEA_URL>/api/v1/me` с action-токеном → `200`, claims и
  `forgejo_user_id` корректные.
- `GET <FEA_URL>/api/v1/repos/<ORG>/<REPO>/issues?state=all&limit=5`
  → `404` с телом
  `{"error":{"code":"NOT_FOUND","message":"Upstream resource not found"}}`
  для `<REPO_FRONTEND>`, `<REPO_BACKEND>`, `<REPO_THINKING>`. Воспроизведено
  на двух выпусках токена.
- Попытка `POST <FEA_URL>/api/v1/repos/<ORG>/<REPO_BACKEND>/issues`
  (и `.../<REPO_FRONTEND>/issues`) → тот же `404`.
- `GET .../repos/<ORG>/<REPO_BACKEND>/labels`, `GET .../issues/1`,
  `GET .../issues/2` → тот же `404`.
- `GET <FEA_URL>/api/v1/orgs/<ORG>/projects` → `404 Project not found`
  (неясно, есть ли проекты в организации; для этого инцидента не ключевое).
- Повторная проверка 2026-12-22 ~23:05 UTC новым action-токеном (TTL до
  23:15 UTC): `GET /api/v1/me` → `200`; `GET .../repos/<ORG>/<REPO>/issues`
  (`state=open&limit=5&type=issues`) для `<REPO_FRONTEND>`, `<REPO_BACKEND>`,
  `<REPO_THINKING>` → те же `404 Upstream resource not found`.
- Ошибка приходит от upstream Forgejo: `fea/forgejo/client.py`
  `_handle_response` превращает любой `404` апстрима в
  `not_found("Upstream resource not found")`, поэтому по ответу FEA нельзя
  отличить «репозитория нет» от «у пользователя нет доступа» или «не тот
  base URL».

## Гипотезы и причины

1. **Недостаточный доступ команды `<BOTS_TEAM>` (подтверждено для части
   репозиториев).** В «Конкретных репозиториях» указан только
   `<REPO_FRONTEND>`; `<REPO_BACKEND>` и `<REPO_THINKING>` в команде
   отсутствуют, поэтому `<BOT>` не видит их через API (для приватных
   репозиториев Forgejo отдаёт `404`).
2. **Почему `<REPO_FRONTEND>` тоже даёт 404** — отдельная причина, не
   объясняется только списком репозиториев. Варианты:
   - FEA ходит в Forgejo не токеном `<BOT>` (другой бот-пользователь,
     старый/отозванный PAT, либо PAT без нужных scope);
   - `forgejo_user_id` в БД FEA соответствует другому пользователю/сессии,
     не `<BOT>`;
   - `forgejo_base_url` в конфиге FEA указывает не на тот инстанс/путь, либо у
     `<BOT>` нет действующего PAT с доступом к API;
   - `<BOT>` фактически не добавлен в команду `<BOTS_TEAM>` (со слов
     пользователя — добавлен, но это стоит проверить в интерфейсе).

## Подтверждённая причина (логи FEA, 2026-12-22 ~23:10 UTC)

- При старте FEA пишет предупреждение:
  `Forgejo API token is not configured (forgejo_token/FEA_FORGEJO_TOKEN);
  private repositories and write operations will fail`.
- В логе запроса к Forgejo: `GET <INTERNAL_FORGEJO_URL>/api/v1/repos/<ORG>/<REPO>/issues?...`
  → `HTTP 404` с `token_configured=False`; тело ответа Forgejo —
  `{"message":"The target couldn't be found. ...","errors":[]}` (анонимный
  запрос к приватному репозиторию).
- `GET /api/v1/me` FEA при этом отвечает `200` (в Forgejo не ходит).
- Вывод: базовый URL (`<INTERNAL_FORGEJO_URL>`, `forgejo:3000` внутри
  docker-сети) и маршрутизация верны; FEA просто не аутентифицируется в
  Forgejo. Это объясняет 404 на всех репозиториях, включая
  `<REPO_FRONTEND>`.
- **Вторая, независимая причина для `<REPO_BACKEND>` и `<REPO_THINKING>`:**
  после настройки токена они всё равно будут давать 404, пока не добавлены в
  «Конкретные репозитории» команды `<BOTS_TEAM>` (сейчас там только
  `<REPO_FRONTEND>`).

### Проверка после настройки PAT (2026-12-22 ~23:58 UTC)

- Новый action-токен (`expires_at` ~00:07 UTC), `GET /api/v1/me` → `200`.
- `GET <FEA_URL>/api/v1/repos/<ORG>/<REPO_FRONTEND>/issues?state=open&limit=3&type=issues`
  → `200`, вернулись ишуи; `GET .../issues/27` → `200` (DTO FEA);
  `GET .../labels` → `200 {"items":[]}`.
- `GET .../repos/<ORG>/<REPO_BACKEND>/issues?...` и
  `.../<REPO_THINKING>/issues?...` → по-прежнему `404 Upstream resource not
  found`.
- Вывод: PAT в FEA настроен и работает; осталось добавить `<REPO_BACKEND>` и
  `<REPO_THINKING>` в доступ команды `<BOTS_TEAM>` (или перевести её на «Все
  репозитории организации»). Запись (`POST`) через FEA не проверялась, чтобы
  не создавать тестовый ишуй без запроса.

### Как исправить на стенде

1. В Forgejo выпустить PAT от `<BOT>` с правом на issues (например,
   `write:issue`; при необходимости `read:issue`/`read:repository`) и сроком
   действия.
2. Прописать PAT в окружение контейнера FEA: `FEA_FORGEJO_TOKEN=<PAT>` в
   `.env` рядом с `docker-compose.yml` (переменная подставляется в
   `environment: FEA_FORGEJO_TOKEN: "${FEA_FORGEJO_TOKEN:-}"`), либо
   `forgejo_token` в конфиге при запуске без Docker. Секрет не коммитить.
3. Пересоздать контейнер (`docker compose up -d`), чтобы переменная
   применилась; проверить, что предупреждение при старте исчезло, а в логе
   ошибок апстрима `token_configured=True`.
4. В Forgejo добавить `<REPO_BACKEND>`, `<REPO_THINKING>` (и при
   необходимости `<REPO_IDEA>`) в доступ команды `<BOTS_TEAM>`.
5. Перевыпустить action-токен (TTL ~10 минут) и повторить проверку issues на
   всех трёх репозиториях.

## Ход расследования (2026-12-22)

- Уточнено: issue-эндпоинты FEA (`/api/v1/repos/...`) ходят в Forgejo через
  общий `forgejo_token` (PAT бота); `forgejo_user_id` action-токена
  используется только web-адаптером (проекты/cookie), поэтому для 404 на
  issues он не выбирает другого пользователя.
- Проверено на httpx 0.28.1: подпуть в `forgejo_base_url` (например
  `<FORGEJO_URL>`) сохраняется при запросе пути `/api/v1/...`. Неверный
  результат даёт только `forgejo_base_url` с суффиксом `/api/v1`
  (`.../api/v1/api/v1/...` → 404).
- Важный вариант причины: пустой/неустановленный `FEA_FORGEJO_TOKEN` или
  `forgejo_token` в конфиге. `/api/v1/me` FEA при этом отвечает `200` (не
  обращается к Forgejo), а Forgejo на запрос приватного репозитория без
  валидной аутентификации/доступа отдаёт `404` — FEA превращает его в
  `Upstream resource not found`.
- В код внесены улучшения (v0.2.1-совместимые, без изменения API):
  - `forgejo_base_url` нормализуется: убираются хвостовой `/` и суффикс
    `/api/v1` (с предупреждением в лог);
  - при пустом `forgejo_token` пишется предупреждение при старте;
  - ошибки апстрима (`404`/`403`/`401` и др.) логируются с методом, полным
    URL, статусом, `token_configured` и фрагментом тела ответа (без секрета
    PAT), наружу отдаётся прежний общий ответ;
  - ошибки web-адаптера также логируются с URL и статусом.
- Для стенда нужно обновить образ FEA (пересобрать/перезапустить) и
  посмотреть warning-лог `Forgejo API ... -> HTTP 404`: там будет видно
  фактический URL, статус и `token_configured`. Либо проверить env/конфиг
  вручную (см. чеклист).
- Исправления проверены на локальном живом стенде Forgejo 17.0.4 + FEA
  (2026-12-22): полный прогон
  `FEA_E2E_ENV_FILE=... python3 -m unittest discover -s tests -v` — 92 теста,
  OK (0 skipped), включая live- и isolated-проверки. В логе FEA
  подтверждено логирование ошибок апстрима (метод, URL, статус,
  `token_configured`, фрагмент тела) для 403/404; PAT и секреты токенов в лог
  не попадают. Реальный стенд по-прежнему нужно проверить по чеклисту ниже.

## Что проверить и сделать

- [ ] В Forgejo добавить `<REPO_BACKEND>`, `<REPO_THINKING>` (и при
      необходимости `<REPO_IDEA>`) в доступ команды `<BOTS_TEAM>` (или
      перевести команду на «Все репозитории организации», если это допустимо
      политикой).
- [ ] Проверить, что `<BOT>` действительно состоит в команде `<BOTS_TEAM>`.
- [ ] На сервере FEA проверить конфиг: `forgejo_base_url` (базовый URL
      Forgejo **без** `/api/v1`, префикс стенда сохраняется), `forgejo_token`
      (не пустой; какому пользователю принадлежит PAT, не истёк ли, есть ли
      доступ к репозиториям); при необходимости перевыпустить PAT от `<BOT>`.
      Быстрая проверка PAT: `GET <FORGEJO_URL>/api/v1/user` с заголовком
      `Authorization: token <PAT>` должен вернуть `<BOT>`.
- [ ] Проверить, что `forgejo_user_id` в FEA указывает на `<BOT>` / нужную
      сессию; при `forgejo_mode: hybrid` — что сессия бота валидна (влияет
      на проектные web-маршруты, но не на 404 в issues REST API).
- [ ] После обновления FEA посмотреть в логе warning
      `Forgejo API ... -> HTTP 404` (URL, статус, `token_configured`,
      фрагмент тела апстрима).
- [ ] Перевыпустить action-токен (TTL ~10 минут) и повторить:
      `GET <FEA_URL>/api/v1/repos/<ORG>/<REPO>/issues` на всех трёх
      репозиториях, затем `POST` ишуя.
- [x] (Улучшение FEA) логировать URL и статус апстрима при
      `404`/ошибках доступа, чтобы агент и админ видели причину, а не только
      `Upstream resource not found`; не раскрывая лишних деталей наружу —
      сделано в `fea/forgejo/client.py` и `fea/forgejo/web.py`, покрыто
      тестами (`docs/findings.md`, п. 10).

### Итоговая проверка (2026-12-23 ~00:06 UTC)

- `GET /api/v1/me` → `200`; `GET .../issues` на `<REPO_FRONTEND>`,
  `<REPO_BACKEND>`, `<REPO_THINKING>` → `200` на всех трёх.
- Через FEA action API созданы 9 ишуев (`POST .../issues`) и обновлены их
  тела (`PATCH .../issues/{index}`): все authored by `<BOT>`; всего в
  репозиториях `<REPO_FRONTEND>` 29, `<REPO_BACKEND>` 13,
  `<REPO_THINKING>` 1 ишуй.
- Инцидент закрыт: причина (пустой `FEA_FORGEJO_TOKEN`) устранена, права
  команды `<BOTS_TEAM>` дополнены. Связанная задача —
  [`../tasks/2026-12-22-pat-in-web-ui.md`](../tasks/2026-12-22-pat-in-web-ui.md)
  (управление PAT из web-UI, не реализовано).

## Что не делать

- Не обходить FEA личным токеном Forgejo (`fj`) без явного разрешения
  пользователя. При отказе FEA — сообщить о симптоме и альтернативе,
  спросить разрешение (правило пользователя от 2026-12-22).

## Связанные артефакты

- `<WORKSPACE>/created_next_tasks.json` — ишуи, созданные 2026-12-22 в обход
  FEA (после сбоя) через прямой Forgejo API: `<REPO_BACKEND>` #12, #13;
  `<REPO_FRONTEND>` #29, #30; `<REPO_THINKING>` #1.
- История переписки: попытка создать задачи через FEA action API 2026-12-22
  (~21:44 UTC), затем повторная проверка новым токеном (~21:59 UTC).
