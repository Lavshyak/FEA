# Браузерные маршруты Forgejo 17.0.4

Полный каталог HTTP-маршрутов, которые обслуживают веб-интерфейс, браузерный
JavaScript, HTML-формы, htmx, SSE и служебные/статичные запросы Forgejo.
Извлечён из исходного кода Forgejo тега `v17.0.4` (коммит
`a6161221d8ee540e12e947f9ce8deca6acde2404`, 2026-12-17), что соответствует
работающему инстансу `17.0.4+gitea-1.22.0`.

Машинночитаемые копии каталога:

- [`forgejo-browser-routes.csv`](forgejo-browser-routes.csv) — поля `category, method, path, handler, file, line`;
- [`forgejo-browser-routes.json`](forgejo-browser-routes.json) — те же данные в JSON.

## 1. Область и методика

Маршруты извлечены программным парсером из:

- `routers/web/web.go` — **727** записей маршрутов (`Routes()`, `registerRoutes`,
  `registerMixedRoutes`, `registerGitLFSRoutes`, `registerGitRoutes`,
  вложенные `Group`, `Combo`, `Methods`, а также три локальных helper-closure
  `addSettingsVariablesRoutes`, `addSettingsSecretsRoutes`,
  `addSettingsRunnersRoutes`, раскрытые в каждом месте вызова);
- `routers/web/githttp.go` — **22** записи (Git smart HTTP);
- `routers/init.go` — **1** запись `POST /-/fetch-redirect` (не входит в
  `web.go`, но вызывается браузерным JS из `web_src/js/features/common-global.js`).

Итого: **750** уникальных пар `method + path` (GET — 381, POST — 328, PUT — 3, DELETE — 4, HEAD — 11, OPTIONS — 17, * — 6).

Пути нормализованы: ведущий `/`, без завершающего `/` (кроме корня), префиксы
вложенных `Group` склеены. Маршруты helper-closure имеют в колонке «Исходник»
строку определения helper (605–632), а раскрываются в четырёх местах:
`/user/settings/actions`, `/admin/actions`, `/org/{org}/settings/actions`,
`/{username}/{reponame}/settings/actions` (в админке — только runners и
variables, без secrets).

**Что не входит в 750 маршрутов:**

- REST API, монтируемые в `routers/init.go` отдельно: `/api/v1`
  (Swagger 2.0 `/swagger.v1.json`, 331 путь), `/api/forgejo/v1`,
  `/api/internal`, `/api/packages`, `/v2` (OCI), `/api/actions`,
  `/api/actions_pipeline`, `/api/actions_pipeline/v4/...`. Это не маршруты
  `routers/web`.
- Режим установки (`routers/install/routes.go`): `GET /`, `POST /`,
  `GET /post-install`, `GET /api/healthz`, `GET|HEAD /assets/*` —
  зарегистрированы только пока Forgejo не установлен.
- `/swagger.v1.json` и `/api/swagger`, `/api/forgejo/swagger` **входят** в
  каталог: они зарегистрированы в `routers/web/web.go`.

Из 750 маршрутов 32 — это `git_lfs` (протокол Git smart HTTP и Git LFS, им
пользуется git-клиент, а не обычный браузерный UI); остальные 718 —
это HTML-страницы, браузерные JSON/AJAX/SSE-эндпоинты, статика и сервисные
ресурсы.

## 2. Сводка по категориям

| Категория | Маршрутов | Описание |
|---|---:|---|
| `service` | 41 | Сервисные маршруты, статика, Swagger UI, demo |
| `git_lfs` | 32 | Git smart HTTP и Git LFS (не браузерный UI) |
| `auth` | 42 | Аутентификация, регистрация, 2FA/WebAuthn, OAuth/OIDC |
| `user_aux` | 5 | Пользовательская сессия, SSE, stopwatch, поиск кандидатов |
| `notifications` | 6 | Уведомления |
| `user_profile` | 3 | Публичный профиль пользователя |
| `user_profile_aux` | 8 | Профиль: пакеты и поиск по коду |
| `user_settings` | 16 | Настройки пользователя: профиль, аккаунт, внешний вид |
| `user_settings_security` | 14 | Настройки пользователя: безопасность, 2FA, WebAuthn, OpenID |
| `user_settings_apps` | 32 | Настройки пользователя: OAuth2, токены, ключи, пакеты, блокировки |
| `user_settings_actions` | 17 | Настройки пользователя: Actions (runners, secrets, variables) |
| `user_settings_integrations` | 10 | Настройки пользователя: организация, репозитории, вебхуки |
| `explore` | 20 | Explore, поиск репозиториев, общие списки ишуев/PR |
| `org` | 26 | Организации, команды и членство |
| `org_settings` | 37 | Настройки организации |
| `org_settings_actions` | 17 | Настройки организации: Actions |
| `projects_org` | 14 | Проекты владельца/организации (`/{username}/-/projects`) |
| `projects_repo` | 14 | Проекты репозитория (`/{username}/{reponame}/projects`) |
| `issues_pulls` | 92 | Ишуи, pull request, комментарии, лейблы, майлстоуны |
| `repo_view` | 1 | Главная страница репозитория |
| `repo_code` | 56 | Код, коммиты, сравнение, ветки, raw/archive/media |
| `repo_files_edit` | 15 | Редактирование файлов и загрузка |
| `repo_branches_tags` | 12 | Ветки и теги |
| `repo_releases` | 15 | Релизы |
| `repo_wiki` | 9 | Wiki |
| `repo_actions` | 16 | Действия репозитория: watch/star/fork/topics/flags |
| `repo_actions_ci` | 23 | Actions репозитория: workflows, runs, artifacts |
| `repo_search` | 3 | Поиск по репозиторию |
| `repo_pages_extra` | 10 | Пакеты и бейджи репозитория |
| `repo_settings` | 23 | Настройки репозитория: основные, ветки, теги, коллаборация |
| `repo_settings_integrations` | 25 | Настройки репозитория: git hooks, вебхуки, ключи, LFS, миграция |
| `repo_settings_actions` | 17 | Настройки репозитория: Actions |
| `admin` | 79 | Администрирование инстанса |

## 3. Как браузер обращается к Forgejo

### 3.1 Сессия и cookie

- Браузерная аутентификация основана на cookie сессии (`session` по умолчанию,
  имя настраивается `session.COOKIE_NAME`). Cookie выставляется `HttpOnly`,
  `SameSite=Lax` по умолчанию (`modules/setting/session.go`), `Secure` — по
  настройке.
- Для HTML-страниц неавторизованный запрос обычно получает `302` на
  `/user/login` (с сохранением `redirect_to` в cookie); для AJAX/JSON-маршрутов
  возможен `401`/`403`/JSON-ошибка, а `/user/events` для неавторизованного
  клиента отдаёт событие `close` с данными `unauthorized` в SSE-потоке.
- В браузере `fetch`/EventSource автоматически отправляют cookie; JS-обёртка
  `web_src/js/modules/fetch.js` использует нативный `fetch` и передаёт
  `FormData`/`URLSearchParams` как есть, а объекты/массивы — как JSON
  (`Content-Type: application/json`).

### 3.2 Защита от cross-origin запросов (важно: это не `_csrf`)

В Forgejo 17.0.4 нет скрытого поля или токена `_csrf`. В `web.go:249-313`
используется стандартный `http.NewCrossOriginProtection()` (сборка на Go 1.26,
`go.mod`: `go 1.26.0`):

- для небезопасных методов (`POST`, `PUT`, `DELETE`, `PATCH`) на маршрутах с
  `verifyAuthWithOptions` (кроме `DisableCSRF`/`ignoreCSRF`) выполняется
  `crossOriginProtection.Check(req)`;
- запрос с `Sec-Fetch-Site: same-origin` (или `none`) проходит; при отсутствии
  `Sec-Fetch-Site` проверяется `Origin`: если его нет (не-браузерный клиент)
  или его host совпадает с `Host`, запрос проходит; иначе возвращается `403`
  с текстом вида
  `cross-origin request detected from Sec-Fetch-Site header` или
  `cross-origin request detected, and/or browser is out of date...`
  (см. `tests/integration/csrf_test.go`);
- `ignoreCSRF` (`DisableCSRF: true`) установлен только на отдельных
  не-UI маршрутах: Git HTTP, Git LFS, OAuth token/keys/introspect,
  `/login/oauth/userinfo`.

Практическое следствие для web-адаптера FEA: при запросах от имени сессии к
`POST`/`PUT`/`DELETE` нужно отправлять сохранённую cookie и заголовок
`Sec-Fetch-Site: same-origin` (либо корректный `Origin`, совпадающий с
базовым URL Forgejo). Токен `_csrf` получать и подставлять не нужно.
Документы FEA (`README.md`, `docs/architecture.md`, `docs/security.md`,
`docs/forgejo-notes.md`) приведены в соответствие с этим механизмом.

### 3.3 Способы вызова из браузера

- **HTML-формы** (`method="post"`): `application/x-www-form-urlencoded` или
  `multipart/form-data`; многие формы имеют класс `form-fetch-action` и
  отправляются через `fetch` с последующим редиректом/перезагрузкой.
- **htmx** (`web_src/js/htmx.js`, атрибуты `hx-get`, `hx-post`, `hx-vals`,
  `hx-target`, `hx-swap`): фрагменты HTML для досок, комментариев, просмотра
  PR, поиска wiki, модерации и т.п.
- **JS `fetch`/`data-url`** (`data-action="update"`,
  `data-update-url`, `.link-action`, `.delete-button`, `updateIssuesMeta`):
  JSON или `URLSearchParams`, обычно с ответом `{"ok":true}` или редиректом.
- **Dropzone/загрузки**: `data-upload-url`, ответы JSON с UUID вложений.
- **SSE**: `ANY /user/events` (`events.Events`) — `text/event-stream`,
  ping каждые 30 секунд, `close unauthorized` для неавторизованных; также
  используется fallback-опрос `/notifications/new`.
- **Редирект после fetch**: `POST /-/fetch-redirect` с полем формы
  `redirect` — обход ограничений `location`/hash после AJAX-мутаций.

### 3.4 Условные и конфигурационные маршруты

Часть маршрутов регистрируется только при включённых опциях:
`API.EnableSwagger`, `LFS.StartServer`, `Actions.Enabled`, `Packages.Enabled`,
`OAuth2.Enabled`, `Service.EnableCaptcha`, `Metrics.Enabled`,
`Repository.DisableForks`, `Repository.DisableStars`, `Moderation.Enabled`,
`Federation.Enabled`, `EnableFeed`, `Badges.Enabled`, а также в не-prod
режиме (`/-/demo/*`). В каталоге они присутствуют независимо от текущей
конфигурации инстанса.

## 4. Целевые маршруты для FEA: проекты и ишуи

### 4.1 Проекты владельца/организации (`/{username}/-/projects`)

`{username}` может быть как организацией, так и пользователем; для проектов
организации это именно браузерный путь, а не `/api/v1/orgs/{org}/projects`.

| Метод | Путь | Handler | Назначение / тело |
|---|---|---|---|
| `GET` | `/{username}/-/projects` | `org.Projects` | HTML-список проектов; query: `state=open\|closed`, `q`, `sort`, `page` |
| `GET` | `/{username}/-/projects/{id}` | `org.ViewProject` | HTML-доска проекта: колонки и ишуи |
| `GET` | `/{username}/-/projects/new` | `org.RenderNewProject` | HTML-форма создания проекта |
| `POST` | `/{username}/-/projects/new` | `org.CreateProject` | форма: `title`, `content`, `template_type`, `card_type`; редирект |
| `GET` | `/{username}/-/projects/{id}/edit` | `org.RenderEditProject` | HTML-форма редактирования проекта |
| `POST` | `/{username}/-/projects/{id}/edit` | `org.EditProjectPost` | форма `CreateProjectForm`; редирект |
| `POST` | `/{username}/-/projects/{id}/delete` | `org.DeleteProject` | удаление проекта, JSON-редирект |
| `POST` | `/{username}/-/projects/{id}/open` / `close` | `org.ChangeProjectStatus` | смена статуса, JSON-редирект на проект/список |
| `POST` | `/{username}/-/projects/{id}` | `org.CreateColumnInProject` | создать колонку: `title` (обяз., ≤100), `color` (≤7) |
| `POST` | `/{username}/-/projects/{id}/move` | `project.MoveColumns` | JSON `{"columns":[{"columnID":..,"sorting":..}]}` |
| `PUT` | `/{username}/-/projects/{id}/{columnID}` | `org.EditProjectColumn` | JSON/форма: `title`, `color`, `sorting` |
| `DELETE` | `/{username}/-/projects/{id}/{columnID}` | `org.DeleteProjectColumn` | удалить колонку |
| `POST` | `/{username}/-/projects/{id}/{columnID}/default` | `org.SetDefaultProjectColumn` | сделать колонку колонкой по умолчанию |
| `POST` | `/{username}/-/projects/{id}/{columnID}/move` | `org.MoveIssues` | JSON `{"issues":[{"issueID":..,"sorting":..}]}` |

Успешные AJAX-мутации колонок/перемещений возвращают `200` и JSON
`{"ok":true}` (`Context.JSONOK`). Ошибка прав — `403` JSON с `message`.

### 4.2 Проекты репозитория (`/{username}/{reponame}/projects`)

