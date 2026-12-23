from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _strip_nonempty_title(value: str) -> str:
    text = value.strip()
    if not text:
        raise ValueError("title must not be blank")
    return text


def _normalize_hex_color(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if not _HEX_COLOR_RE.match(text):
        raise ValueError("color must be a hex color in #rrggbb format such as #c320f6")
    return text.lower()


class IssueCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(default="", max_length=65536)
    labels: list[int] | None = Field(default=None, max_length=100)
    assignees: list[str] | None = Field(default=None, max_length=100)
    milestone: int | None = Field(default=None, ge=1)
    due_date: str | None = Field(default=None, max_length=64)
    closed: bool | None = None


class IssueUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    body: str | None = Field(default=None, max_length=65536)
    state: Literal["open", "closed"] | None = None
    labels: list[int | str] | None = Field(default=None, max_length=100)
    assignees: list[str] | None = Field(default=None, max_length=100)
    milestone: int | None = Field(default=None, ge=1)
    due_date: str | None = Field(default=None, max_length=64)
    unset_due_date: bool | None = None


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=65536)


class CommentUpdate(BaseModel):
    body: str = Field(min_length=1, max_length=65536)


class LabelsRequest(BaseModel):
    labels: list[int | str] = Field(default_factory=list, max_length=100)


class ProjectCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=65536)
    template_type: Literal["none", "basic_kanban", "bug_triage"] = "none"
    card_type: Literal["text_only", "images_and_text"] = "images_and_text"

    _validate_title = field_validator("title")(_strip_nonempty_title)


class ProjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=65536)
    card_type: Literal["text_only", "images_and_text"] | None = None
    state: Literal["open", "closed"] | None = None

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_nonempty_title(value)


class ProjectColumnCreate(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    color: str | None = Field(default=None, max_length=7)

    _validate_title = field_validator("title")(_strip_nonempty_title)
    _validate_color = field_validator("color")(_normalize_hex_color)


class ProjectColumnUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    color: str | None = Field(default=None, max_length=7)

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_nonempty_title(value)

    _validate_color = field_validator("color")(_normalize_hex_color)


class ProjectColumnsMove(BaseModel):
    column_ids: list[int] = Field(min_length=1, max_length=100)


class ProjectIssueAdd(BaseModel):
    repo: str = Field(min_length=1, max_length=255)
    issue_index: int = Field(ge=1)
    column_id: int | None = Field(default=None, ge=1)


class ProjectIssueMove(BaseModel):
    repo: str = Field(min_length=1, max_length=255)
    column_id: int = Field(ge=1)
    sorting: int = Field(default=0, ge=0)


# ---- FEA auth / control plane requests ----------------------------------


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class FeaUserCreate(BaseModel):
    username: str = Field(
        min_length=3,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$",
    )
    role: Literal["admin", "user"] = "user"
    password: str | None = Field(default=None, min_length=8, max_length=256)


class FeaUserUpdate(BaseModel):
    role: Literal["admin", "user"] | None = None
    status: Literal["active", "disabled"] | None = None


class ForgejoCredentialsIn(BaseModel):
    cookie: str = Field(min_length=1, max_length=16384)


class ForgejoPatIn(BaseModel):
    pat: str = Field(
        min_length=1,
        max_length=4096,
        description="Personal access token пользователя Forgejo (не возвращается API).",
    )


class TokenCreate(BaseModel):
    kind: Literal["action", "control"] = "action"
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    forgejo_user_id: int | None = Field(default=None, ge=1)
    claims_yaml: str | None = Field(default=None, max_length=70000)
    claims: dict[str, Any] | None = None
    forgejo_pat: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description=(
            "Необязательный PAT выбранного пользователя Forgejo: проверяется "
            "через `GET /api/v1/user` и сохраняется зашифрованным. Не "
            "возвращается в ответах, UI и аудите."
        ),
    )

    @model_validator(mode="after")
    def _exactly_one_claims_source(self) -> "TokenCreate":
        if (self.claims_yaml is None) == (self.claims is None):
            raise ValueError("Provide exactly one of claims_yaml or claims")
        return self


class TokenUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    forgejo_user_id: int | None = Field(default=None, ge=1)
    claims_yaml: str | None = Field(default=None, max_length=70000)
    claims: dict[str, Any] | None = None
    forgejo_pat: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description=(
            "Необязательный новый PAT пользователя Forgejo токена: проверяется "
            "и сохраняется зашифрованным. Пустое/отсутствующее значение PAT не "
            "меняет; для очистки используйте DELETE `/forgejo-users/{id}/pat`."
        ),
    )

    @model_validator(mode="after")
    def _at_most_one_claims_source(self) -> "TokenUpdate":
        if self.claims_yaml is not None and self.claims is not None:
            raise ValueError("Provide at most one of claims_yaml or claims")
        return self


