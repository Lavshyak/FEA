# FEA: разбор каждого claim

Документ объясняет простыми словами, что означает каждый claim (право) в
токене FEA: что он разрешает, на каких эндпоинтах проверяется, какие значения
`r` / `w` / `rw` / `x` допустимы на входе и какие ресурсы (`repos` / `projects`)
нужны. В каноническом YAML остаются только `r` (read-only) или `w`
(write-only); `rw` и `x` нормализуются при сохранении. Сводные правила и
жизненный цикл токенов — в [`permissions.md`](permissions.md), формат UI и
YAML — в [`vision.md`](vision.md).

## 1. Как читать claim

Claim — это строка в YAML токена:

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

- Ключ — имя действия FEA (`issue.read`, `issue.create`, ...).
- Значение — режим доступа:
  - `r` — чтение;
  - `w` — запись;
  - `rw` — чтение и запись;
  - `x` — явный запрет; при сохранении/канонизации просто исчезает
    (эквивалентен отсутствию claim).
- **Нет claim — нет права.** Отсутствие строки означает запрет действия.
- Действие всегда дополнительно ограничено ресурсами:
  - действия над репозиторием/ишуем/комментарием/лейблом требуют подходящий
    шаблон в `repos`;
  - действия над проектом требуют подходящий шаблон в `projects`.
  Пустой или отсутствующий `repos`/`projects` запрещает все репозитории/
  проекты соответственно.
- Права проверяются **до** обращения к Forgejo: при нехватке claim или
  ресурса FEA отвечает `403` (либо `404`, если нельзя раскрывать
  существование объекта).

### 1.1. Категории действий и нормализация

Не всякое значение имеет смысл для каждого действия. В `fea/claims.py`
задана категория действия (`ACTION_KINDS`):

| Категория | Что означает | Допустимые значения | Что происходит при сохранении |
|---|---|---|---|
| `read` (read-only) | действие только читает | `r` | `rw` превращается в `r`; `w` и `x` отбрасываются (claim исчезает) |
| `write` (write-only) | действие только изменяет | `w` | `rw` превращается в `w`; `r` и `x` отбрасываются |

Отдельной категории read-write нет: `issue.update` — write-only. Это
сделано намеренно: право на изменение ишуя не даёт права его читать, для
чтения нужен отдельный `issue.read: r`. Нормализация не расширяет и не
сужает фактически выданные права: например, `issue.read: w` и
`issue.update: r` не дают доступа и раньше, а теперь просто не сохраняются
в каноническом YAML. В web-UI у read-only claim показывается только тумблер
`r`, у write-only — только `w`.

## 2. Сводная таблица

| Claim | Категория | Канонические значения | Что даёт | Ресурс |
|---|---|---|---|---|
| `issue.read` | read | `r` | список ишуев, чтение ишуя; запасной вариант для списка комментариев и списка лейблов | `repos` |
| `issue.create` | write | `w` | создание ишуя | `repos` |
| `issue.update` | write | `w` | изменение полей ишуя (`title`, `body`, `state`, ...); на `PUT`/`POST`/`DELETE` эндпоинтах лейблов заменяет `issue.label.write` | `repos` |
| `issue.delete` | write | `w` | удаление ишуя | `repos` |
| `issue.comment.read` | read | `r` | список комментариев ишуя | `repos` |
| `issue.comment.create` | write | `w` | создание комментария | `repos` |
| `issue.comment.update` | write | `w` | редактирование комментария | `repos` |
| `issue.comment.delete` | write | `w` | удаление комментария | `repos` |
| `issue.label.read` | read | `r` | список лейблов репозитория | `repos` |
| `issue.label.write` | write | `w` | замена/добавление/снятие лейблов ишуя; поле `labels` в `PATCH` ишуя | `repos` |
| `project.read` | read | `r` | список проектов и чтение доски проекта | `projects` (+ фильтрация карточек по `repos`) |
| `project.create` | write | `w` | создание проекта | `projects` (по заголовку нового проекта или `Owner/*`) |
| `project.update` | write | `w` | изменение `title`/`description`/`card_type`/`state` проекта | `projects` |
| `project.delete` | write | `w` | удаление проекта | `projects` |
| `project.column.create` | write | `w` | создание колонки проекта | `projects` |
| `project.column.update` | write | `w` | изменение `title`/`color` колонки | `projects` |
| `project.column.delete` | write | `w` | удаление колонки проекта | `projects` |
| `project.column.move` | write | `w` | изменение порядка колонок проекта | `projects` |
| `project.column.default` | write | `w` | назначение колонки по умолчанию | `projects` |
| `project.issue.list` | read | `r` | список ишуев (карточек) проекта | `projects` (+ фильтрация карточек по `repos`) |
| `project.issue.add` | write | `w` | добавить ишуй в проект (и при необходимости в колонку) | `projects` и `repos` |
| `project.issue.remove` | write | `w` | убрать ишуй из проекта | `projects` и `repos` |
| `project.issue.move` | write | `w` | переместить карточку ишуя в другую колонку проекта | `projects` и `repos` |