| Метод | Путь | Handler | Назначение / тело |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/projects` | `repo.Projects` | HTML-список проектов репозитория; query: `state`, `q`, `sort`, `page` |
| `GET` | `/{username}/{reponame}/projects/{id}` | `repo.ViewProject` | HTML-доска проекта репозитория |
| `GET` | `/{username}/{reponame}/projects/new` | `repo.RenderNewProject` | HTML-форма создания |
| `POST` | `/{username}/{reponame}/projects/new` | `repo.CreateProject` | форма `CreateProjectForm`; редирект |
| `POST` | `/{username}/{reponame}/projects/{id}` | `repo.CreateColumnInProject` | создать колонку: `title`, `color` |
| `POST` | `/{username}/{reponame}/projects/{id}/move` | `project.MoveColumns` | JSON `columns[]` |
| `POST` | `/{username}/{reponame}/projects/{id}/delete` | `repo.DeleteProject` | удалить проект |
| `GET` | `/{username}/{reponame}/projects/{id}/edit` | `repo.RenderEditProject` | форма редактирования |
| `POST` | `/{username}/{reponame}/projects/{id}/edit` | `repo.EditProjectPost` | сохранить проект; редирект |
| `POST` | `/{username}/{reponame}/projects/{id}/open` / `close` | `repo.ChangeProjectStatus` | смена статуса |
| `PUT` | `/{username}/{reponame}/projects/{id}/{columnID}` | `repo.EditProjectColumn` | изменить колонку (`title`, `color`, `sorting`) |
| `DELETE` | `/{username}/{reponame}/projects/{id}/{columnID}` | `repo.DeleteProjectColumn` | удалить колонку |
| `POST` | `/{username}/{reponame}/projects/{id}/{columnID}/default` | `repo.SetDefaultProjectColumn` | колонка по умолчанию |
| `POST` | `/{username}/{reponame}/projects/{id}/{columnID}/move` | `repo.MoveIssues` | JSON `issues[]` |

Доступ к проектам репозитория дополнительно требует unit `Projects`
(`repo.MustEnableProjects`, `reqRepoProjectsReader`/`reqRepoProjectsWriter`).

### 4.3 Добавление и удаление ишуя/PR из проекта

| Метод | Путь | Handler | Middleware/права |
|---|---|---|---|
| `POST` | `/{username}/{reponame}/{issues\|pulls}/projects` | `repo.UpdateIssueProject` | `reqSignIn`, `reqRepoIssuesOrPullsWriter`, `context.EnsureOrg()`, `reqRepoOrOwnerProjectReader` |

Браузерный UI (`templates/repo/issue/view_content/sidebar/projects.tmpl`)
вызывает этот маршрут через `data-action="update"` и
`data-update-url="{$.RepoLink}/issues/projects"`. JS
(`web_src/js/features/repo-issue.js`, `updateIssuesMeta`) отправляет
**`application/x-www-form-urlencoded`** (`URLSearchParams`):

```text
action=&issue_ids=<issueInternalID>[,<issueInternalID>...]&id=<projectID>
```

Особенности handler `repo.UpdateIssueProject` (`routers/web/repo/projects.go:380`):

- `id` читается как `ctx.FormInt64("id")`; `issue_ids` — как
  `ctx.FormString("issue_ids")` через `getActionIssues` (`routers/web/repo/issue.go:2216`),
  то есть это **внутренние ID ишуев через запятую**, а не `number`/`index`;
- `id > 0` — добавить ишуй в проект; колонка не передаётся, ишуй попадает в
  колонку проекта по умолчанию (`IssueAssignOrRemoveProject` с
  `newColumnID = 0` подставляет `GetDefaultColumn`);
- `id` пустой/`0` (а также любое нечисловое значение — `FormInt64` при ошибке
  парсинга возвращает `0`) — удалить ишуй из проекта (`ProjectID == 0` в
  `issueAssignOrRemoveProject`); поле `action` handler не читает;
- `issue_ids` пустой или не содержащий найденных в репозитории ID —
  `getActionIssues` возвращает `nil`/пустой список, цикл не выполняется,
  handler всё равно отвечает `200 {"ok":true}`; нечисловой `issue_ids` даёт
  `500` ещё до цикла (`getActionIssues` вызывает `ctx.ServerError`, после чего
  handler выходит по `ctx.Written()`), чужой репозиторий/недоступный unit —
  `404`;
- если `issue.Project != nil && issue.Project.ID == projectID`, ишуй
  пропускается (no-op);
- при удалении/добавлении создаётся системный комментарий типа
  `CommentTypeProject` (при удалении — только если ишуй ранее был в проекте);
- проект должен быть доступен владельцу репозитория: проекты организации/пользователя
  (`OwnerID` совпадает с владельцем репозитория, `RepoID == 0`) либо проект
  этого же репозитория (`TypeRepository`, `RepoID == repo.ID`); при `id > 0`
  это до handler проверяет middleware `reqRepoOrOwnerProjectReader`
  (`context.ReqProjectIDAssignableToIssue`): отсутствующий проект или
  несоответствие owner/repo — `404`, нехватка прав/unit — `403`;
- внутри handler ошибка `util.ErrPermissionDenied` от
  `IssueAssignOrRemoveProject` **проглатывается** (`continue`), и после цикла
  всё равно возвращается `200 {"ok":true}`; поэтому `200` сам по себе не
  доказывает, что привязка/отвязка произошла;
- ответ при успехе — `200` `{"ok":true}`; при ошибке до цикла или в цикле —
  `403`/`404`/`500` (JSON/HTML в зависимости от контекста).

Пункт UI «clear_projects» (`templates/repo/issue/view_content/sidebar/projects.tmpl`)
— это `.no-select.item` **без** `data-id`. JS `selectItem`
(`web_src/js/features/repo-legacy.js`) для него вызывает
`updateIssuesMeta(url, '', issue_id, $(this).data('id'))`, то есть
`action=''`, `issue_ids=<ID>`, `id=undefined`; `URLSearchParams` превращает
`undefined` в строку `"undefined"`, а `ctx.FormInt64("id")` при ошибке
парсинга возвращает `0` — в итоге ишуй удаляется. Для labels/assignees
используется другой обработчик (`initListSubmits`), который действительно
отправляет `action=clear` и `id=''`. FEA не должен полагаться на эту
случайность: для удаления нужно явно слать `id=0`, а для добавления —
предварительно проверять доступность проекта и внутренние ID ишуев.

Это ключевой gap-маршрут FEA: в 17.0.4 у него нет REST-аналога в `/api/v1`.

### 4.4 Создание ишуя сразу в проекте

Браузерная форма создания ишуя `POST /{username}/{reponame}/issues/new`
(`repo.NewIssuePost`, `routers/web/repo/issue.go:1221`) принимает
`CreateIssueForm` и, среди прочего, скрытое поле `project_id`
(`templates/repo/issue/new_form.tmpl:84`). Если `project_id > 0`, после
создания ишуя вызывается `updateIssueProject(ctx, issue, projectID)`.
`redirect_after_creation=project` перенаправляет на доску проекта. Для FEA
это альтернатива цепочке «создать ишуй через REST API → добавить в проект
через web-маршрут», но она тоже браузерная и не заменяет REST-создание.

### 4.5 Полезные браузерные JSON-эндпоинты для ишуев

- `GET /{username}/{reponame}/{issues|pulls}/{index}/info` →
  `repo.GetIssueInfo` (`routers/web/repo/issue.go:2256`) возвращает
  Forgejo-представление ишуя в JSON (`convert.ToIssue`), включая внутренний
  `id`, `number`, `title`, `body`, `state` и т.д. Полезен, чтобы получить
  внутренний `id` ишуя для `POST .../issues/projects` по известному
  `owner/repo#index` без парсинга HTML.
- `POST /{username}/{reponame}/{issues|pulls}/labels`,
  `/milestone`, `/assignee`, `/status`, `/title`, `/content`,
  `/comments`, `/lock`, `/unlock`, `/delete` и др. — остальные браузерные
  AJAX-мутации ишуев/PR. Для большинства из них в Forgejo есть официальный
  REST API (`/api/v1/repos/{owner}/{repo}/issues/...`), поэтому FEA
  должен предпочитать его, а не web-адаптер.

### 4.6 Gap-анализ для FEA

1. **Проекты и доски полностью отсутствуют в `/api/v1` 17.0.4.** Доступны
   только браузерные HTML-страницы и AJAX-маршруты из пп. 4.1–4.3:
   - список/просмотр проектов — HTML (`GET .../projects`, `GET .../projects/{id}`),
     JSON-списка проектов нет; для DTO FEA потребуется либо HTML-парсинг,
     либо отдельное чтение данных (что вне рамок web-адаптера), либо
     переключение на upstream Project API после обновления Forgejo;
   - CRUD проекта/колонок и перемещения — браузерные формы/JSON-маршруты;
   - привязка ишуя к проекту — `POST .../{issues|pulls}/projects`
     с `id` и `issue_ids`.
2. **Права.** Web-маршрут привязки требует сессию с правом записи в
   issues/pulls репозитория и доступом к проекту; отдельного scope
   «только добавить в проект» нет. Поэтому FEA должен проверять собственное
   право `project.issue.add` до вызова, а бот-аккаунту выдавать минимальную
   роль (unit Issues/Pulls и Projects, без кода/админки).
3. **Нагрузка, побочные эффекты и контроль результата.** `UpdateIssueProject`
   создаёт системный комментарий в ишуе и меняет `project_issue`; при
   повторной привязке в тот же проект — no-op. При этом `200 {"ok":true}`
   не является подтверждением изменения: он возвращается и при пустом
   `issue_ids`, и при несуществующих ID, и при проглоченной
   `ErrPermissionDenied`. FEA должен сам валидировать вход (проект и
   внутренние ID ишуев через `GET .../{issues|pulls}/{index}/info` или
   официальный API) и при необходимости проверять результат отдельным
   чтением; это нужно учитывать в идемпотентности и аудите.
4. **Формат запроса.** Для `POST .../projects` нужен
   `application/x-www-form-urlencoded` (`id`, `issue_ids`), а не JSON; для
   колонок/перемещений — JSON (`web.Bind`/`json.Decoder`). Нечисловой `id`
   трактуется как `0` (удаление), поэтому адаптер должен сам формировать тело
   из строго проверенных целых чисел и не пропускать `undefined`/пустые
   значения.
5. **Cross-origin защита.** В 17.0.4 нет `_csrf`-токена: для мутаций
   web-адаптер должен отправлять cookie и `Sec-Fetch-Site: same-origin` (или
   совпадающий `Origin`). Документы FEA обновлены под этот механизм (это не
   меняет решение хранить cookie в зашифрованном виде).