class TokenReissue(BaseModel):
    ttl_minutes: int | None = Field(
        default=None,
        ge=1,
        le=5256000,
        validation_alias=AliasChoices(
            "ttl_minutes", "minutes", "expires_in_minutes"
        ),
        description=(
            "Новый срок действия: текущее время + указанное число минут. "
            "Если не задан, срок и claims сохраняются."
        ),
    )


class TokenValidateRequest(BaseModel):
    claims_yaml: str = Field(min_length=1, max_length=70000)


class TokenValidateOut(BaseModel):
    claims: dict[str, Any]
    claims_yaml: str


# ---- response models (OpenAPI + DTO allowlist) --------------------------


class ErrorDetail(BaseModel):
    code: str = Field(description="Машиночитаемый код ошибки, например `PERMISSION_DENIED`.")
    message: str = Field(description="Человекочитаемое описание ошибки без секретов.")


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class HealthOut(BaseModel):
    status: str = Field(description="`ok`, если сервис отвечает.")
    version: str = Field(description="Версия FEA.")


class MeOut(BaseModel):
    token_id: int = Field(description="ID action-токена.")
    kind: str = Field(description="Вид токена: `action` или `control`.")
    name: str = Field(description="Имя токена, заданное при выпуске.")
    owner: str = Field(description="Владелец токена (`owner`).")
    forgejo_user_id: int | None = Field(
        default=None, description="ID привязанного пользователя Forgejo."
    )
    token_prefix: str = Field(description="Публичный префикс токена без секрета.")
    expires_at: str = Field(description="Срок действия в ISO 8601.")
    claims: dict[str, Any] = Field(description="Действующие claims токена.")


class LabelOut(BaseModel):
    id: int | None = Field(default=None, description="ID лейбла.")
    name: str | None = Field(default=None, description="Имя лейбла.")
    color: str | None = Field(default=None, description="Цвет в hex без `#`.")
    description: str = Field(default="", description="Описание лейбла.")


class MilestoneOut(BaseModel):
    id: int | None = Field(default=None, description="ID майлстоуна.")
    title: str | None = Field(default=None, description="Название майлстоуна.")


class IssueOut(BaseModel):
    index: int | None = Field(
        default=None, description="Номер ишуя в репозитории (issue index/number)."
    )
    title: str = Field(description="Заголовок.")
    body: str = Field(description="Текст ишуя.")
    state: str = Field(description="`open` или `closed`.")
    author: str | None = Field(default=None, description="Логин автора.")
    assignees: list[str] = Field(default_factory=list, description="Логины исполнителей.")
    labels: list[LabelOut] = Field(default_factory=list, description="Лейблы ишуя.")
    milestone: MilestoneOut | None = Field(
        default=None, description="Майлстоун, если задан."
    )
    comments_count: int = Field(default=0, description="Количество комментариев.")
    is_locked: bool = Field(default=False, description="Заблокирован ли ишуй.")
    is_pull_request: bool = Field(
        default=False, description="Является ли запись pull request-ом."
    )
    created_at: str | None = Field(default=None, description="Дата создания (ISO 8601).")
    updated_at: str | None = Field(
        default=None, description="Дата обновления (ISO 8601)."
    )
    closed_at: str | None = Field(
        default=None, description="Дата закрытия (ISO 8601), если закрыт."
    )
    due_date: str | None = Field(default=None, description="Дедлайн (ISO 8601).")
    url: str | None = Field(
        default=None, description="Относительный URL ишуя в Forgejo."
    )


class CommentOut(BaseModel):
    id: int | None = Field(default=None, description="ID комментария.")
    body: str = Field(description="Текст комментария.")
    author: str | None = Field(default=None, description="Логин автора.")
    created_at: str | None = Field(default=None, description="Дата создания (ISO 8601).")
    updated_at: str | None = Field(
        default=None, description="Дата обновления (ISO 8601)."
    )
    url: str | None = Field(
        default=None, description="Относительный URL комментария в Forgejo."
    )


class ProjectOut(BaseModel):
    id: int = Field(description="ID проекта.")
    owner: str = Field(description="Владелец проекта: пользователь или организация.")
    title: str = Field(description="Название проекта.")
    state: str = Field(description="`open` или `closed`.")
    url: str | None = Field(
        default=None, description="Относительный URL проекта в Forgejo."
    )


