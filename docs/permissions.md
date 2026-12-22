# FEA: токены и права

## Модель токенов

- Токен генерируется FEA криптографически стойким ГСЧ (не менее 256 бит).
- Два вида токенов с разными префиксами:
  - `fea_act_<token_id>_<secret>` — action token, действия над Forgejo;
  - `fea_ctl_<token_id>_<secret>` — control token, управление самим FEA.
  Префикс определяет плоскость: action token не принимается control API и
  наоборот.
- В БД хранится только хэш секрета и `token_prefix`/`token_id`.
- Токен показывается один раз при создании.
- У токена есть:
  - имя и описание;
  - владелец (`owner_id`, token owner: FEA user или сервисная identity);
  - дата создания;
  - срок действия;
  - статус (`active`/`revoked`);
  - список прав;
  - привязанный пользователь Forgejo (upstream-аккаунт, только для action token).
- Поддерживаются отзыв и ротация.
- Сравнение секрета — constant-time.
- В логи, ошибки и аудит токен целиком не попадает; допустимы `token_id` и prefix.

## Права: action-based

Права задаются в терминах действий FEA, а не URL Forgejo.

Примеры действий:

- `issue.read`
- `issue.create`
- `issue.comment.create`
- `issue.update`
- `project.read`
- `project.issue.list`
- `project.issue.add`
- `project.issue.remove`

Каждое право привязано к ресурсам: организации, репозиторию, проекту, колонке,
ишую.

Пример:

```json
{
  "permissions": [
    {
      "action": "issue.read",
      "repos": ["HistoryGraphOrganization/history-graph-frontend"]
    },
    {
      "action": "issue.create",
      "repos": ["HistoryGraphOrganization/history-graph-frontend"]
    },
    {
      "action": "project.issue.add",
      "org": "HistoryGraphOrganization",
      "project_id": 1,
      "column_id": 1,
      "repos": ["HistoryGraphOrganization/history-graph-frontend"]
    }
  ]
}
```

Правила:

- нет права — `403`;
- ресурсы (`repos`, `projects`) — явные allowlist'ы: пустой или отсутствующий
  список запрещает все репозитории/проекты соответственно, право без
  разрешённого ресурса не действует;
- шаблоны ресурсов обязаны содержать `/` с непустыми owner и name/id:
  голые имена и ID (`app`, `Board`, `1`) отклоняются при создании/изменении/
  валидации claims (`400`), матчинг идёт только по `owner/name` /
  `owner/id` / `owner/title`;
- право на проект (`project.read`, `project.issue.list`) не раскрывает
  карточки репозиториев вне allowlist `repos`: доска и список ишуев проекта
  фильтруются по `repos`; явный `?repo=` для неразрешённого репозитория даёт
  `403`;
- если ресурс не разрешён — `403` или `404` без раскрытия существования объекта;
- права только на чтение не дают права на запись;
- право на проект не даёт права на код/PR/настройки репозитория;
- отдельно описываются лимиты: максимальный размер тела, rate limit, число
  запросов в минуту, максимальная пагинация;
- права могут быть заданы в конфиге/БД при создании токена; изменение прав
  применяется сразу после перечитывания записи токена.

## Claims и YAML

Права токена описываются claims: ключ — имя действия, значение — режим.

| Значение | Смысл |
|---|---|
| `r` | только чтение |
| `w` | только запись |
| `rw` | чтение и запись (для read-only/write-only нормализуется) |
| `x` | явный запрет (эквивалент отсутствия claim) |

Семантика значения зависит от действия:

| Категория | Действия | Допустимые значения |
|---|---|---|
| read-only | `issue.read`, `issue.comment.read`, `issue.label.read`, `project.read`, `project.issue.list` | `r`, `x` |
| write-only | `issue.create`, `issue.update`, `issue.delete`, `issue.comment.create`, `issue.comment.update`, `issue.comment.delete`, `issue.label.write`, `project.issue.add`, `project.issue.remove`, `project.issue.move` | `w`, `x` |

Нормализация при разборе: у read-only действий `rw` превращается в `r`, а
`w` отбрасывается (не даёт прав); у write-only действий `rw` превращается в
`w`, а `r` отбрасывается; `x` всегда отбрасывается. В web-UI у read-only
claims показан только тумблер `r`, у write-only — только `w`.
`issue.update` — write-only: `issue.update: r` не даёт права на изменение
и отбрасывается, `issue.update: w` нормализуется в `w`; для чтения ишуя
нужен отдельный `issue.read: r`.

- Канонический вид — разрежённый YAML: claims без прав опускаются, `x` при
  сохранении нормализуется в отсутствие.