## 3. Подробно по каждому claim

### `issue.read` — чтение ишуев

- **Категория:** read-only. Допустимо `r`; `rw` нормализуется в `r`;
  `w`/`x` — claim исчезает.
- **Что разрешает:**
  - `GET /api/v1/repos/{owner}/{repo}/issues` — список ишуев;
  - `GET /api/v1/repos/{owner}/{repo}/issues/{index}` — один ишуй.
- **Где ещё используется как запасной вариант:**
  - список комментариев (`GET .../issues/{index}/comments`) доступен при
    `issue.comment.read: r` **или** `issue.read: r`;
  - список лейблов (`GET .../labels`) доступен при `issue.label.read: r`
    **или** `issue.read: r`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает создавать, изменять, удалять ишуи,
  комментарии, лейблы или проектные операции.

### `issue.create` — создание ишуя

- **Категория:** write-only. Допустимо `w`; `rw` нормализуется в `w`;
  `r`/`x` — claim исчезает.
- **Что разрешает:** `POST /api/v1/repos/{owner}/{repo}/issues`.
  В теле можно передать `title`, `body`, `labels`, `assignees`, `milestone`,
  `due_date`, `closed`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает читать ишуи (для этого нужен
  `issue.read`), а также изменять/удалять уже существующие ишуи.
  Лейблы при создании передаются вместе с телом иша; отдельный
  `issue.label.write` для этого не требуется.

### `issue.update` — обновление ишуя

- **Категория:** write-only. Допустимо `w`; `rw` нормализуется в `w`;
  `r`/`x` отбрасываются (claim исчезает).
- **Что разрешает `w`:**
  - `PATCH /api/v1/repos/{owner}/{repo}/issues/{index}` для полей
    `title`, `body`, `state`, `assignees`, `milestone`, `due_date`,
    `unset_due_date`;
  - на эндпоинтах лейблов (`PUT .../labels`, `POST .../labels`,
    `DELETE .../labels/{label_id}`) `issue.update: w` **заменяет**
    `issue.label.write: w`.
- **Почему у `issue.update` нет `r`:** это право на изменение ишуя, а не на
  его чтение. Чтение ишуя проверяет только `issue.read: r`. Поэтому
  `issue.update: r` отбрасывается при нормализации: оно не даёт ни
  изменения, ни чтения. `issue.update: rw` нормализуется в `w`.
  В UI у `issue.update` только тумблер `w`.
- **Поле `labels` в `PATCH` ишуя:** требует именно `issue.label.write: w`.
  Если в одном запросе меняются и обычные поля, и `labels`, нужны оба
  права: `issue.update: w` **и** `issue.label.write: w`. Если `PATCH`
  меняет только `labels`, достаточно `issue.label.write: w`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Практическая рекомендация:** для агента, который редактирует ишуи,
  используйте `issue.update: w` и при необходимости отдельный
  `issue.read: r`. Для изменения лейблов — `issue.label.write: w` (или
  `issue.update: w` на отдельных эндпоинтах лейблов).

### `issue.delete` — удаление ишуя

- **Категория:** write-only. Допустимо `w`; `rw` нормализуется в `w`;
  `r`/`x` — claim исчезает.
- **Что разрешает:** `DELETE /api/v1/repos/{owner}/{repo}/issues/{index}`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает читать ишуй. Кроме того, итоговое удаление
  может дополнительно ограничиваться ACL бот-аккаунта в Forgejo (например,
  без прав администратора удаление может быть недоступно).

### `issue.comment.read` — чтение комментариев

- **Категория:** read-only. Допустимо `r`; `rw` → `r`; `w`/`x` отбрасываются.
- **Что разрешает:** `GET /api/v1/repos/{owner}/{repo}/issues/{index}/comments`.
- **Альтернатива:** то же действие доступно с `issue.read: r`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает создавать, изменять и удалять комментарии.