class ProjectCardOut(BaseModel):
    project_id: int = Field(description="ID проекта.")
    column_id: int | None = Field(default=None, description="ID колонки.")
    column_title: str | None = Field(default=None, description="Название колонки.")
    repo: str | None = Field(
        default=None, description="Репозиторий в виде `owner/repo`."
    )
    issue_index: int | None = Field(default=None, description="Номер ишуя в репозитории.")
    title: str = Field(description="Заголовок ишуя.")
    url: str | None = Field(
        default=None, description="Относительный URL ишуя в Forgejo."
    )


class ProjectColumnOut(BaseModel):
    id: int = Field(description="ID колонки.")
    title: str = Field(description="Название колонки.")
    sorting: int = Field(default=0, description="Порядок колонки на доске.")
    color: str | None = Field(
        default=None, description="Цвет колонки в формате `#rrggbb`, если задан."
    )
    default: bool = Field(
        default=False,
        description="Является ли колонка колонкой по умолчанию для новых карточек.",
    )
    issues: list[ProjectCardOut] = Field(
        default_factory=list, description="Карточки ишуев в колонке."
    )


class BoardOut(BaseModel):
    id: int = Field(description="ID проекта.")
    owner: str = Field(description="Владелец проекта: пользователь или организация.")
    title: str = Field(description="Название проекта.")
    state: str = Field(default="open", description="`open` или `closed`.")
    columns: list[ProjectColumnOut] = Field(
        default_factory=list, description="Колонки доски в порядке отображения."
    )


class IssueListOut(BaseModel):
    items: list[IssueOut]
    page: int = Field(description="Номер страницы.")
    limit: int = Field(description="Размер страницы.")


class CommentListOut(BaseModel):
    items: list[CommentOut]
    page: int = Field(description="Номер страницы.")
    limit: int = Field(description="Размер страницы.")


class LabelListOut(BaseModel):
    items: list[LabelOut]


class ProjectListOut(BaseModel):
    items: list[ProjectOut]
    page: int = Field(description="Номер страницы.")
    state: str = Field(description="Запрошенное состояние проектов.")


class ProjectIssuesOut(BaseModel):
    project_id: int = Field(description="ID проекта.")
    owner: str = Field(description="Владелец проекта: пользователь или организация.")
    items: list[ProjectCardOut]


class ProjectRemovalOut(BaseModel):
    project_id: int = Field(description="ID проекта.")
    repo: str = Field(description="Репозиторий в виде `owner/repo`.")
    issue_index: int = Field(description="Номер ишуя в репозитории.")
    removed: bool = Field(
        description="`true`, если карточка была в проекте и удалена; `false` — её там не было."
    )


class ProjectDeletedOut(BaseModel):
    project_id: int = Field(description="ID проекта.")
    deleted: bool = Field(description="`true`, если проект удалён.")


class ProjectColumnDeletedOut(BaseModel):
    project_id: int = Field(description="ID проекта.")
    column_id: int = Field(description="ID колонки.")
    deleted: bool = Field(description="`true`, если колонка удалена.")


# ---- FEA users, sessions, control plane responses -----------------------


class FeaUserOut(BaseModel):
    id: int = Field(description="ID пользователя FEA.")
    username: str = Field(description="Логин пользователя FEA.")
    role: str = Field(description="Роль: `admin` или `user`.")
    status: str = Field(description="Статус: `active` или `disabled`.")
    must_change_password: bool = Field(
        description="Нужно ли сменить пароль при следующем входе."
    )
    created_at: str = Field(description="Дата создания (ISO 8601).")
    updated_at: str = Field(description="Дата обновления (ISO 8601).")
    last_login_at: str | None = Field(default=None, description="Последний вход.")
    token_count: int | None = Field(
        default=None, description="Количество токенов, принадлежащих пользователю."
    )


class FeaUserCreatedOut(FeaUserOut):
    temporary_password: str = Field(
        description="Временный пароль. Показывается один раз; при входе требуется смена."
    )


class FeaUserPasswordResetOut(BaseModel):
    fea_user_id: int = Field(description="ID пользователя FEA.")
    temporary_password: str = Field(
        description="Новый временный пароль. Показывается один раз."
    )
    must_change_password: bool = Field(default=True)


class FeaUserListOut(BaseModel):
    items: list[FeaUserOut]


