# Forgejo: ограничения и контекст для FEA

Проверено на инстансе `17.0.4+gitea-1.22.0`.

## Что важно учитывать

### 1. Крупные scope у токенов

Токены Forgejo ограничиваются группами маршрутов:

- `read:issue` / `write:issue`
- `read:repository` / `write:repository`
- `read:organization` / `write:organization`
- и т.п.

`write:issue` даёт не только создание ишуя, но и редактирование, закрытие,
удаление, работу с лейблами и майлстоунами. Отдельного права «только добавить
ишуй в проект» в 17.0.4 нет.

С версии 15 есть repo-specific токены, но набор scope для них ограничен
(`repository`/`issue`), и это всё равно не action-level права.

### 2. Нет REST API проектов в 17.0.4

Проверенные пути, которые возвращают `404`:

- `/api/v1/orgs/{org}/projects`
- `/api/v1/repos/{owner}/{repo}/projects`
- `/api/v1/projects`

При этом в веб-интерфейсе проекты есть, и ишуй можно добавить в проект через
форму/сессию. Фактические браузерные маршруты (полный каталог —
[`forgejo-browser-api.md`](forgejo-browser-api.md)):

- проекты владельца/организации: `/{username}/-/projects` (`GET` список,
  `GET .../{id}` доска, `POST .../{id}/{columnID}/move` и т.п.);
- проекты репозитория: `/{username}/{reponame}/projects`;
- добавление/удаление ишуя: `POST /{username}/{reponame}/{issues|pulls}/projects`
  с `application/x-www-form-urlencoded`: `id=<projectID>` и
  `issue_ids=<internalID>[,<internalID>...]` (`id=0` или нечисловой `id` —
  удалить из проекта; UI шлёт `id=undefined`, что трактуется как `0`).
  Ответ `200 {"ok":true}` не гарантирует изменение (см.
  `forgejo-browser-api.md` §4.3/§4.6).

### 3. Project API уже в upstream

В upstream Forgejo смержены PR:

- `#14723` — endpoints `/projects/{project_id}` и новые scope
  `read:project` / `write:project`;
- `#15145` — endpoints `/projects/{project_id}/issues`, включая
  `POST .../projects/{project_id}/issues` (добавление ишуя в проект).

Это значит, что после релиза с этими изменениями FEA сможет переключить
операции с web-адаптера на официальный API и отдельный scope `write:project`.
До этого web-адаптер — временный обход.

### 4. Почему не подходит простой cookie-proxy

Идея «читать cookie; если совпала с конфигом — проверять URL по whitelist;
иначе пропускать» рабочая только как временный костыль и имеет проблемы:

- при прямом доступе к Forgejo прокси обходится;
- cookie — полная сессия пользователя, а не ограниченный токен;
- whitelist только по URL не валидирует тело формы (`project_id`, `column_id`,
  `issue_ids`) и метод;
- не решает cross-origin/CSRF-защиту (Forgejo проверяет `Sec-Fetch-Site`/`Origin`);
- «не совпало — пропускаем» означает, что прокси не контролирует остальные
  способы аутентификации;
- сессия истекает, конфиг нужно обновлять.

FEA решает это иначе: агент получает собственный токен, cookie остаётся внутри
FEA, права описываются действиями и ресурсами, а не наличием cookie.

### 5. Cross-origin защита без `_csrf`

В Forgejo 17.0.4 нет CSRF-токена `_csrf` и скрытых полей с ним. Для
небезопасных методов на UI-маршрутах применяется Go
`http.NewCrossOriginProtection()` (`routers/web/web.go:249-313`): запрос
проходит при `Sec-Fetch-Site: same-origin` или при совпадении `Origin` с хостом
Forgejo, иначе возвращается `403`. Исключения (`DisableCSRF`/`ignoreCSRF`) —
Git HTTP, Git LFS, OAuth token/keys/introspect и `/login/oauth/userinfo`.
Web-адаптер должен отправлять cookie сессии и same-origin заголовки
самостоятельно.

## Рекомендуемый режим FEA для Forgejo

1. Бот-аккаунт Forgejo с минимальной ролью в организации (только нужные units,
   без прав на код и админку).
2. Для официальных операций — PAT бот-аккаунта с минимальными scope.
3. Для `project.issue.add` (пока нет API) — сохранённая веб-сессия бот-аккаунта
   внутри FEA + заголовок `Sec-Fetch-Site: same-origin` (CSRF-токен в 17.0.4 не
   используется).
4. После обновления Forgejo до версии с Project API — переключить операцию на
   официальный API и `write:project`, web-адаптер отключить.