- Ресурсы: `repos`/`projects` — явные allowlist'ы с `fnmatch`-шаблонами.
  Пустой список (или отсутствие ключа) означает запрет всех репозиториев/
  проектов соответственно; действия над репозиторием/проектом требуют
  подходящей записи в соответствующем списке. Каждый шаблон должен содержать
  `/` и непустые части (`Owner/repo`, `Owner/1`, `Owner/Board`, `Owner/*`);
  шаблоны без `/` считаются ошибкой валидации claims (`400`). Матчинг идёт
  только по полному `owner/name` / `owner/id` / `owner/title` — глобальных
  имён и ID нет.

```yaml
expiresAt: 2027-03-01T00:00:00Z
forgejoAPIVersion: "17.0.4"
repos: ["Acme/app"]
projects: ["Acme/1"]
issue.read: r
issue.create: w
issue.update: w
project.issue.add: w
```

- `expiresAt` обязателен, ISO 8601 / .NET `DateTime` (round-trip `"o"`),
  хранится в UTC.
- `forgejoAPIVersion` — версия API Forgejo, под которую выпущен токен.
- Неизвестный claim, неверное значение, дубликат ключа, отсутствие
  `expiresAt`, дата в прошлом — ошибка.
- В web-UI YAML синхронизирован с тумблерами `read`/`write` в обе стороны;
  сервер валидирует заново.
- Где хранятся ресурсы (repos/org/project), если YAML содержит только claims, —
  открытый вопрос: отдельное поле токена или будущий блок `scope:`.

Подробности UI и синхронизации: [`vision.md`](vision.md), §3–4.
Подробный разбор каждого claim (что разрешает, где проверяется, почему у
`issue.update` только `w` и нет `r`): [`claims.md`](claims.md).

## Соответствие действий и Forgejo

| Действие FEA | Forgejo | Предпочтительный путь |
|---|---|---|
| `issue.read` | `GET /repos/{owner}/{repo}/issues/{index}` | API |
| `issue.create` | `POST /repos/{owner}/{repo}/issues` | API |
| `issue.comment.create` | `POST /repos/{owner}/{repo}/issues/{index}/comments` | API |
| `project.read` | список проектов организации | API (когда появится) / web |
| `project.issue.list` | ишуи проекта (карточки фильтруются по `repos`) | API (когда появится) / web |
| `project.issue.add` | добавление ишуя в проект/колонку | web-адаптер до появления API |
| `project.issue.remove` | удаление карточки из проекта | web-адаптер до появления API |

## Upstream-аккаунт и ACL Forgejo

Рекомендуется отдельный бот-аккаунт Forgejo на интеграцию/агента.

В Forgejo ему выдаётся минимальная роль в организации/команде:

- только необходимые units (например, `Issues`, `Projects`);
- без `Code: write`, без админки, без доступа к лишним репозиториям;
- пароль/личная сессия человека не используются.

Это второй контур защиты: даже если FEA ошибётся в проверке прав, ACL Forgejo
ограничит ущерб.

## Жизненный цикл

Создание action token:

```bash
fea token create \
  --kind action \
  --name "agent-issues" \
  --owner agent-issues \
  --forgejo-user bot-history-graph \
  --claims claims.yaml
```

Создание control token:

```bash
fea token create --kind control --owner alice --name "alice-cli" --claims claims.yaml
```

Секрет выводится один раз. В web-UI то же самое делается через редактор
токена (тумблеры + YAML).

Отзыв (обратимый):

```bash
fea token revoke <token_id>
```

Отозванный токен можно редактировать и перевыпустить заново. Удаление
безвозвратно:

```bash
fea token delete <token_id>
```

Ротация/перевыпуск: новый секрет при тех же claims; старый секрет
инвалидируется сразу. Для смены срока на `now + X` минут:
`fea token reissue <token_id> --minutes X` (в web-UI последнее выбранное X
сохраняется).

## Режимы Forgejo и права

- `hybrid`: доступны REST API (ишуи/комментарии/лейблы) и web-адаптер
  (проекты, cookie).
- `api`: web-адаптер и cookie-операции отключены; проектные эндпоинты
  недоступны (маршруты удалены).
- `web`: REST-эндпоинты ишуев/комментариев/лейблов отключены; проектные
  операции работают через web-адаптер (внутренний ID ишуя берётся через web
  `/{owner}/{repo}/issues/{index}/info`).

## Ограничения и открытые вопросы

- Нужно ли привязывать токен к одному пользователю Forgejo или разрешать выбор
  аккаунта правом?
- Нужны ли права на уровне отдельного ишуя, или достаточно репозитория/проекта?
- Где хранить ресурсы claims (repos/org/project), если YAML содержит только
  имена действий и режимы?
- Как ограничивать пагинацию и размер ответа, чтобы агент не выкачивал весь граф?