class LoginOut(BaseModel):
    access_token: str = Field(description="Короткоживущий JWT FEA-пользователя.")
    token_type: str = Field(default="bearer", description="Тип токена: `bearer`.")
    expires_at: str = Field(description="Срок действия JWT (ISO 8601).")
    csrf_token: str = Field(
        description="CSRF-токен для заголовка `X-FEA-CSRF` при cookie-аутентификации."
    )
    fea_user: FeaUserOut


class SessionOut(BaseModel):
    fea_user: FeaUserOut
    csrf_token: str = Field(description="CSRF-токен для изменяющих запросов из UI.")
    expires_at: str = Field(description="Срок действия текущей сессии (ISO 8601).")
    via: str = Field(description="Способ аутентификации: `cookie`, `jwt` или `control_token`.")


class LogoutOut(BaseModel):
    ok: bool = Field(default=True)


class PasswordChangedOut(BaseModel):
    ok: bool = Field(default=True)
    fea_user: FeaUserOut


class ForgejoUserOut(BaseModel):
    id: int = Field(description="ID пользователя Forgejo в FEA.")
    base_url: str = Field(description="Базовый URL Forgejo.")
    username: str = Field(description="Логин пользователя Forgejo.")
    status: str = Field(description="Статус сессии: `active` или `expired`.")
    expires_at: str | None = Field(default=None, description="Срок сессии, если известен.")
    has_pat: bool = Field(
        default=False,
        description="Задан ли зашифрованный PAT для REST API (сам PAT не возвращается).",
    )
    pat_checked_at: str | None = Field(
        default=None,
        description="Когда PAT последний раз успешно проверен (ISO 8601).",
    )
    created_at: str = Field(description="Дата добавления (ISO 8601).")
    updated_at: str = Field(description="Дата обновления (ISO 8601).")


class ForgejoUserListOut(BaseModel):
    items: list[ForgejoUserOut]


class TokenOut(BaseModel):
    id: int = Field(description="ID токена.")
    kind: str = Field(description="Вид: `action` или `control`.")
    name: str = Field(description="Имя токена.")
    description: str = Field(default="", description="Описание токена.")
    owner_user_id: int | None = Field(
        default=None, description="ID FEA-пользователя — владельца токена."
    )
    owner_username: str | None = Field(
        default=None, description="Логин владельца токена (FEA user)."
    )
    forgejo_user_id: int | None = Field(
        default=None, description="ID пользователя Forgejo для action-токена."
    )
    forgejo_username: str | None = Field(
        default=None, description="Логин пользователя Forgejo."
    )
    token_prefix: str = Field(description="Публичный префикс без секрета.")
    claims: dict[str, Any] = Field(description="Канонические claims токена.")
    claims_yaml: str = Field(description="Канонический YAML claims.")
    expires_at: str = Field(description="Срок действия (ISO 8601).")
    created_at: str = Field(description="Дата создания (ISO 8601).")
    revoked_at: str | None = Field(default=None, description="Дата отзыва, если отозван.")
    last_used_at: str | None = Field(default=None, description="Последнее использование.")
    status: str = Field(description="`active`, `expired` или `revoked`.")
    remaining_seconds: int = Field(
        default=0, description="Сколько секунд осталось до истечения (0 — истёк)."
    )


class TokenListOut(BaseModel):
    items: list[TokenOut]


class TokenCreatedOut(TokenOut):
    token: str = Field(
        description="Полный секрет токена. Возвращается только один раз при выпуске."
    )


class TokenReissuedOut(BaseModel):
    token_id: int = Field(description="ID токена.")
    token: str = Field(description="Новый секрет токена. Показывается один раз.")
    token_prefix: str = Field(description="Публичный префикс нового секрета.")
    expires_at: str = Field(description="Срок действия токена (ISO 8601).")


class TokenRevokedOut(BaseModel):
    id: int = Field(description="ID токена.")
    revoked: bool = Field(
        description="`true`, если токен отозван этим запросом; `false` — уже был отозван."
    )


class TokenDeletedOut(BaseModel):
    id: int = Field(description="ID токена.")
    deleted: bool = Field(
        description="`true`, если токен удалён из базы без возможности восстановления."
    )


class AuditEntryOut(BaseModel):
    id: int
    ts: str
    token_id: int | None = None
    actor_id: str | None = None
    action: str | None = None
    resource: str | None = None
    method: str
    path: str
    outcome: str
    status: int
    error_code: str | None = None
    latency_ms: int
    ip: str | None = None


class AuditListOut(BaseModel):
    items: list[AuditEntryOut]
