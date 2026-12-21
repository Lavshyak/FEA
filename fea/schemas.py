from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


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


class ProjectIssueAdd(BaseModel):
    repo: str = Field(min_length=1, max_length=255)
    issue_index: int = Field(ge=1)
    column_id: int | None = Field(default=None, ge=1)


class ProjectIssueMove(BaseModel):
    repo: str = Field(min_length=1, max_length=255)
    column_id: int = Field(ge=1)
    sorting: int = Field(default=0, ge=0)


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
    owner: str = Field(description="Организация-владелец проекта.")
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
    issues: list[ProjectCardOut] = Field(
        default_factory=list, description="Карточки ишуев в колонке."
    )


class BoardOut(BaseModel):
    id: int = Field(description="ID проекта.")
    owner: str = Field(description="Организация-владелец проекта.")
    title: str = Field(description="Название проекта.")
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
    owner: str = Field(description="Организация-владелец проекта.")
    items: list[ProjectCardOut]


class ProjectRemovalOut(BaseModel):
    project_id: int = Field(description="ID проекта.")
    repo: str = Field(description="Репозиторий в виде `owner/repo`.")
    issue_index: int = Field(description="Номер ишуя в репозитории.")
    removed: bool = Field(
        description="`true`, если карточка была в проекте и удалена; `false` — её там не было."
    )
