# Задача: задавать PAT Forgejo через web-UI при создании/редактировании action-токена

- **Статус:** реализована (2026-12-22, FEA 0.2.5).
- **Тип:** фича FEA (web-UI + control API + хранение + API-адаптер).
- **Источник:** требование пользователя от 2026-12-22; контекст — инцидент
  [`../incidents/2026-12-22-action-api-upstream-404.md`](../incidents/2026-12-22-action-api-upstream-404.md).
- **Реализация:** `fea/crypto.py` (`encrypt_pat`/`decrypt_pat`, AAD
  `fea-forgejo-pat-v1`), `fea/db.py` (колонки `pat_ciphertext`/`pat_checked_at`
  и миграция), `fea/forgejo/client.py` (`verify_pat`, выбор PAT по
  `forgejo_user_id` с fallback), `fea/services/control.py` (валидация и
  сохранение/очистка), control API `POST/DELETE
  /api/v1/forgejo-users/{id}/pat` и `forgejo_pat` в `TokenCreate`/`TokenUpdate`,
  web-UI (`token-modal`, `forgejo-modal`), OpenAPI, документация, тесты
  (`tests/test_pat.py`).

## Проблема

Сейчас PAT Forgejo для REST API задаётся только через конфиг/окружение FEA:
`forgejo_token` в YAML или `FEA_FORGEJO_TOKEN` в `.env`/`docker-compose`
(см. `config.example.yml`, `.env.example`, `docker-compose.yml`). Чтобы
поменять или выпустить PAT, нужно править `.env` и пересоздавать контейнер.

Без PAT FEA ходит в Forgejo анонимно: приватные репозитории отвечают `404`,
REST-эндпоинты issues/лейблов/комментариев не работают (`token_configured=False`
в логах). При этом `GET /api/v1/me` action-токена продолжает отвечать `200`,
поэтому проблема неочевидна.

## Требование пользователя

> Должна быть возможность указывать PAT не в `.env`, а в web-UI при
> редактировании/создании FEA action-токена доступа.

## Что нужно сделать

1. **Хранение PAT в FEA.**
   - Хранить PAT в БД в зашифрованном виде (AES-GCM, как cookie сессии
     Forgejo; отдельный AAD/версия, например `fea-forgejo-pat-v1`).
   - Не возвращать PAT в API-ответах, web-UI, логах и аудите; в UI после
     сохранения показывать только статус «PAT задан / не задан» (и, при
     желании, когда проверен/какой логин подтверждён).
   - Миграция существующей SQLite-БД (nullable-колонка/таблица).
2. **Привязка PAT.**
   - Согласовать модель с `docs/vision.md` («Forgejo user — аккаунт, от
     имени которого FEA ходит в Forgejo; хранится cookie/PAT этого
     аккаунта»): PAT логично хранить у **пользователя Forgejo**
     (`forgejo_users`), а не у каждого action-токена, т.к. несколько
     action-токенов одного бота используют один PAT.
   - В редакторе action-токена (создание/редактирование) дать поле для
     ввода/замены PAT выбранного пользователя Forgejo; в модалке
     пользователя Forgejo — также возможность задать/обновить PAT.
   - Уточнить у пользователя, если нужен именно отдельный PAT на каждый
     action-токен.
3. **Control API.**
   - Эндпоинт(ы) для сохранения/обновления/очистки PAT у пользователя
     Forgejo (например, `POST /api/v1/forgejo-users/{id}/token`) и/или
     параметр в создании/редактировании action-токена.
   - Валидация при сохранении: проверить PAT запросом к Forgejo
     (`GET /api/v1/user` с `Authorization: token <PAT>`) и сверить логин с
     `forgejo_users.username`; невалидный/просроченный/чужой PAT отклонять.
   - Учесть CSRF, rate limit, права ролей (`admin`/`user`), аудит без секрета.
   - Обновить OpenAPI и `docs/openapi.json`.
4. **Использование PAT в рантайме.**
   - REST-клиент (`ForgejoAPIClient`) должен брать PAT пользователя Forgejo,
     привязанного к action-токену (`ctx.forgejo_user_id`), а не только
     глобальный `settings.forgejo_token`.
   - Сохранить обратную совместимость: `forgejo_token`/`FEA_FORGEJO_TOKEN` как
     fallback (и для CLI/стендов без UI-настройки).
   - Диагностика в логах: `token_configured` с учётом выбранного пользователя;
     не логировать сам PAT.
   - Проверить работу нескольких пользователей Forgejo с разными PAT.
5. **Web-UI.**
   - Поле PAT в редакторе action-токена (при создании/редактировании) и/или
     в модалке пользователя Forgejo; `type=password`, пустое поле при
     редактировании = «не менять», отдельная кнопка «очистить PAT».
   - Обновить подсказки/статусы, не показывать секрет после сохранения.
6. **Тесты и документация.**
   - Тесты: шифрование/расшифровка, отсутствие PAT в DTO/логах/аудите,
     валидация PAT, fallback на env, выбор PAT по `forgejo_user_id`,
     права/CSRF, миграция БД.
   - Обновить `README.md`, `docs/api.md`, `docs/architecture.md`,
     `docs/security.md`, `docs/vision.md`; при необходимости скриншоты.

## Критерии готовности

- В web-UI можно создать/отредактировать action-токен и указать PAT
  пользователя Forgejo без правки `.env` и пересоздания контейнера.
- PAT хранится зашифрованным, не отдаётся наружу и не пишется в логи/аудит.
- REST-запросы action-токена к приватным репозиториям работают с заданным PAT
  (issues/лейблы/комментарии), fallback на `FEA_FORGEJO_TOKEN` сохранён.
- Тесты и OpenAPI-артефакт актуальны.

## Решённые вопросы

- PAT хранится у **пользователя Forgejo** (`forgejo_users`) и общий для всех
  его action-токенов.
- PAT могут задавать/очищать все FEA-пользователи (`admin` и `user`) — по
  аналогии с cookie; для чужого action-токена `PATCH /tokens/{id}` по-прежнему
  скрыт (404).
- В UI показываются только `has_pat` («PAT задан/не задан») и
  `pat_checked_at`; логин уже отображается как имя пользователя Forgejo, сам
  PAT и срок его действия не возвращаются и не показываются.