### `issue.comment.create` — создание комментария

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:** `POST /api/v1/repos/{owner}/{repo}/issues/{index}/comments`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает читать комментарии и ишуй.

### `issue.comment.update` — редактирование комментария

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:** `PATCH /api/v1/repos/{owner}/{repo}/issues/{index}/comments/{comment_id}`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Особенность:** FEA дополнительно проверяет, что комментарий относится
  именно к указанному ишую (`issue_url` / `pulls`), чтобы нельзя было
  изменить комментарий из другого ишуя подменой `index`.

### `issue.comment.delete` — удаление комментария

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:** `DELETE /api/v1/repos/{owner}/{repo}/issues/{index}/comments/{comment_id}`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Особенность:** та же проверка принадлежности комментария ишую, что и
  для `issue.comment.update`.

### `issue.label.read` — чтение лейблов

- **Категория:** read-only. Допустимо `r`; `rw` → `r`; `w`/`x` отбрасываются.
- **Что разрешает:** `GET /api/v1/repos/{owner}/{repo}/labels`.
- **Альтернатива:** то же действие доступно с `issue.read: r`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает менять набор лейблов ишуя.

### `issue.label.write` — изменение лейблов ишуя

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:**
  - `PUT /api/v1/repos/{owner}/{repo}/issues/{index}/labels` — полностью
    заменить набор лейблов;
  - `POST /api/v1/repos/{owner}/{repo}/issues/{index}/labels` — добавить
    лейблы;
  - `DELETE /api/v1/repos/{owner}/{repo}/issues/{index}/labels/{label_id}` —
    снять один лейбл;
  - поле `labels` в `PATCH /api/v1/repos/{owner}/{repo}/issues/{index}`.
- **Альтернатива на эндпоинтах лейблов:** для `PUT`/`POST`/`DELETE` лейблов
  вместо `issue.label.write: w` можно использовать `issue.update: w`.
  Для `PATCH` ишуя с полем `labels` альтернативы нет — нужен именно
  `issue.label.write: w`.
- **Ресурс:** `repos` должен разрешать `owner/repo`.
- **Чего не даёт:** не разрешает читать список лейблов (для этого
  `issue.label.read` или `issue.read`).

### `project.read` — чтение проектов и доски

- **Категория:** read-only. Допустимо `r`; `rw` → `r`; `w`/`x` отбрасываются.
- **Что разрешает:**
  - `GET /api/v1/orgs/{org}/projects` и
    `GET /api/v1/users/{user}/projects` — список проектов;
  - `GET /api/v1/orgs/{org}/projects/{project_id}` и
    `GET /api/v1/users/{user}/projects/{project_id}` — доска проекта.
- **Ресурс:** `projects` должен разрешать проект по `owner/id` или
  `owner/title` (при чтении доски проверяются id и заголовок из Forgejo).
  Список проектов фильтруется по `allows_project`.
- **Фильтрация карточек:** даже при наличии `project.read` карточки ишуев
  на доске показываются только для репозиториев, разрешённых в `repos`.
  Карточки из чужих репозиториев вырезаются.
- **Режим Forgejo:** проектные эндпоинты работают через web-адаптер
  (`hybrid`/`web`); в режиме `api` они отключены.
- **Чего не даёт:** не разрешает менять проект/колонки и не открывает
  ишуи/лейблы/код репозиториев вне `repos` (для управления нужны отдельные
  claims `project.create`/`project.update`/`project.delete`/
  `project.column.*`).

### `project.create` — создание проекта

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:** `POST /api/v1/orgs/{org}/projects` и
  `POST /api/v1/users/{user}/projects` с `title`, `description`,
  `template_type` (`none`/`basic_kanban`/`bug_triage`), `card_type`
  (`text_only`/`images_and_text`).
- **Ресурс:** `projects` должен разрешать заголовок нового проекта
  (`Owner/Title` или `Owner/*`): id до создания ещё неизвестен. После
  создания FEA находит id по списку проектов и дополнительно проверяет его
  по allowlist.
- **Режим Forgejo:** web-адаптер; в `api` отключено.
- **Чего не даёт:** не разрешает читать/менять/удалять существующие проекты
  и не открывает репозитории.

### `project.update` — изменение проекта

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:** `PATCH .../projects/{project_id}`: `title`, `description`,
  `card_type` и/или `state` (`open`/`closed`). Ответ — `BoardOut`.
