# Задача: корректные r/w-права для read-only и write-only claims

Статус: TODO (не выполнять без отдельной просьбы)

## Контекст

В web-UI FEA в редакторе токена около каждого claim показываются тумблеры
`r` и `w` (скриншоты: `docs/screenshots/03-token-editor-claims.jpg`,
`docs/screenshots/08-new-token.jpg`). В частности, около `issue.read` есть
`w`, хотя записать что-либо в `issue.read` нельзя.

Причина — текущая реализация универсальна для всех claims:

- `fea/static/app.js`, `renderClaimToggles()`: для каждого действия из
  `KNOWN_ACTIONS` рисуются оба тумблера `r` и `w`, значение собирается в
  `r` / `w` / `rw`.
- `fea/claims.py`, `parse_claims()`: для любого claim из `_ACTION_SET`
  разрешены значения `r`, `w`, `rw`, `x`; `x` нормализуется в отсутствие
  claim. Семантика read/write для конкретного действия не проверяется.
- `Claims.has(action, mode)` возвращает `True` для `mode="write"`, если у
  claim значение `w` или `rw`, даже если действие read-only.

Фактически в сервисах read-only действия проверяются только с `mode="read"`:

- `fea/services/issues.py`:
  - `issue.read` — только `read` (строки ~59, ~103);
  - `issue.comment.read` / `issue.read` — `read` (~200);
  - `issue.label.read` / `issue.read` — `read` (~286);
  - запись требует отдельных claims: `issue.create` (`write`), `issue.update`
    (`write`), `issue.delete` (`write`), `issue.comment.create/update/delete`
    (`write`), `issue.label.write` (`write`).
- `fea/services/projects.py`:
  - `project.read`, `project.issue.list` — только `read`;
  - запись требует `project.issue.add/remove/move` (`write`).

Итог: `issue.read: w` / `issue.read: rw` (и аналогично для
`issue.comment.read`, `issue.label.read`, `project.read`,
`project.issue.list`) не даёт никаких дополнительных прав, но сохраняется
в каноническом YAML и вводит пользователя в заблуждение.

Примечание: в демо-скриншоте `docs/screenshots/02-tokens.jpg` токен
`readonly-audit` имеет полный набор прав (`issue.create: w` и т.д.) из-за
тестового seed-скрипта для съёмки, а не из-за бага FEA.

## Что нужно сделать

1. Разделить claims на категории (например, в `fea/claims.py` или отдельной
   константе, доступной и frontend):
   - read-only: `issue.read`, `issue.comment.read`, `issue.label.read`,
     `project.read`, `project.issue.list` — допустимо только `r`
     (значения `w`/`rw` нормализовать в `r` либо отклонять с понятной
     ошибкой — выбрать и зафиксировать поведение);
   - write-only: `issue.create`, `issue.delete`, `issue.comment.create`,
     `issue.comment.update`, `issue.comment.delete`, `issue.label.write`,
     `project.issue.add`, `project.issue.remove`, `project.issue.move` —
     допустимо `w` (и `rw`, если нужна явная семантика; продумать);
   - смешанные: `issue.update` — `r`/`w`/`rw` (обновление требует `write`,
     но чтение может быть отдельным правом).
2. Обновить `fea/claims.py`:
   - валидация/нормализация значений по категориям;
   - при необходимости — `Claims.has()` и `canonical_dict()/canonical_yaml()`;
   - не ломать существующие токены и `docs/openapi.json` (если схема не
     меняется, артефакт не трогать).
3. Обновить web-UI (`fea/static/app.js`, при необходимости `index.html`):
   - для read-only claims показывать только `r` (без `w`);
   - для write-only — только `w` (без `r`), либо скрывать неподходящий
     тумблер;
   - синхронизация тумблеров и YAML должна оставаться двусторонней;
   - обновить подсказки/aria-label и отображение бейджей.
4. Добавить/обновить тесты:
   - `tests/test_claims.py` — валидация/нормализация read-only и write-only
     claims;
   - `tests/test_control.py` — сохранение/валидация claims через control API,
     при необходимости проверка UI-разметки;
   - прогнать `python3 -m unittest discover -s tests`.
5. Проверить, что `python -m fea openapi --output docs/openapi.json` не даёт
   неожиданных изменений (если менялись описания/схемы — обновить артефакт
   и тест `test_openapi_artifact_is_committed_and_current`).

## Затрагиваемые файлы

- `fea/claims.py`
- `fea/static/app.js`
- `fea/static/index.html` (если понадобится)
- `tests/test_claims.py`
- `tests/test_control.py`
- при изменении API-описаний — `docs/openapi.json`

## Критерии готовности

- В UI у read-only claims нет возможности выбрать `w`.
- Сервер не принимает/нормализует бессмысленные `w`/`rw` для read-only
  claims предсказуемым образом.
- Write-claims по-прежнему работают: `issue.create: w`, `issue.update: rw`,
  `project.issue.add: w` и т.д.
- Все тесты проходят, поведение YAML-редактора и синхронизации не сломано.