6. **Обновление Forgejo.** В upstream уже есть Project API (`/projects/...`,
   scope `read:project`/`write:project`, PR #14723/#15145). После обновления
   инстанса операции проекта нужно перевести на официальный API и отключить
   соответствующие web-маршруты адаптера.

## 5. Полный каталог маршрутов

Ниже все 750 записей. Для helper-closure строки `605–632` —
это строки определений в `web.go`; маршрут реально доступен под каждым из
префиксов, перечисленных в разделе 1.

### Сервисные маршруты, статика, Swagger UI, demo

Категория `service`, маршрутов: **41**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/` | `Home` | `routers/web/web.go:639` |
| `HEAD` | `/` | `misc.DummyOK` | `routers/web/web.go:363` |
| `*` | `/-/demo` | `demo.List` | `routers/web/web.go:1881` |
| `GET` | `/-/demo/error/{errcode}` | `demo.ErrorPage` | `routers/web/web.go:1884` |
| `*` | `/-/demo/fetch-action-test` | `demo.FetchActionTest` | `routers/web/web.go:1882` |
| `*` | `/-/demo/{sub}` | `demo.Tmpl` | `routers/web/web.go:1883` |
| `POST` | `/-/fetch-redirect` | `common.FetchRedirectDelegate` | `routers/init.go:184` |
| `GET` | `/.well-known/*` | `public.FileHandlerFunc()` | `routers/web/web.go:650` |
| `HEAD` | `/.well-known/*` | `public.FileHandlerFunc()` | `routers/web/web.go:650` |
| `GET` | `/.well-known/change-password` | `<inline>` | `routers/web/web.go:647` |
| `GET` | `/.well-known/nodeinfo` | `NodeInfoLinks` | `routers/web/web.go:644` |
| `GET` | `/.well-known/openid-configuration` | `auth.OIDCWellKnown` | `routers/web/web.go:642` |
| `GET` | `/.well-known/webfinger` | `WebfingerQuery` | `routers/web/web.go:645` |
| `GET` | `/api/forgejo/swagger` | `misc.SwaggerForgejo` | `routers/web/web.go:401` |
| `GET` | `/api/healthz` | `healthcheck.Check` | `routers/web/web.go:395` |
| `GET` | `/api/swagger` | `misc.Swagger` | `routers/web/web.go:400` |
| `GET` | `/apple-touch-icon-precomposed.png` | `misc.StaticRedirect("/assets/img/apple-touch-icon.png")` | `routers/web/web.go:368` |
| `HEAD` | `/apple-touch-icon-precomposed.png` | `misc.StaticRedirect("/assets/img/apple-touch-icon.png")` | `routers/web/web.go:368` |
| `GET` | `/apple-touch-icon.png` | `misc.StaticRedirect("/assets/img/apple-touch-icon.png")` | `routers/web/web.go:367` |
| `HEAD` | `/apple-touch-icon.png` | `misc.StaticRedirect("/assets/img/apple-touch-icon.png")` | `routers/web/web.go:367` |
| `GET` | `/assets/*` | `public.FileHandlerFunc()` | `routers/web/web.go:364` |
| `HEAD` | `/assets/*` | `public.FileHandlerFunc()` | `routers/web/web.go:364` |
| `OPTIONS` | `/assets/*` | `public.FileHandlerFunc()` | `routers/web/web.go:364` |
| `GET` | `/attachments/{uuid}` | `repo.GetAttachment` | `routers/web/web.go:1955` |
| `OPTIONS` | `/attachments/{uuid}` | `repo.GetAttachment` | `routers/web/web.go:1955` |
| `GET` | `/avatars/*` | `resizingHandler("avatars", storage.Avatars, avatar.AllowedResizedAvatarSizes)` | `routers/web/web.go:365` |
| `HEAD` | `/avatars/*` | `resizingHandler("avatars", storage.Avatars, avatar.AllowedResizedAvatarSizes)` | `routers/web/web.go:365` |
| `GET` | `/captcha/*` | `captcha.Server(captcha.StdWidth, captcha.StdHeight).ServeHTTP` | `routers/web/web.go:384` |
| `HEAD` | `/captcha/*` | `captcha.Server(captcha.StdWidth, captcha.StdHeight).ServeHTTP` | `routers/web/web.go:384` |
| `GET` | `/favicon.ico` | `misc.StaticRedirect("/assets/img/favicon.png")` | `routers/web/web.go:369` |
| `HEAD` | `/favicon.ico` | `misc.StaticRedirect("/assets/img/favicon.png")` | `routers/web/web.go:369` |
| `GET` | `/manifest.json` | `misc.ManifestJSON` | `routers/web/web.go:393` |
| `HEAD` | `/manifest.json` | `misc.ManifestJSON` | `routers/web/web.go:393` |
| `GET` | `/metrics` | `Metrics` | `routers/web/web.go:389` |
| `GET` | `/repo-avatars/*` | `resizingHandler("repo-avatars", storage.RepoAvatars, avatar.AllowedResizedAvatarSizes)` | `routers/web/web.go:366` |
| `HEAD` | `/repo-avatars/*` | `resizingHandler("repo-avatars", storage.RepoAvatars, avatar.AllowedResizedAvatarSizes)` | `routers/web/web.go:366` |
| `GET` | `/robots.txt` | `misc.RobotsTxt` | `routers/web/web.go:392` |
| `HEAD` | `/robots.txt` | `misc.RobotsTxt` | `routers/web/web.go:392` |
| `GET` | `/sitemap.xml` | `HomeSitemap` | `routers/web/web.go:640` |
| `GET` | `/ssh_info` | `misc.SSHInfo` | `routers/web/web.go:394` |
| `GET` | `/swagger.v1.json` | `SwaggerV1Json` | `routers/web/web.go:1876` |

### Git smart HTTP и Git LFS (не браузерный UI)

Категория `git_lfs`, маршрутов: **32**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/HEAD` | `repo.GetTextFile("HEAD")` | `routers/web/githttp.go:33` |
| `OPTIONS` | `/HEAD` | `repo.GetTextFile("HEAD")` | `routers/web/githttp.go:33` |
| `POST` | `/git-receive-pack` | `repo.ServiceReceivePack` | `routers/web/githttp.go:31` |
| `OPTIONS` | `/git-receive-pack` | `repo.ServiceReceivePack` | `routers/web/githttp.go:31` |
| `POST` | `/git-upload-pack` | `repo.ServiceUploadPack` | `routers/web/githttp.go:30` |
| `OPTIONS` | `/git-upload-pack` | `repo.ServiceUploadPack` | `routers/web/githttp.go:30` |
| `GET` | `/info/refs` | `repo.GetInfoRefs` | `routers/web/githttp.go:32` |
| `OPTIONS` | `/info/refs` | `repo.GetInfoRefs` | `routers/web/githttp.go:32` |
| `GET` | `/objects/info/alternates` | `repo.GetTextFile("objects/info/alternates")` | `routers/web/githttp.go:34` |
| `OPTIONS` | `/objects/info/alternates` | `repo.GetTextFile("objects/info/alternates")` | `routers/web/githttp.go:34` |
| `GET` | `/objects/info/http-alternates` | `repo.GetTextFile("objects/info/http-alternates")` | `routers/web/githttp.go:35` |
| `OPTIONS` | `/objects/info/http-alternates` | `repo.GetTextFile("objects/info/http-alternates")` | `routers/web/githttp.go:35` |
| `GET` | `/objects/info/packs` | `repo.GetInfoPacks` | `routers/web/githttp.go:36` |
| `OPTIONS` | `/objects/info/packs` | `repo.GetInfoPacks` | `routers/web/githttp.go:36` |
| `GET` | `/objects/info/{file:[^/]*}` | `repo.GetTextFile("")` | `routers/web/githttp.go:37` |
| `OPTIONS` | `/objects/info/{file:[^/]*}` | `repo.GetTextFile("")` | `routers/web/githttp.go:37` |
| `GET` | `/objects/pack/pack-{file:[0-9a-f]{40,64}}.idx` | `repo.GetIdxFile` | `routers/web/githttp.go:40` |
| `OPTIONS` | `/objects/pack/pack-{file:[0-9a-f]{40,64}}.idx` | `repo.GetIdxFile` | `routers/web/githttp.go:40` |
| `GET` | `/objects/pack/pack-{file:[0-9a-f]{40,64}}.pack` | `repo.GetPackFile` | `routers/web/githttp.go:39` |
| `OPTIONS` | `/objects/pack/pack-{file:[0-9a-f]{40,64}}.pack` | `repo.GetPackFile` | `routers/web/githttp.go:39` |
| `GET` | `/objects/{head:[0-9a-f]{2}}/{hash:[0-9a-f]{38,62}}` | `repo.GetLooseObject` | `routers/web/githttp.go:38` |
| `OPTIONS` | `/objects/{head:[0-9a-f]{2}}/{hash:[0-9a-f]{38,62}}` | `repo.GetLooseObject` | `routers/web/githttp.go:38` |
| `*` | `/{username}/{reponame}/info/lfs/*` | `<inline>` | `routers/web/web.go:1909` |
| `GET` | `/{username}/{reponame}/info/lfs/locks` | `lfs.GetListLockHandler` | `routers/web/web.go:1904` |
| `POST` | `/{username}/{reponame}/info/lfs/locks` | `lfs.PostLockHandler` | `routers/web/web.go:1905` |
| `POST` | `/{username}/{reponame}/info/lfs/locks/verify` | `lfs.VerifyLockHandler` | `routers/web/web.go:1906` |
| `POST` | `/{username}/{reponame}/info/lfs/locks/{lid}/unlock` | `lfs.UnLockHandler` | `routers/web/web.go:1907` |
| `POST` | `/{username}/{reponame}/info/lfs/objects/batch` | `lfs.BatchHandler` | `routers/web/web.go:1898` |
| `GET` | `/{username}/{reponame}/info/lfs/objects/{oid}` | `lfs.DownloadHandler` | `routers/web/web.go:1901` |
| `GET` | `/{username}/{reponame}/info/lfs/objects/{oid}/{filename}` | `lfs.DownloadHandler` | `routers/web/web.go:1900` |
| `PUT` | `/{username}/{reponame}/info/lfs/objects/{oid}/{size}` | `lfs.UploadHandler` | `routers/web/web.go:1899` |
| `POST` | `/{username}/{reponame}/info/lfs/verify` | `lfs.VerifyHandler` | `routers/web/web.go:1902` |

### Аутентификация, регистрация, 2FA/WebAuthn, OAuth/OIDC

Категория `auth`, маршрутов: **42**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `POST` | `/login/oauth/access_token` | `auth.AccessTokenOAuth` | `routers/web/web.go:732` |
| `OPTIONS` | `/login/oauth/access_token` | `auth.AccessTokenOAuth` | `routers/web/web.go:732` |
| `GET` | `/login/oauth/authorize` | `auth.AuthorizeOAuth` | `routers/web/web.go:725` |
| `POST` | `/login/oauth/authorize` | `auth.AuthorizeOAuth` | `routers/web/web.go:728` |
| `POST` | `/login/oauth/grant` | `auth.GrantApplicationOAuth` | `routers/web/web.go:726` |
| `POST` | `/login/oauth/introspect` | `auth.IntrospectOAuth` | `routers/web/web.go:734` |
| `OPTIONS` | `/login/oauth/introspect` | `auth.IntrospectOAuth` | `routers/web/web.go:734` |
| `GET` | `/login/oauth/keys` | `auth.OIDCKeys` | `routers/web/web.go:733` |
| `OPTIONS` | `/login/oauth/keys` | `auth.OIDCKeys` | `routers/web/web.go:733` |
| `GET` | `/login/oauth/userinfo` | `auth.InfoOAuth` | `routers/web/web.go:433` |
| `POST` | `/login/oauth/userinfo` | `auth.InfoOAuth` | `routers/web/web.go:433` |
| `OPTIONS` | `/login/oauth/userinfo` | `auth.InfoOAuth` | `routers/web/web.go:433` |
| `GET` | `/user/activate` | `auth.Activate` | `routers/web/web.go:871` |
| `POST` | `/user/activate` | `auth.ActivatePost` | `routers/web/web.go:872` |
| `*` | `/user/activate_email` | `auth.ActivateEmail` | `routers/web/web.go:873` |
| `GET` | `/user/forgot_password` | `auth.ForgotPasswd` | `routers/web/web.go:877` |
| `POST` | `/user/forgot_password` | `auth.ForgotPasswdPost` | `routers/web/web.go:878` |
| `GET` | `/user/link_account` | `auth.LinkAccount` | `routers/web/web.go:705` |
| `POST` | `/user/link_account_signin` | `auth.LinkAccountPostSignIn` | `routers/web/web.go:706` |
| `POST` | `/user/link_account_signup` | `auth.LinkAccountPostRegister` | `routers/web/web.go:707` |
| `GET` | `/user/login` | `auth.SignIn` | `routers/web/web.go:685` |
| `POST` | `/user/login` | `auth.SignInPost` | `routers/web/web.go:687` |
| `GET` | `/user/login/openid` | `auth.SignInOpenID` | `routers/web/web.go:690` |
| `POST` | `/user/login/openid` | `auth.SignInOpenIDPost` | `routers/web/web.go:691` |
| `POST` | `/user/logout` | `auth.SignOut` | `routers/web/web.go:879` |
| `GET` | `/user/oauth2/{provider}` | `auth.SignInOAuth` | `routers/web/web.go:884` |
| `GET` | `/user/oauth2/{provider}/callback` | `auth.SignInOAuthCallback` | `routers/web/web.go:885` |
| `GET` | `/user/openid/connect` | `auth.ConnectOpenID` | `routers/web/web.go:695` |
| `POST` | `/user/openid/connect` | `auth.ConnectOpenIDPost` | `routers/web/web.go:696` |
| `GET` | `/user/openid/register` | `openIDSignUpEnabled` | `routers/web/web.go:699` |
| `POST` | `/user/openid/register` | `auth.RegisterOpenIDPost` | `routers/web/web.go:700` |
| `GET` | `/user/recover_account` | `auth.ResetPasswd` | `routers/web/web.go:875` |
| `POST` | `/user/recover_account` | `auth.ResetPasswdPost` | `routers/web/web.go:876` |
| `GET` | `/user/sign_up` | `auth.SignUp` | `routers/web/web.go:703` |
| `POST` | `/user/sign_up` | `auth.SignUpPost` | `routers/web/web.go:704` |
| `GET` | `/user/two_factor` | `auth.TwoFactor` | `routers/web/web.go:709` |
| `POST` | `/user/two_factor` | `auth.TwoFactorPost` | `routers/web/web.go:710` |
| `GET` | `/user/two_factor/scratch` | `auth.TwoFactorScratch` | `routers/web/web.go:711` |
| `POST` | `/user/two_factor/scratch` | `auth.TwoFactorScratchPost` | `routers/web/web.go:712` |
| `GET` | `/user/webauthn` | `auth.WebAuthn` | `routers/web/web.go:715` |
| `GET` | `/user/webauthn/assertion` | `auth.WebAuthnLoginAssertion` | `routers/web/web.go:716` |
| `POST` | `/user/webauthn/assertion` | `auth.WebAuthnLoginAssertionPost` | `routers/web/web.go:717` |

### Пользовательская сессия, SSE, stopwatch, поиск кандидатов

Категория `user_aux`, маршрутов: **5**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/user/avatar/{username}/{size}` | `user.AvatarByUserName` | `routers/web/web.go:874` |
| `*` | `/user/events` | `events.Events` | `routers/web/web.go:721` |
| `GET` | `/user/search_candidates` | `user.SearchCandidates` | `routers/web/web.go:882` |
| `GET` | `/user/stopwatches` | `user.GetStopwatches` | `routers/web/web.go:881` |
| `GET` | `/user/task/{task}` | `user.TaskStatus` | `routers/web/web.go:880` |

### Уведомления

Категория `notifications`, маршрутов: **6**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/notifications` | `user.Notifications` | `routers/web/web.go:1867` |
| `GET` | `/notifications/new` | `user.NewAvailable` | `routers/web/web.go:1872` |
| `POST` | `/notifications/purge` | `user.NotificationPurgePost` | `routers/web/web.go:1871` |
| `POST` | `/notifications/status` | `user.NotificationStatusPost` | `routers/web/web.go:1870` |
| `GET` | `/notifications/subscriptions` | `user.NotificationSubscriptions` | `routers/web/web.go:1868` |
| `GET` | `/notifications/watching` | `user.NotificationWatching` | `routers/web/web.go:1869` |

### Публичный профиль пользователя

Категория `user_profile`, маршрутов: **3**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/avatar/{hash}` | `user.AvatarByEmailHash` | `routers/web/web.go:890` |
| `GET` | `/{username}` | `user.UsernameSubRoute` | `routers/web/web.go:1022` |
| `POST` | `/{username}` | `user.Action` | `routers/web/web.go:1025` |

### Профиль: пакеты и поиск по коду

Категория `user_profile_aux`, маршрутов: **8**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/-/code` | `user.CodeSearch` | `routers/web/web.go:1252` |
| `GET` | `/{username}/-/packages` | `user.ListPackages` | `routers/web/web.go:1202` |
| `GET` | `/{username}/-/packages/{type}/{name}` | `user.RedirectToLastVersion` | `routers/web/web.go:1204` |
| `GET` | `/{username}/-/packages/{type}/{name}/versions` | `user.ListPackageVersions` | `routers/web/web.go:1205` |
| `GET` | `/{username}/-/packages/{type}/{name}/{version}` | `user.ViewPackageVersion` | `routers/web/web.go:1207` |
| `GET` | `/{username}/-/packages/{type}/{name}/{version}/files/{fileid}` | `user.DownloadPackageFile` | `routers/web/web.go:1208` |
| `GET` | `/{username}/-/packages/{type}/{name}/{version}/settings` | `user.PackageSettings` | `routers/web/web.go:1210` |
| `POST` | `/{username}/-/packages/{type}/{name}/{version}/settings` | `user.PackageSettingsPost` | `routers/web/web.go:1211` |

### Настройки пользователя: профиль, аккаунт, внешний вид

Категория `user_settings`, маршрутов: **16**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/user/settings` | `user_setting.Profile` | `routers/web/web.go:739` |
| `POST` | `/user/settings` | `user_setting.ProfilePost` | `routers/web/web.go:740` |
| `GET` | `/user/settings/account` | `user_setting.Account` | `routers/web/web.go:746` |
| `POST` | `/user/settings/account` | `user_setting.AccountPost` | `routers/web/web.go:746` |
| `POST` | `/user/settings/account/delete` | `user_setting.DeleteAccount` | `routers/web/web.go:749` |
| `POST` | `/user/settings/account/email` | `user_setting.EmailPost` | `routers/web/web.go:747` |
| `POST` | `/user/settings/account/email/delete` | `user_setting.DeleteEmail` | `routers/web/web.go:748` |
| `GET` | `/user/settings/appearance` | `user_setting.Appearance` | `routers/web/web.go:752` |
| `POST` | `/user/settings/appearance/hidden_comments` | `user_setting.UpdateUserHiddenComments` | `routers/web/web.go:755` |
| `POST` | `/user/settings/appearance/hints` | `user_setting.UpdateUserHints` | `routers/web/web.go:754` |
| `POST` | `/user/settings/appearance/language` | `user_setting.UpdateUserLang` | `routers/web/web.go:753` |
| `POST` | `/user/settings/appearance/theme` | `user_setting.UpdateUIThemePost` | `routers/web/web.go:756` |
| `POST` | `/user/settings/avatar` | `user_setting.AvatarPost` | `routers/web/web.go:743` |
| `POST` | `/user/settings/avatar/delete` | `user_setting.DeleteAvatar` | `routers/web/web.go:744` |
| `GET` | `/user/settings/change_password` | `auth.MustChangePassword` | `routers/web/web.go:741` |
| `POST` | `/user/settings/change_password` | `auth.MustChangePasswordPost` | `routers/web/web.go:742` |

### Настройки пользователя: безопасность, 2FA, WebAuthn, OpenID

Категория `user_settings_security`, маршрутов: **14**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/user/settings/security` | `security.Security` | `routers/web/web.go:759` |
| `POST` | `/user/settings/security/account_link` | `security.DeleteAccountLink` | `routers/web/web.go:778` |
| `POST` | `/user/settings/security/openid` | `security.OpenIDPost` | `routers/web/web.go:774` |
| `POST` | `/user/settings/security/openid/delete` | `security.DeleteOpenID` | `routers/web/web.go:775` |
| `POST` | `/user/settings/security/openid/toggle_visibility` | `security.ToggleOpenIDVisibility` | `routers/web/web.go:776` |
| `POST` | `/user/settings/security/two_factor/disable` | `security.DisableTwoFactor` | `routers/web/web.go:762` |
| `GET` | `/user/settings/security/two_factor/enroll` | `security.EnrollTwoFactor` | `routers/web/web.go:763` |
| `POST` | `/user/settings/security/two_factor/enroll` | `security.EnrollTwoFactorPost` | `routers/web/web.go:764` |
| `GET` | `/user/settings/security/two_factor/reenroll` | `security.ReenrollTwoFactor` | `routers/web/web.go:765` |
| `POST` | `/user/settings/security/two_factor/reenroll` | `security.ReenrollTwoFactorPost` | `routers/web/web.go:766` |
| `POST` | `/user/settings/security/two_factor/regenerate_scratch` | `security.RegenerateScratchTwoFactor` | `routers/web/web.go:761` |
| `POST` | `/user/settings/security/webauthn/delete` | `security.WebauthnDelete` | `routers/web/web.go:771` |
| `POST` | `/user/settings/security/webauthn/register` | `security.WebauthnRegisterPost` | `routers/web/web.go:770` |
| `POST` | `/user/settings/security/webauthn/request_register` | `security.WebAuthnRegister` | `routers/web/web.go:769` |

### Настройки пользователя: OAuth2, токены, ключи, пакеты, блокировки

Категория `user_settings_apps`, маршрутов: **32**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/user/settings/applications` | `user_setting.Applications` | `routers/web/web.go:801` |
| `POST` | `/user/settings/applications/oauth2` | `user_setting.OAuthApplicationsPost` | `routers/web/web.go:787` |
| `GET` | `/user/settings/applications/oauth2/{id}` | `user_setting.OAuth2ApplicationShow` | `routers/web/web.go:784` |
| `POST` | `/user/settings/applications/oauth2/{id}` | `user_setting.OAuthApplicationsEdit` | `routers/web/web.go:785` |
| `POST` | `/user/settings/applications/oauth2/{id}/delete` | `user_setting.DeleteOAuth2Application` | `routers/web/web.go:788` |
| `POST` | `/user/settings/applications/oauth2/{id}/regenerate_secret` | `user_setting.OAuthApplicationsRegenerateSecret` | `routers/web/web.go:786` |
| `POST` | `/user/settings/applications/oauth2/{id}/revoke/{grantId}` | `user_setting.RevokeOAuth2Grant` | `routers/web/web.go:789` |
| `POST` | `/user/settings/applications/tokens/delete` | `user_setting.DeleteAccessToken` | `routers/web/web.go:797` |
| `GET` | `/user/settings/applications/tokens/new` | `user_setting.AccessTokenCreate` | `routers/web/web.go:795` |
| `POST` | `/user/settings/applications/tokens/new` | `user_setting.AccessTokenCreatePost` | `routers/web/web.go:796` |
| `POST` | `/user/settings/applications/tokens/regenerate` | `user_setting.RegenerateAccessToken` | `routers/web/web.go:798` |
| `GET` | `/user/settings/authorized-integrations` | `user_setting.ListAuthorizedIntegrations` | `routers/web/web.go:814` |
| `POST` | `/user/settings/authorized-integrations/delete` | `user_setting.DeleteAuthorizedIntegration` | `routers/web/web.go:813` |
| `GET` | `/user/settings/authorized-integrations/{ui}/new` | `user_setting.NewAuthorizedIntegration` | `routers/web/web.go:807` |
| `POST` | `/user/settings/authorized-integrations/{ui}/new` | `user_setting.NewAuthorizedIntegrationPost` | `routers/web/web.go:808` |
| `GET` | `/user/settings/authorized-integrations/{ui}/{id}` | `user_setting.EditAuthorizedIntegration` | `routers/web/web.go:810` |
| `POST` | `/user/settings/authorized-integrations/{ui}/{id}` | `user_setting.EditAuthorizedIntegrationPost` | `routers/web/web.go:811` |
| `GET` | `/user/settings/blocked_users` | `user_setting.BlockedUsers` | `routers/web/web.go:864` |
| `POST` | `/user/settings/blocked_users/unblock` | `user_setting.UnblockUser` | `routers/web/web.go:865` |
| `GET` | `/user/settings/keys` | `user_setting.Keys` | `routers/web/web.go:817` |
| `POST` | `/user/settings/keys` | `user_setting.KeysPost` | `routers/web/web.go:818` |
| `POST` | `/user/settings/keys/delete` | `user_setting.DeleteKey` | `routers/web/web.go:819` |
| `GET` | `/user/settings/packages` | `user_setting.Packages` | `routers/web/web.go:821` |
| `POST` | `/user/settings/packages/cargo/initialize` | `user_setting.InitializeCargoIndex` | `routers/web/web.go:834` |
| `POST` | `/user/settings/packages/cargo/rebuild` | `user_setting.RebuildCargoIndex` | `routers/web/web.go:835` |
| `POST` | `/user/settings/packages/chef/regenerate_keypair` | `user_setting.RegenerateChefKeyPair` | `routers/web/web.go:837` |
| `GET` | `/user/settings/packages/rules/add` | `user_setting.PackagesRuleAdd` | `routers/web/web.go:824` |
| `POST` | `/user/settings/packages/rules/add` | `user_setting.PackagesRuleAddPost` | `routers/web/web.go:825` |
| `GET` | `/user/settings/packages/rules/{id}` | `user_setting.PackagesRuleEdit` | `routers/web/web.go:828` |
| `POST` | `/user/settings/packages/rules/{id}` | `user_setting.PackagesRuleEditPost` | `routers/web/web.go:829` |
| `GET` | `/user/settings/packages/rules/{id}/preview` | `user_setting.PackagesRulePreview` | `routers/web/web.go:830` |
| `GET` | `/user/settings/storage_overview` | `user_setting.StorageOverview` | `routers/web/web.go:867` |

### Настройки пользователя: Actions (runners, secrets, variables)

Категория `user_settings_actions`, маршрутов: **17**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/user/settings/actions` | `user_setting.RedirectToDefaultSetting` | `routers/web/web.go:841` |
| `GET` | `/user/settings/actions/runners` | `shared_actions.RunnersList` | `routers/web/web.go:623` |
| `GET` | `/user/settings/actions/runners/new` | `shared_actions.RunnerCreate` | `routers/web/web.go:625` |
| `POST` | `/user/settings/actions/runners/new` | `shared_actions.RunnerCreatePost` | `routers/web/web.go:626` |
| `GET` | `/user/settings/actions/runners/reset_registration_token` | `shared_actions.RunnerResetRegistrationToken` | `routers/web/web.go:632` |
| `GET` | `/user/settings/actions/runners/{runnerid}` | `shared_actions.RunnerDetails` | `routers/web/web.go:627` |
| `POST` | `/user/settings/actions/runners/{runnerid}/delete` | `shared_actions.RunnerDeletePost` | `routers/web/web.go:631` |
| `GET` | `/user/settings/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEdit` | `routers/web/web.go:629` |
| `POST` | `/user/settings/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEditPost` | `routers/web/web.go:630` |
| `GET` | `/user/settings/actions/secrets` | `repo_setting.Secrets` | `routers/web/web.go:614` |
| `POST` | `/user/settings/actions/secrets` | `repo_setting.SecretsCreatePost` | `routers/web/web.go:615` |
| `POST` | `/user/settings/actions/secrets/{secret_id}/delete` | `repo_setting.SecretsDeletePost` | `routers/web/web.go:617` |
| `POST` | `/user/settings/actions/secrets/{secret_id}/edit` | `repo_setting.SecretsEditPost` | `routers/web/web.go:616` |
| `GET` | `/user/settings/actions/variables` | `repo_setting.Variables` | `routers/web/web.go:605` |
| `POST` | `/user/settings/actions/variables/new` | `repo_setting.VariableCreate` | `routers/web/web.go:606` |
| `POST` | `/user/settings/actions/variables/{variable_id}/delete` | `repo_setting.VariableDelete` | `routers/web/web.go:608` |
| `POST` | `/user/settings/actions/variables/{variable_id}/edit` | `repo_setting.VariableUpdate` | `routers/web/web.go:607` |

### Настройки пользователя: организация, репозитории, вебхуки

Категория `user_settings_integrations`, маршрутов: **10**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/user/settings/hooks` | `user_setting.Webhooks` | `routers/web/web.go:852` |
| `POST` | `/user/settings/hooks/delete` | `user_setting.DeleteWebhook` | `routers/web/web.go:853` |
| `GET` | `/user/settings/hooks/{id}` | `repo_setting.WebhookEdit` | `routers/web/web.go:857` |
| `POST` | `/user/settings/hooks/{id}` | `repo_setting.WebhookUpdate` | `routers/web/web.go:858` |
| `POST` | `/user/settings/hooks/{id}/replay/{uuid}` | `repo_setting.WebhookReplay` | `routers/web/web.go:859` |
| `GET` | `/user/settings/hooks/{type}/new` | `repo_setting.WebhookNew` | `routers/web/web.go:854` |
| `POST` | `/user/settings/hooks/{type}/new` | `repo_setting.WebhookCreate` | `routers/web/web.go:855` |
| `GET` | `/user/settings/organization` | `user_setting.Organization` | `routers/web/web.go:847` |
| `GET` | `/user/settings/repos` | `user_setting.Repos` | `routers/web/web.go:848` |
| `POST` | `/user/settings/repos/unadopted` | `user_setting.AdoptOrDeleteRepository` | `routers/web/web.go:849` |

### Explore, поиск репозиториев, общие списки ишуев/PR

Категория `explore`, маршрутов: **20**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/explore` | `<inline>` | `routers/web/web.go:654` |
| `GET` | `/explore/code` | `explore.Code` | `routers/web/web.go:662` |
| `GET` | `/explore/organizations` | `explore.Organizations` | `routers/web/web.go:661` |
| `GET` | `/explore/repos` | `explore.Repos` | `routers/web/web.go:657` |
| `GET` | `/explore/repos/sitemap-{idx}.xml` | `explore.Repos` | `routers/web/web.go:658` |
| `GET` | `/explore/topics/search` | `explore.TopicSearch` | `routers/web/web.go:668` |
| `GET` | `/explore/users` | `explore.Users` | `routers/web/web.go:659` |
| `GET` | `/explore/users/sitemap-{idx}.xml` | `explore.Users` | `routers/web/web.go:660` |
| `GET` | `/issues` | `user.Issues` | `routers/web/web.go:671` |
| `GET` | `/issues/search` | `repo.SearchIssues` | `routers/web/web.go:672` |
| `GET` | `/milestones` | `user.Milestones` | `routers/web/web.go:681` |
| `GET` | `/pulls` | `user.Pulls` | `routers/web/web.go:680` |
| `GET` | `/repo/create` | `repo.Create` | `routers/web/web.go:1189` |
| `POST` | `/repo/create` | `repo.CreatePost` | `routers/web/web.go:1190` |
| `GET` | `/repo/fork/{repoid}` | `repo.ForkByID` | `routers/web/web.go:1194` |
| `GET` | `/repo/migrate` | `repo.Migrate` | `routers/web/web.go:1191` |
| `POST` | `/repo/migrate` | `repo.MigratePost` | `routers/web/web.go:1192` |
| `GET` | `/repo/search` | `repo.SearchRepo` | `routers/web/web.go:1196` |
| `GET` | `/report_abuse` | `moderation.NewReport` | `routers/web/web.go:676` |
| `POST` | `/report_abuse` | `moderation.CreatePost` | `routers/web/web.go:677` |

### Организации, команды и членство

Категория `org`, маршрутов: **26**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/org/create` | `org.Create` | `routers/web/web.go:1068` |
| `POST` | `/org/create` | `org.CreatePost` | `routers/web/web.go:1069` |
| `GET` | `/org/invite/{token}` | `org.TeamInvite` | `routers/web/web.go:1073` |
| `POST` | `/org/invite/{token}` | `org.TeamInvitePost` | `routers/web/web.go:1074` |
| `POST` | `/org/invite/{token}/decline` | `org.DeclineTeamInvite` | `routers/web/web.go:1075` |
| `GET` | `/org/{org}/dashboard` | `user.Dashboard` | `routers/web/web.go:1079` |
| `GET` | `/org/{org}/dashboard/{team}` | `user.Dashboard` | `routers/web/web.go:1080` |
| `GET` | `/org/{org}/issues` | `user.Issues` | `routers/web/web.go:1081` |
| `GET` | `/org/{org}/issues/{team}` | `user.Issues` | `routers/web/web.go:1082` |
| `GET` | `/org/{org}/members` | `org.Members` | `routers/web/web.go:1062` |
| `POST` | `/org/{org}/members/action/{action}` | `org.MembersAction` | `routers/web/web.go:1087` |
| `GET` | `/org/{org}/milestones` | `user.Milestones` | `routers/web/web.go:1085` |
| `GET` | `/org/{org}/milestones/{team}` | `user.Milestones` | `routers/web/web.go:1086` |
| `GET` | `/org/{org}/pulls` | `user.Pulls` | `routers/web/web.go:1083` |
| `GET` | `/org/{org}/pulls/{team}` | `user.Pulls` | `routers/web/web.go:1084` |
| `GET` | `/org/{org}/teams` | `org.Teams` | `routers/web/web.go:1088` |
| `GET` | `/org/{org}/teams/-/search` | `org.SearchTeam` | `routers/web/web.go:1100` |
| `GET` | `/org/{org}/teams/new` | `org.NewTeam` | `routers/web/web.go:1105` |
| `POST` | `/org/{org}/teams/new` | `org.NewTeamPost` | `routers/web/web.go:1106` |
| `GET` | `/org/{org}/teams/{team}` | `org.TeamMembers` | `routers/web/web.go:1092` |
| `POST` | `/org/{org}/teams/{team}/action/repo/{action}` | `org.TeamsRepoAction` | `routers/web/web.go:1095` |
| `POST` | `/org/{org}/teams/{team}/action/{action}` | `org.TeamsAction` | `routers/web/web.go:1094` |
| `POST` | `/org/{org}/teams/{team}/delete` | `org.DeleteTeam` | `routers/web/web.go:1109` |
| `GET` | `/org/{org}/teams/{team}/edit` | `org.EditTeam` | `routers/web/web.go:1107` |
| `POST` | `/org/{org}/teams/{team}/edit` | `org.EditTeamPost` | `routers/web/web.go:1108` |
| `GET` | `/org/{org}/teams/{team}/repositories` | `org.TeamRepositories` | `routers/web/web.go:1093` |

### Настройки организации

Категория `org_settings`, маршрутов: **37**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/org/{org}/settings` | `org.Settings` | `routers/web/web.go:1112` |
| `POST` | `/org/{org}/settings` | `org.SettingsPost` | `routers/web/web.go:1113` |
| `GET` | `/org/{org}/settings/applications` | `org.Applications` | `routers/web/web.go:1117` |
| `POST` | `/org/{org}/settings/applications/oauth2` | `org.OAuthApplicationsPost` | `routers/web/web.go:1118` |
| `GET` | `/org/{org}/settings/applications/oauth2/{id}` | `org.OAuth2ApplicationShow` | `routers/web/web.go:1120` |
| `POST` | `/org/{org}/settings/applications/oauth2/{id}` | `org.OAuth2ApplicationEdit` | `routers/web/web.go:1120` |
| `POST` | `/org/{org}/settings/applications/oauth2/{id}/delete` | `org.DeleteOAuth2Application` | `routers/web/web.go:1122` |
| `POST` | `/org/{org}/settings/applications/oauth2/{id}/regenerate_secret` | `org.OAuthApplicationsRegenerateSecret` | `routers/web/web.go:1121` |
| `POST` | `/org/{org}/settings/avatar` | `org.SettingsAvatar` | `routers/web/web.go:1114` |
| `POST` | `/org/{org}/settings/avatar/delete` | `org.SettingsDeleteAvatar` | `routers/web/web.go:1115` |
| `GET` | `/org/{org}/settings/blocked_users` | `org_setting.BlockedUsers` | `routers/web/web.go:1158` |
| `POST` | `/org/{org}/settings/blocked_users/block` | `org_setting.BlockedUsersBlock` | `routers/web/web.go:1159` |
| `POST` | `/org/{org}/settings/blocked_users/unblock` | `org_setting.BlockedUsersUnblock` | `routers/web/web.go:1160` |
| `GET` | `/org/{org}/settings/delete` | `org.SettingsDelete` | `routers/web/web.go:1155` |
| `POST` | `/org/{org}/settings/delete` | `org.SettingsDelete` | `routers/web/web.go:1155` |
| `GET` | `/org/{org}/settings/hooks` | `org.Webhooks` | `routers/web/web.go:1127` |
| `POST` | `/org/{org}/settings/hooks/delete` | `org.DeleteWebhook` | `routers/web/web.go:1128` |
| `GET` | `/org/{org}/settings/hooks/{id}` | `repo_setting.WebhookEdit` | `routers/web/web.go:1132` |
| `POST` | `/org/{org}/settings/hooks/{id}` | `repo_setting.WebhookUpdate` | `routers/web/web.go:1133` |
| `POST` | `/org/{org}/settings/hooks/{id}/replay/{uuid}` | `repo_setting.WebhookReplay` | `routers/web/web.go:1134` |
| `GET` | `/org/{org}/settings/hooks/{type}/new` | `repo_setting.WebhookNew` | `routers/web/web.go:1129` |
| `POST` | `/org/{org}/settings/hooks/{type}/new` | `repo_setting.WebhookCreate` | `routers/web/web.go:1130` |
| `GET` | `/org/{org}/settings/labels` | `org.Labels` | `routers/web/web.go:1139` |
| `POST` | `/org/{org}/settings/labels/delete` | `org.DeleteLabel` | `routers/web/web.go:1142` |
| `POST` | `/org/{org}/settings/labels/edit` | `org.UpdateLabel` | `routers/web/web.go:1141` |
| `POST` | `/org/{org}/settings/labels/initialize` | `org.InitializeLabels` | `routers/web/web.go:1143` |
| `POST` | `/org/{org}/settings/labels/new` | `org.NewLabel` | `routers/web/web.go:1140` |
| `GET` | `/org/{org}/settings/packages` | `org.Packages` | `routers/web/web.go:1165` |
| `POST` | `/org/{org}/settings/packages/cargo/initialize` | `org.InitializeCargoIndex` | `routers/web/web.go:1178` |
| `POST` | `/org/{org}/settings/packages/cargo/rebuild` | `org.RebuildCargoIndex` | `routers/web/web.go:1179` |
| `GET` | `/org/{org}/settings/packages/rules/add` | `org.PackagesRuleAdd` | `routers/web/web.go:1168` |
| `POST` | `/org/{org}/settings/packages/rules/add` | `org.PackagesRuleAddPost` | `routers/web/web.go:1169` |
| `GET` | `/org/{org}/settings/packages/rules/{id}` | `org.PackagesRuleEdit` | `routers/web/web.go:1172` |
| `POST` | `/org/{org}/settings/packages/rules/{id}` | `org.PackagesRuleEditPost` | `routers/web/web.go:1173` |
| `GET` | `/org/{org}/settings/packages/rules/{id}/preview` | `org.PackagesRulePreview` | `routers/web/web.go:1174` |
| `GET` | `/org/{org}/settings/repos` | `org_setting.Repos` | `routers/web/web.go:1146` |
| `GET` | `/org/{org}/settings/storage_overview` | `org_setting.StorageOverview` | `routers/web/web.go:1162` |

### Настройки организации: Actions

Категория `org_settings_actions`, маршрутов: **17**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/org/{org}/settings/actions` | `org_setting.RedirectToDefaultSetting` | `routers/web/web.go:1149` |
| `GET` | `/org/{org}/settings/actions/runners` | `shared_actions.RunnersList` | `routers/web/web.go:623` |
| `GET` | `/org/{org}/settings/actions/runners/new` | `shared_actions.RunnerCreate` | `routers/web/web.go:625` |
| `POST` | `/org/{org}/settings/actions/runners/new` | `shared_actions.RunnerCreatePost` | `routers/web/web.go:626` |
| `GET` | `/org/{org}/settings/actions/runners/reset_registration_token` | `shared_actions.RunnerResetRegistrationToken` | `routers/web/web.go:632` |
| `GET` | `/org/{org}/settings/actions/runners/{runnerid}` | `shared_actions.RunnerDetails` | `routers/web/web.go:627` |
| `POST` | `/org/{org}/settings/actions/runners/{runnerid}/delete` | `shared_actions.RunnerDeletePost` | `routers/web/web.go:631` |
| `GET` | `/org/{org}/settings/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEdit` | `routers/web/web.go:629` |
| `POST` | `/org/{org}/settings/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEditPost` | `routers/web/web.go:630` |
| `GET` | `/org/{org}/settings/actions/secrets` | `repo_setting.Secrets` | `routers/web/web.go:614` |
| `POST` | `/org/{org}/settings/actions/secrets` | `repo_setting.SecretsCreatePost` | `routers/web/web.go:615` |
| `POST` | `/org/{org}/settings/actions/secrets/{secret_id}/delete` | `repo_setting.SecretsDeletePost` | `routers/web/web.go:617` |
| `POST` | `/org/{org}/settings/actions/secrets/{secret_id}/edit` | `repo_setting.SecretsEditPost` | `routers/web/web.go:616` |
| `GET` | `/org/{org}/settings/actions/variables` | `repo_setting.Variables` | `routers/web/web.go:605` |
| `POST` | `/org/{org}/settings/actions/variables/new` | `repo_setting.VariableCreate` | `routers/web/web.go:606` |
| `POST` | `/org/{org}/settings/actions/variables/{variable_id}/delete` | `repo_setting.VariableDelete` | `routers/web/web.go:608` |
| `POST` | `/org/{org}/settings/actions/variables/{variable_id}/edit` | `repo_setting.VariableUpdate` | `routers/web/web.go:607` |

### Проекты владельца/организации (`/{username}/-/projects`)

Категория `projects_org`, маршрутов: **14**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/-/projects` | `org.Projects` | `routers/web/web.go:1220` |
| `GET` | `/{username}/-/projects/new` | `org.RenderNewProject` | `routers/web/web.go:1224` |
| `POST` | `/{username}/-/projects/new` | `org.CreateProject` | `routers/web/web.go:1225` |
| `GET` | `/{username}/-/projects/{id}` | `org.ViewProject` | `routers/web/web.go:1221` |
| `POST` | `/{username}/-/projects/{id}` | `org.CreateColumnInProject` | `routers/web/web.go:1227` |
| `POST` | `/{username}/-/projects/{id}/delete` | `org.DeleteProject` | `routers/web/web.go:1229` |
| `GET` | `/{username}/-/projects/{id}/edit` | `org.RenderEditProject` | `routers/web/web.go:1231` |
| `POST` | `/{username}/-/projects/{id}/edit` | `org.EditProjectPost` | `routers/web/web.go:1232` |
| `POST` | `/{username}/-/projects/{id}/move` | `project.MoveColumns` | `routers/web/web.go:1228` |
| `POST` | `/{username}/-/projects/{id}/{action:open\|close}` | `org.ChangeProjectStatus` | `routers/web/web.go:1233` |
| `PUT` | `/{username}/-/projects/{id}/{columnID}` | `org.EditProjectColumn` | `routers/web/web.go:1236` |
| `DELETE` | `/{username}/-/projects/{id}/{columnID}` | `org.DeleteProjectColumn` | `routers/web/web.go:1237` |
| `POST` | `/{username}/-/projects/{id}/{columnID}/default` | `org.SetDefaultProjectColumn` | `routers/web/web.go:1238` |
| `POST` | `/{username}/-/projects/{id}/{columnID}/move` | `org.MoveIssues` | `routers/web/web.go:1240` |

### Проекты репозитория (`/{username}/{reponame}/projects`)

Категория `projects_repo`, маршрутов: **14**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/projects` | `repo.Projects` | `routers/web/web.go:1604` |
| `GET` | `/{username}/{reponame}/projects/new` | `repo.RenderNewProject` | `routers/web/web.go:1607` |
| `POST` | `/{username}/{reponame}/projects/new` | `repo.CreateProject` | `routers/web/web.go:1608` |
| `GET` | `/{username}/{reponame}/projects/{id}` | `repo.ViewProject` | `routers/web/web.go:1605` |
| `POST` | `/{username}/{reponame}/projects/{id}` | `repo.CreateColumnInProject` | `routers/web/web.go:1610` |
| `POST` | `/{username}/{reponame}/projects/{id}/delete` | `repo.DeleteProject` | `routers/web/web.go:1612` |
| `GET` | `/{username}/{reponame}/projects/{id}/edit` | `repo.RenderEditProject` | `routers/web/web.go:1614` |
| `POST` | `/{username}/{reponame}/projects/{id}/edit` | `repo.EditProjectPost` | `routers/web/web.go:1615` |
| `POST` | `/{username}/{reponame}/projects/{id}/move` | `project.MoveColumns` | `routers/web/web.go:1611` |
| `POST` | `/{username}/{reponame}/projects/{id}/{action:open\|close}` | `repo.ChangeProjectStatus` | `routers/web/web.go:1616` |
| `PUT` | `/{username}/{reponame}/projects/{id}/{columnID}` | `repo.EditProjectColumn` | `routers/web/web.go:1619` |
| `DELETE` | `/{username}/{reponame}/projects/{id}/{columnID}` | `repo.DeleteProjectColumn` | `routers/web/web.go:1620` |
| `POST` | `/{username}/{reponame}/projects/{id}/{columnID}/default` | `repo.SetDefaultProjectColumn` | `routers/web/web.go:1621` |
| `POST` | `/{username}/{reponame}/projects/{id}/{columnID}/move` | `repo.MoveIssues` | `routers/web/web.go:1623` |

### Ишуи, pull request, комментарии, лейблы, майлстоуны

Категория `issues_pulls`, маршрутов: **92**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `POST` | `/{username}/{reponame}/comments/{id}` | `repo.UpdateCommentContent` | `routers/web/web.go:1461` |
| `GET` | `/{username}/{reponame}/comments/{id}/attachments` | `repo.GetCommentAttachments` | `routers/web/web.go:1466` |
| `POST` | `/{username}/{reponame}/comments/{id}/delete` | `repo.DeleteComment` | `routers/web/web.go:1462` |
| `POST` | `/{username}/{reponame}/comments/{id}/reactions/{action}` | `repo.ChangeCommentReaction` | `routers/web/web.go:1463` |
| `GET` | `/{username}/{reponame}/issues/new` | `repo.NewIssue` | `routers/web/web.go:1402` |
| `POST` | `/{username}/{reponame}/issues/new` | `repo.NewIssuePost` | `routers/web/web.go:1403` |
| `GET` | `/{username}/{reponame}/issues/new/choose` | `repo.NewIssueChooseTemplate` | `routers/web/web.go:1404` |
| `GET` | `/{username}/{reponame}/issues/posters` | `repo.IssuePosters` | `routers/web/web.go:1566` |
| `GET` | `/{username}/{reponame}/issues/search` | `repo.ListIssues` | `routers/web/web.go:1406` |
| `GET` | `/{username}/{reponame}/issues/suggestions` | `repo.IssueSuggestions` | `routers/web/web.go:1576` |
| `GET` | `/{username}/{reponame}/issues/{index}.atom` | `repo.IssueFeedAtom` | `routers/web/web.go:1389` |
| `GET` | `/{username}/{reponame}/issues/{index}.rss` | `repo.IssueFeedRSS` | `routers/web/web.go:1388` |
| `GET` | `/{username}/{reponame}/labels` | `repo.Labels` | `routers/web/web.go:1574` |
| `POST` | `/{username}/{reponame}/labels/delete` | `repo.DeleteLabel` | `routers/web/web.go:1472` |
| `POST` | `/{username}/{reponame}/labels/edit` | `repo.UpdateLabel` | `routers/web/web.go:1471` |
| `POST` | `/{username}/{reponame}/labels/initialize` | `repo.InitializeLabels` | `routers/web/web.go:1473` |
| `POST` | `/{username}/{reponame}/labels/new` | `repo.NewLabel` | `routers/web/web.go:1470` |
| `POST` | `/{username}/{reponame}/markup` | `misc.Markup` | `routers/web/web.go:1468` |
| `GET` | `/{username}/{reponame}/milestone/{id}` | `repo.MilestoneIssuesAndPulls` | `routers/web/web.go:1365` |
| `GET` | `/{username}/{reponame}/milestones` | `repo.Milestones` | `routers/web/web.go:1575` |
| `POST` | `/{username}/{reponame}/milestones/delete` | `repo.DeleteMilestone` | `routers/web/web.go:1481` |
| `GET` | `/{username}/{reponame}/milestones/new` | `repo.NewMilestone` | `routers/web/web.go:1476` |
| `POST` | `/{username}/{reponame}/milestones/new` | `repo.NewMilestonePost` | `routers/web/web.go:1477` |
| `GET` | `/{username}/{reponame}/milestones/{id}/edit` | `repo.EditMilestone` | `routers/web/web.go:1478` |
| `POST` | `/{username}/{reponame}/milestones/{id}/edit` | `repo.EditMilestonePost` | `routers/web/web.go:1479` |
| `POST` | `/{username}/{reponame}/milestones/{id}/{action}` | `repo.ChangeMilestoneStatus` | `routers/web/web.go:1480` |
| `POST` | `/{username}/{reponame}/pull/{index}/target_branch` | `repo.UpdatePullRequestTarget` | `routers/web/web.go:1484` |
| `GET` | `/{username}/{reponame}/pulls/posters` | `repo.PullPosters` | `routers/web/web.go:1738` |
| `GET` | `/{username}/{reponame}/pulls/{index}` | `repo.ViewIssue` | `routers/web/web.go:1740` |
| `GET` | `/{username}/{reponame}/pulls/{index}.atom` | `repo.IssueFeedAtom` | `routers/web/web.go:1385` |
| `GET` | `/{username}/{reponame}/pulls/{index}.diff` | `repo.DownloadPullDiff` | `routers/web/web.go:1741` |
| `GET` | `/{username}/{reponame}/pulls/{index}.patch` | `repo.DownloadPullPatch` | `routers/web/web.go:1742` |
| `GET` | `/{username}/{reponame}/pulls/{index}.rss` | `repo.IssueFeedRSS` | `routers/web/web.go:1384` |
| `POST` | `/{username}/{reponame}/pulls/{index}/cancel_auto_merge` | `repo.CancelAutoMergePullRequest` | `routers/web/web.go:1756` |
| `POST` | `/{username}/{reponame}/pulls/{index}/cleanup` | `repo.CleanUpPullRequest` | `routers/web/web.go:1759` |
| `GET` | `/{username}/{reponame}/pulls/{index}/commits` | `repo.ViewPullCommits` | `routers/web/web.go:1744` |
| `GET` | `/{username}/{reponame}/pulls/{index}/commits/list` | `repo.GetPullCommits` | `routers/web/web.go:1745` |
| `POST` | `/{username}/{reponame}/pulls/{index}/commits/{sha:([a-f0-9]{4,64})$}/notes` | `repo.SetCommitNotesPullRequest` | `routers/web/web.go:1751` |
| `POST` | `/{username}/{reponame}/pulls/{index}/commits/{sha:([a-f0-9]{4,64})$}/notes/remove` | `repo.RemoveCommitNotesPullRequest` | `routers/web/web.go:1752` |
| `GET` | `/{username}/{reponame}/pulls/{index}/commits/{sha:[a-f0-9]{4,64}}` | `repo.ViewPullFilesForSingleCommit` | `routers/web/web.go:1747` |
| `POST` | `/{username}/{reponame}/pulls/{index}/commits/{sha:[a-f0-9]{4,64}}/reviews/submit` | `repo.SubmitReview` | `routers/web/web.go:1748` |
| `GET` | `/{username}/{reponame}/pulls/{index}/files` | `repo.ViewPullFilesForAllCommitsOfPr` | `routers/web/web.go:1761` |
| `POST` | `/{username}/{reponame}/pulls/{index}/files/reviews/comments` | `repo.CreateCodeComment` | `routers/web/web.go:1766` |
| `GET` | `/{username}/{reponame}/pulls/{index}/files/reviews/new_comment` | `repo.RenderNewCodeCommentForm` | `routers/web/web.go:1765` |
| `POST` | `/{username}/{reponame}/pulls/{index}/files/reviews/submit` | `repo.SubmitReview` | `routers/web/web.go:1767` |
| `GET` | `/{username}/{reponame}/pulls/{index}/files/{sha:[a-f0-9]{4,64}}` | `repo.ViewPullFilesStartingFromCommit` | `routers/web/web.go:1762` |
| `GET` | `/{username}/{reponame}/pulls/{index}/files/{shaFrom:[a-f0-9]{4,64}}..{shaTo:[a-f0-9]{4,64}}` | `repo.ViewPullFilesForRange` | `routers/web/web.go:1763` |
| `POST` | `/{username}/{reponame}/pulls/{index}/merge` | `repo.MergePullRequest` | `routers/web/web.go:1755` |
| `POST` | `/{username}/{reponame}/pulls/{index}/set_allow_maintainer_edit` | `repo.SetAllowEdits` | `routers/web/web.go:1758` |
| `POST` | `/{username}/{reponame}/pulls/{index}/update` | `repo.UpdatePullRequest` | `routers/web/web.go:1757` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}` | `repo.Issues` | `routers/web/web.go:1567` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/assignee` | `repo.UpdateIssueAssignee` | `routers/web/web.go:1449` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/attachments` | `repo.UploadIssueAttachment` | `routers/web/web.go:1455` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/attachments/remove` | `repo.DeleteAttachment` | `routers/web/web.go:1456` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/delete` | `repo.BatchDeleteIssues` | `routers/web/web.go:1453` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/dismiss_review` | `repo.DismissReview` | `routers/web/web.go:1451` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/labels` | `repo.UpdateIssueLabel` | `routers/web/web.go:1446` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/milestone` | `repo.UpdateIssueMilestone` | `routers/web/web.go:1447` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/move_pin` | `repo.IssuePinMove` | `routers/web/web.go:1458` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/projects` | `repo.UpdateIssueProject` | `routers/web/web.go:1448` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/request_review` | `repo.UpdatePullReviewRequest` | `routers/web/web.go:1450` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/resolve_conversation` | `repo.UpdateResolveConversation` | `routers/web/web.go:1454` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/status` | `repo.UpdateIssueStatus` | `routers/web/web.go:1452` |
| `DELETE` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/unpin/{index}` | `repo.IssueUnpin` | `routers/web/web.go:1457` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}` | `repo.ViewIssue` | `routers/web/web.go:1568` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/action-user-trust` | `repo.UpdateTrustWithPullRequestActions` | `routers/web/web.go:1413` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/attachments` | `repo.GetIssueAttachments` | `routers/web/web.go:1439` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/attachments/{uuid}` | `repo.GetAttachment` | `routers/web/web.go:1440` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/comments` | `repo.NewComment` | `routers/web/web.go:1424` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/content` | `repo.UpdateIssueContent` | `routers/web/web.go:1414` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/content-history/detail` | `repo.GetContentHistoryDetail` | `routers/web/web.go:1572` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/content-history/list` | `repo.GetContentHistoryList` | `routers/web/web.go:1571` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/content-history/overview` | `repo.GetContentHistoryOverview` | `routers/web/web.go:1570` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/content-history/soft-delete` | `repo.SoftDeleteContentHistory` | `routers/web/web.go:1443` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/deadline` | `repo.UpdateIssueDeadline` | `routers/web/web.go:1415` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/delete` | `repo.DeleteIssue` | `routers/web/web.go:1436` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/dependency/add` | `repo.AddDependency` | `routers/web/web.go:1421` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/dependency/delete` | `repo.RemoveDependency` | `routers/web/web.go:1422` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/info` | `repo.GetIssueInfo` | `routers/web/web.go:1379` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/lock` | `repo.LockIssue` | `routers/web/web.go:1434` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/pin` | `repo.IssuePinOrUnpin` | `routers/web/web.go:1418` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/reactions/{action}` | `repo.ChangeIssueReaction` | `routers/web/web.go:1433` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/ref` | `repo.UpdateIssueRef` | `routers/web/web.go:1417` |
| `GET` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/summary-card` | `repo.DrawIssueSummaryCard` | `routers/web/web.go:1380` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/times/add` | `repo.AddTimeManually` | `routers/web/web.go:1426` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/times/stopwatch/cancel` | `repo.CancelStopwatch` | `routers/web/web.go:1430` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/times/stopwatch/toggle` | `repo.IssueStopwatch` | `routers/web/web.go:1429` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/times/{timeid}/delete` | `repo.DeleteTime` | `routers/web/web.go:1427` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/title` | `repo.UpdateIssueTitle` | `routers/web/web.go:1412` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/unlock` | `repo.UnlockIssue` | `routers/web/web.go:1435` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/viewed-files` | `repo.UpdateViewedFiles` | `routers/web/web.go:1419` |
| `POST` | `/{username}/{reponame}/{type:^(issues\|pulls)$}/{index}/watch` | `repo.IssueWatch` | `routers/web/web.go:1416` |

### Главная страница репозитория

Категория `repo_view`, маршрутов: **1**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}` | `repo.Home` | `routers/web/web.go:1854` |

### Код, коммиты, сравнение, ветки, raw/archive/media

Категория `repo_code`, маршрутов: **56**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/-/summary-card` | `repo.DrawRepoSummaryCard` | `routers/web/web.go:1391` |
| `GET` | `/{username}/{reponame}/activity` | `repo.Activity` | `routers/web/web.go:1690` |
| `GET` | `/{username}/{reponame}/activity/code-frequency` | `repo.CodeFrequency` | `routers/web/web.go:1697` |
| `GET` | `/{username}/{reponame}/activity/code-frequency/data` | `repo.CodeFrequencyData` | `routers/web/web.go:1698` |
| `GET` | `/{username}/{reponame}/activity/contributors` | `repo.Contributors` | `routers/web/web.go:1693` |
| `GET` | `/{username}/{reponame}/activity/contributors/data` | `repo.ContributorsData` | `routers/web/web.go:1694` |
| `GET` | `/{username}/{reponame}/activity/recent-commits` | `repo.RecentCommits` | `routers/web/web.go:1701` |
| `GET` | `/{username}/{reponame}/activity/recent-commits/data` | `repo.CodeFrequencyData` | `routers/web/web.go:1702` |
| `GET` | `/{username}/{reponame}/activity/{period}` | `repo.Activity` | `routers/web/web.go:1691` |
| `GET` | `/{username}/{reponame}/activity_author_data` | `repo.ActivityAuthors` | `routers/web/web.go:1707` |
| `GET` | `/{username}/{reponame}/activity_author_data/{period}` | `repo.ActivityAuthors` | `routers/web/web.go:1708` |
| `GET` | `/{username}/{reponame}/archive/*` | `repo.Download` | `routers/web/web.go:1940` |
| `POST` | `/{username}/{reponame}/archive/*` | `repo.InitiateDownload` | `routers/web/web.go:1941` |
| `GET` | `/{username}/{reponame}/atom/branch/*` | `feed.RenderBranchFeed("atom")` | `routers/web/web.go:1815` |
| `GET` | `/{username}/{reponame}/attachments/{uuid}` | `repo.GetAttachment` | `routers/web/web.go:1951` |
| `GET` | `/{username}/{reponame}/blame/branch/*` | `repo.RefBlame` | `routers/web/web.go:1797` |
| `GET` | `/{username}/{reponame}/blame/commit/*` | `repo.RefBlame` | `routers/web/web.go:1799` |
| `GET` | `/{username}/{reponame}/blame/tag/*` | `repo.RefBlame` | `routers/web/web.go:1798` |
| `GET` | `/{username}/{reponame}/cherry-pick/{sha:([a-f0-9]{4,64})$}` | `repo.CherryPick` | `routers/web/web.go:1810` |
| `GET` | `/{username}/{reponame}/commit/{sha:([a-f0-9]{4,64})$}` | `repo.Diff` | `routers/web/web.go:1804` |
| `GET` | `/{username}/{reponame}/commit/{sha:([a-f0-9]{4,64})$}/load-branches-and-tags` | `repo.LoadBranchesAndTags` | `routers/web/web.go:1805` |
| `POST` | `/{username}/{reponame}/commit/{sha:([a-f0-9]{4,64})$}/notes` | `repo.SetCommitNotes` | `routers/web/web.go:1807` |
| `POST` | `/{username}/{reponame}/commit/{sha:([a-f0-9]{4,64})$}/notes/remove` | `repo.RemoveCommitNotes` | `routers/web/web.go:1808` |
| `GET` | `/{username}/{reponame}/commit/{sha:([a-f0-9]{4,64})}.{ext:patch\|diff}` | `repo.RawDiff` | `routers/web/web.go:1831` |
| `GET` | `/{username}/{reponame}/commits/*` | `repo.RefCommits` | `routers/web/web.go:1793` |
| `GET` | `/{username}/{reponame}/commits/branch/*` | `repo.RefCommits` | `routers/web/web.go:1789` |
| `GET` | `/{username}/{reponame}/commits/commit/*` | `repo.RefCommits` | `routers/web/web.go:1791` |
| `GET` | `/{username}/{reponame}/commits/tag/*` | `repo.RefCommits` | `routers/web/web.go:1790` |
| `GET` | `/{username}/{reponame}/compare` | `repo.CompareDiff` | `routers/web/web.go:1373` |
| `GET` | `/{username}/{reponame}/compare/*` | `repo.CompareDiff` | `routers/web/web.go:1375` |
| `POST` | `/{username}/{reponame}/compare/*` | `repo.CompareAndPullRequestPost` | `routers/web/web.go:1376` |
| `GET` | `/{username}/{reponame}/find/*` | `repo.FindFiles` | `routers/web/web.go:1367` |
| `GET` | `/{username}/{reponame}/graph` | `repo.Graph` | `routers/web/web.go:1803` |
| `GET` | `/{username}/{reponame}/lastcommit/*` | `repo.LastCommit` | `routers/web/web.go:1836` |
| `GET` | `/{username}/{reponame}/media/*` | `repo.SingleDownloadOrLFS` | `routers/web/web.go:1778` |
| `GET` | `/{username}/{reponame}/media/blob/{sha}` | `repo.DownloadByIDOrLFS` | `routers/web/web.go:1776` |
| `GET` | `/{username}/{reponame}/media/branch/*` | `repo.SingleDownloadOrLFS` | `routers/web/web.go:1773` |
| `GET` | `/{username}/{reponame}/media/commit/*` | `repo.SingleDownloadOrLFS` | `routers/web/web.go:1775` |
| `GET` | `/{username}/{reponame}/media/tag/*` | `repo.SingleDownloadOrLFS` | `routers/web/web.go:1774` |
| `GET` | `/{username}/{reponame}/raw/*` | `repo.SingleDownload` | `routers/web/web.go:1936` |
| `GET` | `/{username}/{reponame}/raw/blob/{sha}` | `repo.DownloadByID` | `routers/web/web.go:1934` |
| `GET` | `/{username}/{reponame}/raw/branch/*` | `repo.SingleDownload` | `routers/web/web.go:1931` |
| `GET` | `/{username}/{reponame}/raw/commit/*` | `repo.SingleDownload` | `routers/web/web.go:1933` |
| `GET` | `/{username}/{reponame}/raw/tag/*` | `repo.SingleDownload` | `routers/web/web.go:1932` |
| `GET` | `/{username}/{reponame}/render/blob/{sha}` | `repo.RenderFile` | `routers/web/web.go:1785` |
| `GET` | `/{username}/{reponame}/render/branch/*` | `repo.RenderFile` | `routers/web/web.go:1782` |
| `GET` | `/{username}/{reponame}/render/commit/*` | `repo.RenderFile` | `routers/web/web.go:1784` |
| `GET` | `/{username}/{reponame}/render/tag/*` | `repo.RenderFile` | `routers/web/web.go:1783` |
| `GET` | `/{username}/{reponame}/rss/branch/*` | `feed.RenderBranchFeed("rss")` | `routers/web/web.go:1814` |
| `GET` | `/{username}/{reponame}/src/*` | `repo.Home` | `routers/web/web.go:1823` |
| `GET` | `/{username}/{reponame}/src/branch/*` | `repo.Home` | `routers/web/web.go:1819` |
| `GET` | `/{username}/{reponame}/src/commit/*` | `repo.Home` | `routers/web/web.go:1821` |
| `GET` | `/{username}/{reponame}/src/tag/*` | `repo.Home` | `routers/web/web.go:1820` |
| `GET` | `/{username}/{reponame}/tree-list/branch/*` | `repo.TreeList` | `routers/web/web.go:1369` |
| `GET` | `/{username}/{reponame}/tree-list/commit/*` | `repo.TreeList` | `routers/web/web.go:1371` |
| `GET` | `/{username}/{reponame}/tree-list/tag/*` | `repo.TreeList` | `routers/web/web.go:1370` |

### Редактирование файлов и загрузка

Категория `repo_files_edit`, маршрутов: **15**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/_cherrypick/{sha:([a-f0-9]{4,64})}/*` | `repo.CherryPick` | `routers/web/web.go:1501` |
| `POST` | `/{username}/{reponame}/_cherrypick/{sha:([a-f0-9]{4,64})}/*` | `repo.CherryPickPost` | `routers/web/web.go:1502` |
| `GET` | `/{username}/{reponame}/_delete/*` | `repo.DeleteFile` | `routers/web/web.go:1494` |
| `POST` | `/{username}/{reponame}/_delete/*` | `repo.DeleteFilePost` | `routers/web/web.go:1495` |
| `GET` | `/{username}/{reponame}/_diffpatch/*` | `repo.NewDiffPatch` | `routers/web/web.go:1499` |
| `POST` | `/{username}/{reponame}/_diffpatch/*` | `repo.NewDiffPatchPost` | `routers/web/web.go:1500` |
| `GET` | `/{username}/{reponame}/_edit/*` | `repo.EditFile` | `routers/web/web.go:1489` |
| `POST` | `/{username}/{reponame}/_edit/*` | `repo.EditFilePost` | `routers/web/web.go:1490` |
| `GET` | `/{username}/{reponame}/_new/*` | `repo.NewFile` | `routers/web/web.go:1491` |
| `POST` | `/{username}/{reponame}/_new/*` | `repo.NewFilePost` | `routers/web/web.go:1492` |
| `POST` | `/{username}/{reponame}/_preview/*` | `repo.DiffPreviewPost` | `routers/web/web.go:1493` |
| `GET` | `/{username}/{reponame}/_upload/*` | `repo.UploadFile` | `routers/web/web.go:1497` |
| `POST` | `/{username}/{reponame}/_upload/*` | `repo.UploadFilePost` | `routers/web/web.go:1498` |
| `POST` | `/{username}/{reponame}/upload-file` | `repo.UploadFileToServer` | `routers/web/web.go:1505` |
| `POST` | `/{username}/{reponame}/upload-remove` | `repo.RemoveUploadFileFromServer` | `routers/web/web.go:1506` |

### Ветки и теги

Категория `repo_branches_tags`, маршрутов: **12**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/branches` | `repo.Branches` | `routers/web/web.go:1713` |
| `POST` | `/{username}/{reponame}/branches/_new/branch/*` | `repo.CreateBranch` | `routers/web/web.go:1512` |
| `POST` | `/{username}/{reponame}/branches/_new/commit/*` | `repo.CreateBranch` | `routers/web/web.go:1514` |
| `POST` | `/{username}/{reponame}/branches/_new/tag/*` | `repo.CreateBranch` | `routers/web/web.go:1513` |
| `POST` | `/{username}/{reponame}/branches/delete` | `repo.DeleteBranchPost` | `routers/web/web.go:1516` |
| `GET` | `/{username}/{reponame}/branches/list` | `repo.GetBranchesList` | `routers/web/web.go:1712` |
| `POST` | `/{username}/{reponame}/branches/restore` | `repo.RestoreBranchPost` | `routers/web/web.go:1517` |
| `GET` | `/{username}/{reponame}/tags` | `repo.TagsList` | `routers/web/web.go:1524` |
| `GET` | `/{username}/{reponame}/tags.atom` | `repo.TagsListFeedAtom` | `routers/web/web.go:1527` |
| `GET` | `/{username}/{reponame}/tags.rss` | `repo.TagsListFeedRSS` | `routers/web/web.go:1526` |
| `POST` | `/{username}/{reponame}/tags/delete` | `repo.DeleteTag` | `routers/web/web.go:1530` |
| `GET` | `/{username}/{reponame}/tags/list` | `repo.GetTagList` | `routers/web/web.go:1525` |

### Релизы

Категория `repo_releases`, маршрутов: **15**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/releases` | `repo.Releases` | `routers/web/web.go:1537` |
| `GET` | `/{username}/{reponame}/releases.atom` | `repo.ReleasesFeedAtom` | `routers/web/web.go:1541` |
| `GET` | `/{username}/{reponame}/releases.rss` | `repo.ReleasesFeedRSS` | `routers/web/web.go:1540` |
| `POST` | `/{username}/{reponame}/releases/attachments` | `repo.UploadReleaseAttachment` | `routers/web/web.go:1551` |
| `POST` | `/{username}/{reponame}/releases/attachments/remove` | `repo.DeleteAttachment` | `routers/web/web.go:1552` |
| `GET` | `/{username}/{reponame}/releases/attachments/{uuid}` | `repo.GetAttachment` | `routers/web/web.go:1545` |
| `POST` | `/{username}/{reponame}/releases/delete` | `repo.DeleteRelease` | `routers/web/web.go:1550` |
| `GET` | `/{username}/{reponame}/releases/download/{vTag}/{fileName}` | `repo.RedirectDownload` | `routers/web/web.go:1946` |
| `GET` | `/{username}/{reponame}/releases/edit/*` | `repo.EditRelease` | `routers/web/web.go:1555` |
| `POST` | `/{username}/{reponame}/releases/edit/*` | `repo.EditReleasePost` | `routers/web/web.go:1556` |
| `GET` | `/{username}/{reponame}/releases/latest` | `repo.LatestRelease` | `routers/web/web.go:1539` |
| `GET` | `/{username}/{reponame}/releases/new` | `repo.NewRelease` | `routers/web/web.go:1548` |
| `POST` | `/{username}/{reponame}/releases/new` | `repo.NewReleasePost` | `routers/web/web.go:1549` |
| `GET` | `/{username}/{reponame}/releases/summary-card/*` | `repo.DrawReleaseSummaryCard` | `routers/web/web.go:1542` |
| `GET` | `/{username}/{reponame}/releases/tag/*` | `repo.SingleRelease` | `routers/web/web.go:1538` |

### Wiki

Категория `repo_wiki`, маршрутов: **9**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/blob_excerpt/{sha}` | `repo.ExcerptBlob` | `routers/web/web.go:1717` |
| `GET` | `/{username}/{reponame}/wiki` | `repo.Wiki` | `routers/web/web.go:1672` |
| `POST` | `/{username}/{reponame}/wiki` | `repo.WikiPost` | `routers/web/web.go:1673` |
| `GET` | `/{username}/{reponame}/wiki/*` | `repo.Wiki` | `routers/web/web.go:1675` |
| `POST` | `/{username}/{reponame}/wiki/*` | `repo.WikiPost` | `routers/web/web.go:1676` |
| `GET` | `/{username}/{reponame}/wiki/commit/{sha:[a-f0-9]{4,64}}` | `repo.Diff` | `routers/web/web.go:1677` |
| `GET` | `/{username}/{reponame}/wiki/commit/{sha:[a-f0-9]{4,64}}.{ext:patch\|diff}` | `repo.RawDiff` | `routers/web/web.go:1678` |
| `GET` | `/{username}/{reponame}/wiki/raw/*` | `repo.WikiRaw` | `routers/web/web.go:1686` |
| `GET` | `/{username}/{reponame}/wiki/search` | `repo.WikiSearchContent` | `routers/web/web.go:1685` |

### Действия репозитория: watch/star/fork/topics/flags

Категория `repo_actions`, маршрутов: **16**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `POST` | `/{username}/{reponame}/action/accept_transfer` | `repo.ActionTransfer(true)` | `routers/web/web.go:1354` |
| `POST` | `/{username}/{reponame}/action/reject_transfer` | `repo.ActionTransfer(false)` | `routers/web/web.go:1355` |
| `POST` | `/{username}/{reponame}/action/star` | `repo.ActionStar(true)` | `routers/web/web.go:1357` |
| `POST` | `/{username}/{reponame}/action/unstar` | `repo.ActionStar(false)` | `routers/web/web.go:1358` |
| `POST` | `/{username}/{reponame}/action/unwatch` | `repo.ActionWatchConst(repo_model.WatchNoneSelection)` | `routers/web/web.go:1353` |
| `POST` | `/{username}/{reponame}/action/watch` | `repo.ActionWatchConst(repo_model.WatchAllSelection)` | `routers/web/web.go:1352` |
| `POST` | `/{username}/{reponame}/action/watch/select` | `repo.ActionWatch` | `routers/web/web.go:1351` |
| `GET` | `/{username}/{reponame}/flags` | `repo_flags.Manage` | `routers/web/web.go:1860` |
| `POST` | `/{username}/{reponame}/flags` | `repo_flags.ManagePost` | `routers/web/web.go:1861` |
| `GET` | `/{username}/{reponame}/fork` | `repo.Fork` | `routers/web/web.go:1397` |
| `POST` | `/{username}/{reponame}/fork` | `repo.ForkPost` | `routers/web/web.go:1398` |
| `GET` | `/{username}/{reponame}/forks` | `repo.Forks` | `routers/web/web.go:1828` |
| `GET` | `/{username}/{reponame}/stars` | `repo.Stars` | `routers/web/web.go:1840` |
| `POST` | `/{username}/{reponame}/sync_fork` | `repo.SyncFork` | `routers/web/web.go:1833` |
| `POST` | `/{username}/{reponame}/topics` | `repo.TopicsPost` | `routers/web/web.go:1561` |
| `GET` | `/{username}/{reponame}/watchers` | `repo.Watchers` | `routers/web/web.go:1842` |

### Actions репозитория: workflows, runs, artifacts

Категория `repo_actions_ci`, маршрутов: **23**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/actions` | `actions.List` | `routers/web/web.go:1630` |
| `POST` | `/{username}/{reponame}/actions/disable` | `actions.DisableWorkflowFile` | `routers/web/web.go:1631` |
| `POST` | `/{username}/{reponame}/actions/enable` | `actions.EnableWorkflowFile` | `routers/web/web.go:1632` |
| `POST` | `/{username}/{reponame}/actions/manual` | `actions.ManualRunWorkflow` | `routers/web/web.go:1633` |
| `GET` | `/{username}/{reponame}/actions/runs/latest` | `actions.ViewLatest` | `routers/web/web.go:1636` |
| `GET` | `/{username}/{reponame}/actions/runs/{run}` | `actions.RedirectToLatestAttempt` | `routers/web/web.go:1639` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}` | `actions.ViewPost` | `routers/web/web.go:1640` |
| `GET` | `/{username}/{reponame}/actions/runs/{run}/artifacts` | `actions.ArtifactsView` | `routers/web/web.go:1655` |
| `GET` | `/{username}/{reponame}/actions/runs/{run}/artifacts/{artifact_name_or_id}` | `actions.ArtifactsDownloadView` | `routers/web/web.go:1656` |
| `DELETE` | `/{username}/{reponame}/actions/runs/{run}/artifacts/{artifact_name}` | `actions.ArtifactsDeleteView` | `routers/web/web.go:1657` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/cancel` | `actions.Cancel` | `routers/web/web.go:1653` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/delete` | `actions.DeleteRun` | `routers/web/web.go:1654` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/deprioritize` | `actions.DeprioritizeRun` | `routers/web/web.go:1660` |
| `GET` | `/{username}/{reponame}/actions/runs/{run}/jobs/{job}` | `actions.RedirectToLatestAttempt` | `routers/web/web.go:1643` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/jobs/{job}` | `actions.ViewPost` | `routers/web/web.go:1644` |
| `GET` | `/{username}/{reponame}/actions/runs/{run}/jobs/{job}/attempt/{attempt}` | `actions.View` | `routers/web/web.go:1648` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/jobs/{job}/attempt/{attempt}` | `actions.ViewPost` | `routers/web/web.go:1649` |
| `GET` | `/{username}/{reponame}/actions/runs/{run}/jobs/{job}/attempt/{attempt}/logs` | `actions.Logs` | `routers/web/web.go:1650` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/jobs/{job}/rerun` | `actions.Rerun` | `routers/web/web.go:1645` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/prioritize` | `actions.PrioritizeRun` | `routers/web/web.go:1659` |
| `POST` | `/{username}/{reponame}/actions/runs/{run}/rerun` | `actions.Rerun` | `routers/web/web.go:1658` |
| `GET` | `/{username}/{reponame}/actions/workflows/{workflow_name}/badge.svg` | `badges.GetWorkflowBadge` | `routers/web/web.go:1665` |
| `GET` | `/{username}/{reponame}/actions/workflows/{workflow_name}/runs/latest` | `actions.ViewLatestWorkflowRun` | `routers/web/web.go:1666` |

### Поиск по репозиторию

Категория `repo_search`, маршрутов: **3**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/search` | `repo.Search` | `routers/web/web.go:1844` |
| `GET` | `/{username}/{reponame}/search/branch/*` | `repo.Search` | `routers/web/web.go:1846` |
| `GET` | `/{username}/{reponame}/search/tag/*` | `repo.Search` | `routers/web/web.go:1847` |

### Пакеты и бейджи репозитория

Категория `repo_pages_extra`, маршрутов: **10**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/badges/issues.svg` | `badges.GetTotalIssuesBadge` | `routers/web/web.go:1587` |
| `GET` | `/{username}/{reponame}/badges/issues/closed.svg` | `badges.GetClosedIssuesBadge` | `routers/web/web.go:1589` |
| `GET` | `/{username}/{reponame}/badges/issues/open.svg` | `badges.GetOpenIssuesBadge` | `routers/web/web.go:1588` |
| `GET` | `/{username}/{reponame}/badges/pulls.svg` | `badges.GetTotalPullsBadge` | `routers/web/web.go:1592` |
| `GET` | `/{username}/{reponame}/badges/pulls/closed.svg` | `badges.GetClosedPullsBadge` | `routers/web/web.go:1594` |
| `GET` | `/{username}/{reponame}/badges/pulls/open.svg` | `badges.GetOpenPullsBadge` | `routers/web/web.go:1593` |
| `GET` | `/{username}/{reponame}/badges/release.svg` | `badges.GetLatestReleaseBadge` | `routers/web/web.go:1599` |
| `GET` | `/{username}/{reponame}/badges/stars.svg` | `badges.GetStarsBadge` | `routers/web/web.go:1597` |
| `GET` | `/{username}/{reponame}/badges/workflows/{workflow_name}/badge.svg` | `badges.GetWorkflowBadge` | `routers/web/web.go:1585` |
| `GET` | `/{username}/{reponame}/packages` | `repo.Packages` | `routers/web/web.go:1580` |

### Настройки репозитория: основные, ветки, теги, коллаборация

Категория `repo_settings`, маршрутов: **23**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/settings` | `repo_setting.Settings` | `routers/web/web.go:1259` |
| `POST` | `/{username}/{reponame}/settings` | `repo_setting.SettingsPost` | `routers/web/web.go:1260` |
| `POST` | `/{username}/{reponame}/settings/avatar` | `repo_setting.SettingsAvatar` | `routers/web/web.go:1264` |
| `POST` | `/{username}/{reponame}/settings/avatar/delete` | `repo_setting.SettingsDeleteAvatar` | `routers/web/web.go:1265` |
| `GET` | `/{username}/{reponame}/settings/branches` | `repo_setting.ProtectedBranchRules` | `routers/web/web.go:1282` |
| `POST` | `/{username}/{reponame}/settings/branches` | `repo_setting.SetDefaultBranchPost` | `routers/web/web.go:1278` |
| `GET` | `/{username}/{reponame}/settings/branches/edit` | `repo_setting.SettingsProtectedBranch` | `routers/web/web.go:1283` |
| `POST` | `/{username}/{reponame}/settings/branches/edit` | `repo_setting.SettingsProtectedBranchPost` | `routers/web/web.go:1284` |
| `POST` | `/{username}/{reponame}/settings/branches/{id}/delete` | `repo_setting.DeleteProtectedBranchRulePost` | `routers/web/web.go:1285` |
| `GET` | `/{username}/{reponame}/settings/collaboration` | `repo_setting.Collaboration` | `routers/web/web.go:1268` |
| `POST` | `/{username}/{reponame}/settings/collaboration` | `repo_setting.CollaborationPost` | `routers/web/web.go:1268` |
| `POST` | `/{username}/{reponame}/settings/collaboration/access_mode` | `repo_setting.ChangeCollaborationAccessMode` | `routers/web/web.go:1269` |
| `POST` | `/{username}/{reponame}/settings/collaboration/delete` | `repo_setting.DeleteCollaboration` | `routers/web/web.go:1270` |
| `POST` | `/{username}/{reponame}/settings/collaboration/team` | `repo_setting.AddTeamPost` | `routers/web/web.go:1272` |
| `POST` | `/{username}/{reponame}/settings/collaboration/team/delete` | `repo_setting.DeleteTeam` | `routers/web/web.go:1273` |
| `POST` | `/{username}/{reponame}/settings/rename_branch` | `repo_setting.RenameBranchPost` | `routers/web/web.go:1288` |
| `GET` | `/{username}/{reponame}/settings/tags` | `repo_setting.ProtectedTags` | `routers/web/web.go:1291` |
| `POST` | `/{username}/{reponame}/settings/tags` | `repo_setting.NewProtectedTagPost` | `routers/web/web.go:1292` |
| `POST` | `/{username}/{reponame}/settings/tags/delete` | `repo_setting.DeleteProtectedTagPost` | `routers/web/web.go:1293` |
| `GET` | `/{username}/{reponame}/settings/tags/{id}` | `repo_setting.EditProtectedTag` | `routers/web/web.go:1294` |
| `POST` | `/{username}/{reponame}/settings/tags/{id}` | `repo_setting.EditProtectedTagPost` | `routers/web/web.go:1295` |
| `GET` | `/{username}/{reponame}/settings/units` | `repo_setting.Units` | `routers/web/web.go:1262` |
| `POST` | `/{username}/{reponame}/settings/units` | `repo_setting.UnitsPost` | `routers/web/web.go:1263` |

### Настройки репозитория: git hooks, вебхуки, ключи, LFS, миграция

Категория `repo_settings_integrations`, маршрутов: **25**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/settings/hooks` | `repo_setting.WebhookList` | `routers/web/web.go:1305` |
| `POST` | `/{username}/{reponame}/settings/hooks/delete` | `repo_setting.WebhookDelete` | `routers/web/web.go:1306` |
| `GET` | `/{username}/{reponame}/settings/hooks/git` | `repo_setting.GitHooks` | `routers/web/web.go:1299` |
| `GET` | `/{username}/{reponame}/settings/hooks/git/{name}` | `repo_setting.GitHooksEdit` | `routers/web/web.go:1300` |
| `POST` | `/{username}/{reponame}/settings/hooks/git/{name}` | `repo_setting.GitHooksEditPost` | `routers/web/web.go:1301` |
| `GET` | `/{username}/{reponame}/settings/hooks/{id}` | `repo_setting.WebhookEdit` | `routers/web/web.go:1310` |
| `POST` | `/{username}/{reponame}/settings/hooks/{id}` | `repo_setting.WebhookUpdate` | `routers/web/web.go:1311` |
| `POST` | `/{username}/{reponame}/settings/hooks/{id}/replay/{uuid}` | `repo_setting.WebhookReplay` | `routers/web/web.go:1313` |
| `POST` | `/{username}/{reponame}/settings/hooks/{id}/test` | `repo_setting.WebhookTest` | `routers/web/web.go:1312` |
| `GET` | `/{username}/{reponame}/settings/hooks/{type}/new` | `repo_setting.WebhookNew` | `routers/web/web.go:1307` |
| `POST` | `/{username}/{reponame}/settings/hooks/{type}/new` | `repo_setting.WebhookCreate` | `routers/web/web.go:1308` |
| `GET` | `/{username}/{reponame}/settings/keys` | `repo_setting.DeployKeys` | `routers/web/web.go:1318` |
| `POST` | `/{username}/{reponame}/settings/keys` | `repo_setting.DeployKeysPost` | `routers/web/web.go:1319` |
| `POST` | `/{username}/{reponame}/settings/keys/delete` | `repo_setting.DeleteDeployKey` | `routers/web/web.go:1320` |
| `GET` | `/{username}/{reponame}/settings/lfs` | `repo_setting.LFSFiles` | `routers/web/web.go:1324` |
| `POST` | `/{username}/{reponame}/settings/lfs/delete/{oid}` | `repo_setting.LFSDelete` | `routers/web/web.go:1326` |
| `GET` | `/{username}/{reponame}/settings/lfs/find` | `repo_setting.LFSFileFind` | `routers/web/web.go:1329` |
| `GET` | `/{username}/{reponame}/settings/lfs/locks` | `repo_setting.LFSLocks` | `routers/web/web.go:1331` |
| `POST` | `/{username}/{reponame}/settings/lfs/locks` | `repo_setting.LFSLockFile` | `routers/web/web.go:1332` |
| `POST` | `/{username}/{reponame}/settings/lfs/locks/{lid}/unlock` | `repo_setting.LFSUnlock` | `routers/web/web.go:1333` |
| `GET` | `/{username}/{reponame}/settings/lfs/pointers` | `repo_setting.LFSPointerFiles` | `routers/web/web.go:1327` |
| `POST` | `/{username}/{reponame}/settings/lfs/pointers/associate` | `repo_setting.LFSAutoAssociate` | `routers/web/web.go:1328` |
| `GET` | `/{username}/{reponame}/settings/lfs/show/{oid}` | `repo_setting.LFSFileGet` | `routers/web/web.go:1325` |
| `POST` | `/{username}/{reponame}/settings/migrate/cancel` | `repo.MigrateCancelPost` | `routers/web/web.go:1345` |
| `POST` | `/{username}/{reponame}/settings/migrate/retry` | `repo.MigrateRetryPost` | `routers/web/web.go:1344` |

### Настройки репозитория: Actions

Категория `repo_settings_actions`, маршрутов: **17**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/{username}/{reponame}/settings/actions` | `shared_actions.RedirectToDefaultSetting` | `routers/web/web.go:1337` |
| `GET` | `/{username}/{reponame}/settings/actions/runners` | `shared_actions.RunnersList` | `routers/web/web.go:623` |
| `GET` | `/{username}/{reponame}/settings/actions/runners/new` | `shared_actions.RunnerCreate` | `routers/web/web.go:625` |
| `POST` | `/{username}/{reponame}/settings/actions/runners/new` | `shared_actions.RunnerCreatePost` | `routers/web/web.go:626` |
| `GET` | `/{username}/{reponame}/settings/actions/runners/reset_registration_token` | `shared_actions.RunnerResetRegistrationToken` | `routers/web/web.go:632` |
| `GET` | `/{username}/{reponame}/settings/actions/runners/{runnerid}` | `shared_actions.RunnerDetails` | `routers/web/web.go:627` |
| `POST` | `/{username}/{reponame}/settings/actions/runners/{runnerid}/delete` | `shared_actions.RunnerDeletePost` | `routers/web/web.go:631` |
| `GET` | `/{username}/{reponame}/settings/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEdit` | `routers/web/web.go:629` |
| `POST` | `/{username}/{reponame}/settings/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEditPost` | `routers/web/web.go:630` |
| `GET` | `/{username}/{reponame}/settings/actions/secrets` | `repo_setting.Secrets` | `routers/web/web.go:614` |
| `POST` | `/{username}/{reponame}/settings/actions/secrets` | `repo_setting.SecretsCreatePost` | `routers/web/web.go:615` |
| `POST` | `/{username}/{reponame}/settings/actions/secrets/{secret_id}/delete` | `repo_setting.SecretsDeletePost` | `routers/web/web.go:617` |
| `POST` | `/{username}/{reponame}/settings/actions/secrets/{secret_id}/edit` | `repo_setting.SecretsEditPost` | `routers/web/web.go:616` |
| `GET` | `/{username}/{reponame}/settings/actions/variables` | `repo_setting.Variables` | `routers/web/web.go:605` |
| `POST` | `/{username}/{reponame}/settings/actions/variables/new` | `repo_setting.VariableCreate` | `routers/web/web.go:606` |
| `POST` | `/{username}/{reponame}/settings/actions/variables/{variable_id}/delete` | `repo_setting.VariableDelete` | `routers/web/web.go:608` |
| `POST` | `/{username}/{reponame}/settings/actions/variables/{variable_id}/edit` | `repo_setting.VariableUpdate` | `routers/web/web.go:607` |

### Администрирование инстанса

Категория `admin`, маршрутов: **79**.

| Метод | Путь | Handler | Исходник |
|---|---|---|---|
| `GET` | `/admin` | `admin.Dashboard` | `routers/web/web.go:896` |
| `POST` | `/admin` | `admin.DashboardPost` | `routers/web/web.go:898` |
| `POST` | `/admin/abuse_reports/act` | `admin.PerformAction` | `routers/web/web.go:1008` |
| `GET` | `/admin/actions` | `admin.RedirectToDefaultSetting` | `routers/web/web.go:998` |
| `GET` | `/admin/actions/runners` | `shared_actions.RunnersList` | `routers/web/web.go:623` |
| `GET` | `/admin/actions/runners/new` | `shared_actions.RunnerCreate` | `routers/web/web.go:625` |
| `POST` | `/admin/actions/runners/new` | `shared_actions.RunnerCreatePost` | `routers/web/web.go:626` |
| `GET` | `/admin/actions/runners/reset_registration_token` | `shared_actions.RunnerResetRegistrationToken` | `routers/web/web.go:632` |
| `GET` | `/admin/actions/runners/{runnerid}` | `shared_actions.RunnerDetails` | `routers/web/web.go:627` |
| `POST` | `/admin/actions/runners/{runnerid}/delete` | `shared_actions.RunnerDeletePost` | `routers/web/web.go:631` |
| `GET` | `/admin/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEdit` | `routers/web/web.go:629` |
| `POST` | `/admin/actions/runners/{runnerid}/edit` | `shared_actions.RunnerEditPost` | `routers/web/web.go:630` |
| `GET` | `/admin/actions/variables` | `repo_setting.Variables` | `routers/web/web.go:605` |
| `POST` | `/admin/actions/variables/new` | `repo_setting.VariableCreate` | `routers/web/web.go:606` |
| `POST` | `/admin/actions/variables/{variable_id}/delete` | `repo_setting.VariableDelete` | `routers/web/web.go:608` |
| `POST` | `/admin/actions/variables/{variable_id}/edit` | `repo_setting.VariableUpdate` | `routers/web/web.go:607` |
| `GET` | `/admin/applications` | `admin.Applications` | `routers/web/web.go:988` |
| `POST` | `/admin/applications/oauth2` | `admin.ApplicationsPost` | `routers/web/web.go:989` |
| `GET` | `/admin/applications/oauth2/{id}` | `admin.EditApplication` | `routers/web/web.go:991` |
| `POST` | `/admin/applications/oauth2/{id}` | `admin.EditApplicationPost` | `routers/web/web.go:991` |
| `POST` | `/admin/applications/oauth2/{id}/delete` | `admin.DeleteApplication` | `routers/web/web.go:993` |
| `POST` | `/admin/applications/oauth2/{id}/regenerate_secret` | `admin.ApplicationsRegenerateSecret` | `routers/web/web.go:992` |
| `GET` | `/admin/auths` | `admin.Authentications` | `routers/web/web.go:974` |
| `GET` | `/admin/auths/new` | `admin.NewAuthSource` | `routers/web/web.go:975` |
| `POST` | `/admin/auths/new` | `admin.NewAuthSourcePost` | `routers/web/web.go:975` |
| `GET` | `/admin/auths/{authid}` | `admin.EditAuthSource` | `routers/web/web.go:976` |
| `POST` | `/admin/auths/{authid}` | `admin.EditAuthSourcePost` | `routers/web/web.go:977` |
| `POST` | `/admin/auths/{authid}/delete` | `admin.DeleteAuthSource` | `routers/web/web.go:978` |
| `GET` | `/admin/config` | `admin.Config` | `routers/web/web.go:905` |
| `POST` | `/admin/config` | `admin.ChangeConfig` | `routers/web/web.go:906` |
| `GET` | `/admin/config/settings` | `admin.ConfigSettings` | `routers/web/web.go:909` |
| `POST` | `/admin/config/test_cache` | `admin.TestCache` | `routers/web/web.go:908` |
| `POST` | `/admin/config/test_mail` | `admin.SendTestMail` | `routers/web/web.go:907` |
| `GET` | `/admin/emails` | `admin.Emails` | `routers/web/web.go:937` |
| `POST` | `/admin/emails/activate` | `admin.ActivateEmail` | `routers/web/web.go:938` |
| `POST` | `/admin/emails/delete` | `admin.DeleteEmail` | `routers/web/web.go:939` |
| `GET` | `/admin/federation/hosts` | `admin.FederationHosts` | `routers/web/web.go:1013` |
| `GET` | `/admin/federation/hosts/{id}` | `admin.FederationHost` | `routers/web/web.go:1015` |
| `GET` | `/admin/federation/users` | `admin.FederationUsers` | `routers/web/web.go:1014` |
| `GET` | `/admin/hooks` | `admin.DefaultOrSystemWebhooks` | `routers/web/web.go:959` |
| `POST` | `/admin/hooks/delete` | `admin.DeleteDefaultOrSystemWebhook` | `routers/web/web.go:960` |
| `GET` | `/admin/hooks/{id}` | `repo_setting.WebhookEdit` | `routers/web/web.go:962` |
| `POST` | `/admin/hooks/{id}` | `repo_setting.WebhookUpdate` | `routers/web/web.go:963` |
| `POST` | `/admin/hooks/{id}/replay/{uuid}` | `repo_setting.WebhookReplay` | `routers/web/web.go:964` |
| `GET` | `/admin/moderation/reports` | `admin.AbuseReports` | `routers/web/web.go:1005` |
| `GET` | `/admin/moderation/reports/type/{type:1\|2\|3\|4}/id/{id}` | `admin.AbuseReportDetails` | `routers/web/web.go:1006` |
| `GET` | `/admin/monitor/cron` | `admin.CronTasks` | `routers/web/web.go:914` |
| `GET` | `/admin/monitor/diagnosis` | `admin.MonitorDiagnosis` | `routers/web/web.go:923` |
| `GET` | `/admin/monitor/queue` | `admin.Queues` | `routers/web/web.go:917` |
| `GET` | `/admin/monitor/queue/{qid}` | `admin.QueueManage` | `routers/web/web.go:919` |
| `POST` | `/admin/monitor/queue/{qid}/remove-all-items` | `admin.QueueRemoveAllItems` | `routers/web/web.go:921` |
| `POST` | `/admin/monitor/queue/{qid}/set` | `admin.QueueSet` | `routers/web/web.go:920` |
| `GET` | `/admin/monitor/stacktrace` | `admin.Stacktrace` | `routers/web/web.go:915` |
| `POST` | `/admin/monitor/stacktrace/cancel/{pid}` | `admin.StacktraceCancel` | `routers/web/web.go:916` |
| `GET` | `/admin/monitor/stats` | `admin.MonitorStats` | `routers/web/web.go:913` |
| `GET` | `/admin/notices` | `admin.Notices` | `routers/web/web.go:982` |
| `POST` | `/admin/notices/delete` | `admin.DeleteNotices` | `routers/web/web.go:983` |
| `POST` | `/admin/notices/empty` | `admin.EmptyNotices` | `routers/web/web.go:984` |
| `GET` | `/admin/orgs` | `admin.Organizations` | `routers/web/web.go:943` |
| `GET` | `/admin/packages` | `admin.Packages` | `routers/web/web.go:953` |
| `POST` | `/admin/packages/cleanup` | `admin.CleanupExpiredData` | `routers/web/web.go:955` |
| `POST` | `/admin/packages/delete` | `admin.DeletePackageVersion` | `routers/web/web.go:954` |
| `GET` | `/admin/repos` | `admin.Repos` | `routers/web/web.go:947` |
| `POST` | `/admin/repos/delete` | `admin.DeleteRepo` | `routers/web/web.go:949` |
| `GET` | `/admin/repos/unadopted` | `admin.UnadoptedRepos` | `routers/web/web.go:948` |
| `POST` | `/admin/repos/unadopted` | `admin.AdoptOrDeleteRepository` | `routers/web/web.go:948` |
| `GET` | `/admin/self_check` | `admin.SelfCheck` | `routers/web/web.go:901` |
| `GET` | `/admin/system_status` | `admin.SystemStatus` | `routers/web/web.go:897` |
| `GET` | `/admin/users` | `admin.Users` | `routers/web/web.go:927` |
| `GET` | `/admin/users/new` | `admin.NewUser` | `routers/web/web.go:928` |
| `POST` | `/admin/users/new` | `admin.NewUserPost` | `routers/web/web.go:928` |
| `GET` | `/admin/users/{userid}` | `admin.ViewUser` | `routers/web/web.go:929` |
| `POST` | `/admin/users/{userid}/avatar` | `admin.AvatarPost` | `routers/web/web.go:932` |
| `POST` | `/admin/users/{userid}/avatar/delete` | `admin.DeleteAvatar` | `routers/web/web.go:933` |
| `POST` | `/admin/users/{userid}/delete` | `admin.DeleteUser` | `routers/web/web.go:931` |
| `GET` | `/admin/users/{userid}/edit` | `admin.EditUser` | `routers/web/web.go:930` |
| `POST` | `/admin/users/{userid}/edit` | `admin.EditUserPost` | `routers/web/web.go:930` |
| `GET` | `/admin/{configType:default-hooks\|system-hooks}/{type}/new` | `repo_setting.WebhookNew` | `routers/web/web.go:969` |
| `POST` | `/admin/{configType:default-hooks\|system-hooks}/{type}/new` | `repo_setting.WebhookCreate` | `routers/web/web.go:970` |


## 6. Вне основного web-роутера

### 6.1 Режим установки (`routers/install/routes.go`, не входит в 750)

| Метод | Путь | Handler |
|---|---|---|
| `GET` | `/` | `install.Install` |
| `POST` | `/` | `install.SubmitInstall` (форма `InstallForm`) |
| `GET` | `/post-install` | `install.InstallDone` |
| `GET` | `/api/healthz` | `healthcheck.Check` |
| `GET`, `HEAD` | `/assets/*` | `public.FileHandlerFunc()` |

### 6.2 Исключённые REST/протокольные монтирования (`routers/init.go`)

- `/api/v1` — официальный REST API (Swagger 2.0 `/swagger.v1.json`).
- `/api/forgejo/v1` — Forgejo-specific REST API.
- `/api/internal` — внутренние API (не для браузера).
- `/api/packages` — API пакетных менеджеров.
- `/v2` — OCI container registry.
- `/api/actions`, `/api/actions_pipeline`, `/api/actions_pipeline/v4` —
  внутренние API Actions (при `Actions.Enabled`).

## 7. Воспроизведение

Парсер: `/tmp/opencode/extract_routes.py` (временный файл вне репозитория
FEA), генератор документа: `/tmp/opencode/generate_browser_doc.py`.
Исходники: клон Forgejo `v17.0.4` в `/tmp/opencode/forgejo`.

```bash
python3 /tmp/opencode/extract_routes.py >/tmp/opencode/extract.log 2>&1
python3 /tmp/opencode/generate_browser_doc.py
```

При обновлении исходников Forgejo нужно повторить извлечение и сверить
количество записей и дифф каталога.