- **Ресурс:** `projects` должен разрешать проект (по id или текущему
  заголовку).
- **Режим Forgejo:** web-адаптер; результат проверяется повторным чтением
  доски и формы редактирования.

### `project.delete` — удаление проекта

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:** `DELETE .../projects/{project_id}`. Удаляет проект и
  проверяет, что он исчез из списков open/closed.
- **Ресурс:** `projects` должен разрешать проект.
- **Режим Forgejo:** web-адаптер.

### `project.column.create` / `project.column.update` / `project.column.delete`

- **Категория:** write-only (`w`; `rw` → `w`; `r`/`x` отбрасываются).
- **Что разрешают:**
  - `create`: `POST .../projects/{project_id}/columns` — `title` и
    опциональный `color` (только `#rrggbb`, 6 hex-цифр; 3-значная запись даёт HTTP 500 в Forgejo 17.0.4);
  - `update`: `PUT .../projects/{project_id}/columns/{column_id}` — `title`
    и/или `color` (пустой/`null` очищает цвет);
  - `delete`: `DELETE .../projects/{project_id}/columns/{column_id}` (колонку
    по умолчанию удалить нельзя — `409 CONFLICT`; сначала назначьте другую
    колонкой по умолчанию).
- **Ресурс:** `projects` должен разрешать проект.
- **Режим Forgejo:** web-адаптер; результат проверяется повторным чтением
  доски.

### `project.column.move` — порядок колонок проекта

- **Категория:** write-only (`w`; `rw` → `w`; `r`/`x` отбрасываются).
- **Что разрешает:** `POST .../projects/{project_id}/columns/move` с
  `{"column_ids": [...]}` — полный список всех колонок проекта ровно один
  раз. Ответ — `BoardOut` с новым порядком.
- **Ресурс:** `projects` должен разрешать проект.
- **Режим Forgejo:** web-адаптер.

### `project.column.default` — колонка по умолчанию

- **Категория:** write-only (`w`; `rw` → `w`; `r`/`x` отбрасываются).
- **Что разрешает:**
  `POST .../projects/{project_id}/columns/{column_id}/default` — делает
  колонку колонкой по умолчанию для новых карточек (идемпотентно).
- **Ресурс:** `projects` должен разрешать проект.
- **Режим Forgejo:** web-адаптер.

### `project.issue.list` — список ишуев проекта

- **Категория:** read-only. Допустимо `r`; `rw` → `r`; `w`/`x` отбрасываются.
- **Что разрешает:**
  `GET /api/v1/orgs/{org}/projects/{project_id}/issues` и
  `GET /api/v1/users/{user}/projects/{project_id}/issues` (опционально
  `?repo=`).
- **Ресурс:** `projects` должен разрешать проект; карточки фильтруются по
  `repos`. Если передан `?repo=`, репозиторий должен быть разрешён в
  `repos`, иначе `403`.
- **Режим Forgejo:** web-адаптер (`hybrid`/`web`); в `api` отключено.
- **Чего не даёт:** не разрешает добавлять, удалять или перемещать карточки.

### `project.issue.add` — добавление ишуя в проект

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:**
  `POST /api/v1/orgs/{org}/projects/{project_id}/issues` и
  `POST /api/v1/users/{user}/projects/{project_id}/issues`.
  При необходимости FEA также перемещает карточку в указанную колонку.
- **Ресурсы:**
  - `projects` — проект должен быть разрешён (по id или заголовку доски);
  - `repos` — репозиторий ишуя (из `repo` в теле запроса) должен быть
    разрешён; владелец репозитория обязан совпадать с владельцем проекта.
- **Режим Forgejo:** web-адаптер; в `api` отключено.
- **Чего не даёт:** не разрешает читать ишуй через API (внутренний id
  берётся адаптером) и не заменяет `issue.create`.

### `project.issue.remove` — удаление ишуя из проекта

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:**
  `DELETE /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}?repo={repo}`
  и аналогичный пользовательский маршрут. Убирает карточку из проекта,
  сам ишуй не удаляется.
- **Ресурсы:** `projects` — проект разрешён; `repos` — репозиторий из
  `?repo=` разрешён.
- **Режим Forgejo:** web-адаптер; в `api` отключено.
- **Особенность:** повторное удаление идемпотентно — возвращается
  `removed: false`, если карточки уже нет.

### `project.issue.move` — перемещение ишуя в проекте

- **Категория:** write-only. Допустимо `w`; `rw` → `w`; `r`/`x` отбрасываются.
- **Что разрешает:**
  `POST /api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}/move`
  и аналогичный пользовательский маршрут: переносит карточку в колонку
  `column_id` с сортировкой `sorting`.
- **Ресурсы:** `projects` — проект разрешён; `repos` — репозиторий из
  `repo` в теле запроса разрешён.
- **Режим Forgejo:** web-адаптер; в `api` отключено.
- **Особенность:** карточка уже должна быть в проекте, а колонка — на доске;
  иначе `409`/`404`.

## 4. Ресурсы `repos` и `projects`

- Это **явные allowlist'ы**, а не маски исключений.
- Шаблон обязан содержать `/` с непустыми частями:
  - для `repos`: `Owner/repo`, `Owner/*`;
  - для `projects`: `Owner/1`, `Owner/Board`, `Owner/*`.
  Голые имена и ID (`app`, `Board`, `1`) отклоняются при валидации claims
  с `400 INVALID_REQUEST`; вручную собранные claims с такими шаблонами
  ничего не матчат (`allows_repo`/`allows_project` возвращают `False`).
- Матчинг регистронезависимый, через `fnmatch` по полному
  `owner/name` / `owner/id` / `owner/title`. Глобальных имён и ID без
  владельца нет.
- Пустой или отсутствующий список = запрет всех ресурсов этого типа.
- `projects` не заменяет `repos`: проектное чтение фильтрует карточки по
  `repos`, а проектные изменения дополнительно проверяют `repos`.

## 5. Примеры наборов claims

### Только чтение (аудитор)

```yaml
repos: ["Acme/app"]
projects: ["Acme/1"]
issue.read: r
issue.comment.read: r
issue.label.read: r
project.read: r
project.issue.list: r
```

`issue.read: r` уже покрывает список комментариев и список лейблов, но
явные `issue.comment.read` / `issue.label.read` делают намерение понятнее.

### Агент по разбору ишуев

```yaml
repos: ["Acme/app"]
issue.read: r
issue.create: w
issue.update: w
issue.comment.read: r
issue.comment.create: w
issue.label.read: r
issue.label.write: w
```

Здесь `issue.update: w` даёт редактирование полей ишуя, `issue.label.write: w`
— редактирование лейблов, а чтение обеспечивается `issue.read: r`.

### Бот проектной доски

```yaml
repos: ["Acme/app"]
projects: ["Acme/1"]
project.read: r
project.issue.list: r
project.issue.add: w
project.issue.remove: w
project.issue.move: w
```

### Администратор проектов организации

```yaml
projects: ["Acme/*"]
project.read: r
project.create: w
project.update: w
project.delete: w
project.column.create: w
project.column.update: w
project.column.delete: w
project.column.move: w
project.column.default: w
```

## 6. Частые вопросы

**Почему `issue.read: w` не даёт записи?**
Потому что `issue.read` — read-only действие. Значение `w` для него
отбрасывается при нормализации, и claim исчезает. Для создания/изменения
ишуев нужны `issue.create`, `issue.update`, `issue.delete`.

**Почему у `issue.update` нет `r`?**
Потому что `issue.update` — write-only действие: оно разрешает изменение
ишуя, но не чтение. Чтение проверяется отдельным `issue.read: r`. Значения
`r` и `rw` у `issue.update` нормализуются: `r` отбрасывается, `rw`
становится `w`. Если нужно и читать, и редактировать ишуи, используйте
пару `issue.read: r` + `issue.update: w`.

**Чем `issue.update` помогает с лейблами?**
На отдельных эндпоинтах лейблов (`PUT`/`POST`/`DELETE .../labels`) он
работает как альтернатива `issue.label.write: w`. Но поле `labels` внутри
`PATCH` ишуя требует именно `issue.label.write: w`.

**Что будет, если токен просрочен или claim удалён?**
Токен перечитывается/проверяется на каждом запросе: просроченный или
отозванный токен не пройдёт аутентификацию, а изменение claims применяется
сразу после перечитывания записи токена.

**Почему проектные claim не открывают репозитории?**
`project.read` и `project.issue.list` дают доступ только к проекту/доске,
причём карточки ишуев всё равно фильтруются по `repos`. Чтение ишуев,
комментариев и лейблов требует соответствующих `issue.*` claims и
разрешённого репозитория в `repos`.
