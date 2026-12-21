from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .auth import AppState, RateLimiter, TokenContext, authenticate_action, get_app_state
from .config import Settings, load_settings
from .db import Database
from .errors import FEAError
from .forgejo.client import ForgejoAPIClient
from .forgejo.web import WebSessionManager
from .schemas import (
    BoardOut,
    CommentCreate,
    CommentListOut,
    CommentOut,
    CommentUpdate,
    ErrorEnvelope,
    HealthOut,
    IssueCreate,
    IssueListOut,
    IssueOut,
    IssueUpdate,
    LabelListOut,
    LabelsRequest,
    MeOut,
    ProjectIssueAdd,
    ProjectIssueMove,
    ProjectIssuesOut,
    ProjectListOut,
    ProjectOut,
    ProjectRemovalOut,
    ProjectCardOut,
)
from .services import issues as issue_service
from .services import projects as project_service

logger = logging.getLogger("fea")

OPENAPI_DESCRIPTION = """
FEA (**Forgejo Extended API**) — action-based шлюз перед Forgejo для ИИ-агентов
и автоматизаций.

Агент не получает cookie, пароль или персональный токен Forgejo. Он получает
собственный action-токен FEA, в котором явно перечислены разрешённые действия
и ресурсы. FEA проверяет claims и выполняет операцию от имени заранее
настроенного аккаунта Forgejo: через официальный REST API, а для операций,
которых в API ещё нет (проекты/доски Forgejo 17.0.4), — через ограниченный
web-адаптер.

## Аутентификация

Все ручки, кроме `/api/v1/healthz`, требуют заголовок:

```http
Authorization: Bearer fea_act_<id>_<secret>
```

Токен проверяется по префиксу, SHA-256-хэшу секрета (constant-time), сроку
действия, отзыву и rate limit. Control-токены `fea_ctl_*` не допускаются в
action API.

## Права (claims)

Права выдаются в YAML и проверяются по принципу deny-by-default:

- действия: `issue.*`, `issue.comment.*`, `issue.label.*`, `project.*`;
- режимы: `r` — чтение, `w` — запись, `rw` — чтение и запись, `x` — запрет;
- необязательные ограничения `repos: ["Owner/repo", "Owner/*"]` и
  `projects: ["Owner/1", "Owner/ProjectName"]`.

## Формат ошибок

Ошибки всегда возвращаются в едином виде:

```json
{"error": {"code": "PERMISSION_DENIED", "message": "..."}}
```

Основные коды: `INVALID_REQUEST`, `UNAUTHENTICATED`, `PERMISSION_DENIED`,
`NOT_FOUND`, `CONFLICT`, `RATE_LIMITED`, `UPSTREAM_ERROR`,
`UPSTREAM_UNAVAILABLE`, `UPSTREAM_SESSION_EXPIRED`.

## DTO и безопасность

Ответы формируются по allowlist: сырые поля Forgejo (внутренние ID,
`repository`, `original_author`, `assets` и т.п.) наружу не отдаются.
Cookie Forgejo хранится только в зашифрованном виде и агенту не раскрывается.
Каждый запрос пишется в аудит-лог без секретов.

Подробная документация: `README.md` и каталог `docs/` репозитория.
"""

OPENAPI_TAGS = [
    {
        "name": "health",
        "description": "Проверка доступности сервиса. Аутентификация не требуется.",
    },
    {
        "name": "auth",
        "description": "Информация о текущем action-токене и его claims.",
    },
    {
        "name": "issues",
        "description": (
            "Ишуи: список, чтение, создание, обновление, закрытие/переоткрытие "
            "и удаление. Работает через официальный REST API Forgejo."
        ),
    },
    {
        "name": "comments",
        "description": "Комментарии к ишуям: список, создание, редактирование, удаление.",
    },
    {
        "name": "labels",
        "description": (
            "Лейблы репозитория и лейблы конкретного ишуя: список, полная замена, "
            "добавление и снятие."
        ),
    },
    {
        "name": "projects",
        "description": (
            "Проекты и доски организации. В Forgejo 17.0.4 у проектов нет REST API, "
            "поэтому FEA использует ограниченный web-адаптер и проверяет результат "
            "повторным чтением доски."
        ),
    },
]

COMMON_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorEnvelope, "description": "Некорректный запрос или параметры."},
    401: {"model": ErrorEnvelope, "description": "Токен отсутствует или недействителен."},
    403: {"model": ErrorEnvelope, "description": "Недостаточно прав (claims или scope)."},
    404: {"model": ErrorEnvelope, "description": "Ресурс не найден."},
    409: {"model": ErrorEnvelope, "description": "Конфликт состояния."},
    413: {"model": ErrorEnvelope, "description": "Тело запроса больше лимита."},
    429: {"model": ErrorEnvelope, "description": "Превышен rate limit токена."},
    500: {"model": ErrorEnvelope, "description": "Внутренняя ошибка FEA."},
    502: {"model": ErrorEnvelope, "description": "Ошибка Forgejo или результат не подтверждён."},
    503: {
        "model": ErrorEnvelope,
        "description": "Forgejo недоступен или upstream-сессия истекла.",
    },
}

_STATUS_CODES = {
    400: "INVALID_REQUEST",
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    405: "INVALID_REQUEST",
    409: "CONFLICT",
    413: "INVALID_REQUEST",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    502: "UPSTREAM_ERROR",
    503: "UPSTREAM_UNAVAILABLE",
}


def _error_response(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers=headers or {},
    )


def _install_openapi(app: FastAPI) -> None:
    """Add Bearer auth to the schema and mark protected operations."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            tags=OPENAPI_TAGS,
            servers=[{"url": "/", "description": "Текущий хост FEA"}],
        )
        components = schema.setdefault("components", {})
        schemes = components.setdefault("securitySchemes", {})
        schemes["ActionToken"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "fea_act_<id>_<secret>",
            "description": (
                "Action-токен FEA. Передаётся как `Authorization: Bearer "
                "fea_act_<id>_<secret>`. Control-токены `fea_ctl_*` здесь не "
                "принимаются."
            ),
        }
        for path, operations in schema.get("paths", {}).items():
            if not path.startswith("/api/v1/") or path == "/api/v1/healthz":
                continue
            for method, operation in operations.items():
                if method.lower() in {"get", "post", "put", "patch", "delete"} and isinstance(
                    operation, dict
                ):
                    operation["security"] = [{"ActionToken": []}]
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


def create_app(
    settings: Settings | None = None,
    *,
    api_client: Any | None = None,
    web_manager: Any | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    api = api_client or ForgejoAPIClient(settings)

    app = FastAPI(
        title="FEA — Forgejo Extended API",
        version=__version__,
        summary="Ограниченный action-based API к Forgejo для ИИ-агентов.",
        description=OPENAPI_DESCRIPTION,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
        openapi_tags=OPENAPI_TAGS,
        swagger_ui_parameters={
            "persistAuthorization": True,
            "displayRequestDuration": True,
            "filter": True,
        },
    )

    if web_manager is None:
        web_manager = WebSessionManager(settings, db)
    app.state.fea = AppState(
        settings=settings,
        db=db,
        api=api,
        web=web_manager,
        limiter=RateLimiter(settings.default_rate_limit),
    )

    @app.exception_handler(FEAError)
    async def handle_fea_error(request: Request, exc: FEAError) -> JSONResponse:
        request.state.error_code = exc.code
        return _error_response(exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        request.state.error_code = "INVALID_REQUEST"
        return _error_response(400, "INVALID_REQUEST", "Invalid request")

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, "INVALID_REQUEST" if exc.status_code < 500 else "UPSTREAM_ERROR")
        message = "Not found" if exc.status_code == 404 else (
            "Method not allowed" if exc.status_code == 405 else "Request failed"
        )
        request.state.error_code = code
        return _error_response(exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled error: %s", type(exc).__name__)
        request.state.error_code = "INTERNAL_ERROR"
        return _error_response(500, "INTERNAL_ERROR", "Internal server error")

    @app.middleware("http")
    async def guard_and_audit(request: Request, call_next):
        started = time.perf_counter()
        state: AppState = request.app.state.fea
        early: JSONResponse | None = None

        raw_path = request.scope.get("raw_path", b"").decode("latin1")
        lowered = raw_path.lower()
        if (
            ".." in raw_path
            or "//" in raw_path
            or "\\" in raw_path
            or "%2e" in lowered
            or ";" in raw_path
        ):
            early = _error_response(400, "INVALID_REQUEST", "Invalid request path")
            early_request_state_error = "INVALID_REQUEST"
        elif request.headers.get("x-http-method-override"):
            early = _error_response(400, "INVALID_REQUEST", "Method override is not allowed")
            early_request_state_error = "INVALID_REQUEST"
        elif request.headers.get("upgrade"):
            early = _error_response(400, "INVALID_REQUEST", "Protocol upgrade is not allowed")
            early_request_state_error = "INVALID_REQUEST"
        else:
            early_request_state_error = None
            try:
                content_length = int(request.headers.get("content-length", "0") or "0")
            except ValueError:
                content_length = 0
            if content_length > settings.max_body_bytes:
                early = _error_response(
                    413, "INVALID_REQUEST", "Request body is too large"
                )
                early_request_state_error = "INVALID_REQUEST"

        if early is not None:
            request.state.error_code = early_request_state_error
            response = early
        else:
            response = await call_next(request)

        latency_ms = int((time.perf_counter() - started) * 1000)
        if settings.audit_enabled:
            status_code = response.status_code
            if status_code < 400:
                outcome = "allow"
            elif status_code in {401, 403, 404, 429}:
                outcome = "deny"
            else:
                outcome = "upstream_error"
            token_id = getattr(request.state, "token_id", None)
            actor_id = getattr(request.state, "actor_id", None)
            error_code = getattr(request.state, "error_code", None)
            route = request.scope.get("route")
            action_path = getattr(route, "path", request.url.path) if route else request.url.path
            resource = request.url.path
            ip = request.client.host if request.client else None
            try:
                state.db.add_audit(
                    token_id=token_id,
                    actor_id=actor_id,
                    action=f"{request.method} {action_path}",
                    resource=resource,
                    method=request.method,
                    path=request.url.path,
                    outcome=outcome,
                    status=status_code,
                    error_code=error_code,
                    latency_ms=latency_ms,
                    ip=ip,
                )
            except Exception:
                logger.error("Failed to write audit log entry")
        return response

    # ---- service routes -------------------------------------------------

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/api/v1/docs")

    @app.get(
        "/api/v1/healthz",
        tags=["health"],
        summary="Проверка живости сервиса",
        description="Возвращает `ok` и версию FEA. Аутентификация не требуется.",
        response_model=HealthOut,
    )
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get(
        "/api/v1/me",
        tags=["auth"],
        summary="Текущий action-токен",
        description=(
            "Возвращает метаданные токена и действующие claims. Секрет токена "
            "никогда не возвращается."
        ),
        response_model=MeOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def me(
        request: Request, ctx: TokenContext = Depends(authenticate_action)
    ) -> dict[str, Any]:
        return {
            "token_id": ctx.token_id,
            "kind": ctx.kind,
            "name": ctx.name,
            "owner": ctx.owner,
            "forgejo_user_id": ctx.forgejo_user_id,
            "token_prefix": ctx.token_prefix,
            "expires_at": ctx.row["expires_at"],
            "claims": ctx.claims.canonical_dict(),
        }

    # ---- issues ---------------------------------------------------------

    @app.get(
        "/api/v1/repos/{owner}/{repo}/issues",
        tags=["issues"],
        summary="Список ишуев",
        description=(
            "Постраничный список ишуев репозитория. Требует claim `issue.read` "
            "с режимом `r` или `rw` и доступ к репозиторию."
        ),
        response_model=IssueListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_issues(
        request: Request,
        owner: str,
        repo: str,
        state: str = Query("open", description="`open`, `closed` или `all`."),
        page: int = Query(1, description="Номер страницы, начиная с 1."),
        limit: int = Query(30, description="Размер страницы, от 1 до 100."),
        q: str | None = Query(None, description="Поисковый запрос."),
        sort: str | None = Query(None, description="Поле/направление сортировки Forgejo."),
        labels: str | None = Query(None, description="Фильтр по лейблам (через запятую)."),
        milestones: str | None = Query(None, description="Фильтр по майлстоунам."),
        since: str | None = Query(None, description="Нижняя граница даты обновления."),
        before: str | None = Query(None, description="Верхняя граница даты обновления."),
        created_by: str | None = Query(None, description="Фильтр по автору."),
        assigned_by: str | None = Query(None, description="Фильтр по исполнителю."),
        mentioned_by: str | None = Query(None, description="Фильтр по упоминанию."),
        type: str | None = Query(None, description="`issues` или `pulls`."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.list_issues(
            get_app_state(request),
            ctx,
            owner,
            repo,
            issue_state=state,
            page=page,
            limit=limit,
            q=q,
            sort=sort,
            labels=labels,
            milestones=milestones,
            since=since,
            before=before,
            created_by=created_by,
            assigned_by=assigned_by,
            mentioned_by=mentioned_by,
            issue_type=type,
        )

    @app.post(
        "/api/v1/repos/{owner}/{repo}/issues",
        status_code=201,
        tags=["issues"],
        summary="Создать ишуй",
        description=(
            "Создаёт ишуй. Требует claim `issue.create` с режимом `w` или `rw`. "
            "Лейблы, исполнители и майлстоун передаются в теле запроса."
        ),
        response_model=IssueOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_issue(
        request: Request,
        owner: str,
        repo: str,
        payload: IssueCreate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.create_issue(
            get_app_state(request), ctx, owner, repo, payload
        )

    @app.get(
        "/api/v1/repos/{owner}/{repo}/issues/{index}",
        tags=["issues"],
        summary="Получить ишуй",
        description="Возвращает ишуй по номеру. Требует claim `issue.read`.",
        response_model=IssueOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def get_issue(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.get_issue(
            get_app_state(request), ctx, owner, repo, index
        )

    @app.patch(
        "/api/v1/repos/{owner}/{repo}/issues/{index}",
        tags=["issues"],
        summary="Обновить ишуй",
        description=(
            "Частично обновляет ишуй (`title`, `body`, `state`, `assignees`, "
            "`labels`, `milestone`, `due_date`, `unset_due_date`). Закрытие и "
            "переоткрытие — через `state`. Для `labels` дополнительно нужен "
            "claim `issue.label.write` (или `issue.update`), остальные поля — "
            "`issue.update`."
        ),
        response_model=IssueOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_issue(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        payload: IssueUpdate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.update_issue(
            get_app_state(request), ctx, owner, repo, index, payload
        )

    @app.delete(
        "/api/v1/repos/{owner}/{repo}/issues/{index}",
        status_code=204,
        tags=["issues"],
        summary="Удалить ишуй",
        description="Удаляет ишуй. Требует claim `issue.delete` с режимом `w` или `rw`.",
        response_class=Response,
        responses={
            204: {"description": "Ишуй удалён."},
            **COMMON_ERROR_RESPONSES,
        },
    )
    def delete_issue(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> Response:
        issue_service.delete_issue(
            get_app_state(request), ctx, owner, repo, index
        )
        return Response(status_code=204)

    # ---- comments -------------------------------------------------------

    @app.get(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/comments",
        tags=["comments"],
        summary="Список комментариев",
        description=(
            "Постраничный список комментариев ишуя. Требует claim "
            "`issue.comment.read` или `issue.read`."
        ),
        response_model=CommentListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_comments(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        page: int = Query(1, description="Номер страницы, начиная с 1."),
        limit: int = Query(30, description="Размер страницы, от 1 до 100."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.list_comments(
            get_app_state(request),
            ctx,
            owner,
            repo,
            index,
            page=page,
            limit=limit,
        )

    @app.post(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/comments",
        status_code=201,
        tags=["comments"],
        summary="Создать комментарий",
        description="Добавляет комментарий к ишую. Требует claim `issue.comment.create`.",
        response_model=CommentOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_comment(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        payload: CommentCreate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.create_comment(
            get_app_state(request), ctx, owner, repo, index, payload
        )

    @app.patch(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/comments/{comment_id}",
        tags=["comments"],
        summary="Обновить комментарий",
        description=(
            "Редактирует комментарий. Комментарий должен принадлежать указанному "
            "ишую. Требует claim `issue.comment.update`."
        ),
        response_model=CommentOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_comment(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        comment_id: int,
        payload: CommentUpdate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.update_comment(
            get_app_state(request), ctx, owner, repo, index, comment_id, payload
        )

    @app.delete(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/comments/{comment_id}",
        status_code=204,
        tags=["comments"],
        summary="Удалить комментарий",
        description=(
            "Удаляет комментарий ишуя. Требует claim `issue.comment.delete`."
        ),
        response_class=Response,
        responses={
            204: {"description": "Комментарий удалён."},
            **COMMON_ERROR_RESPONSES,
        },
    )
    def delete_comment(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        comment_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> Response:
        issue_service.delete_comment(
            get_app_state(request), ctx, owner, repo, index, comment_id
        )
        return Response(status_code=204)

    # ---- labels ---------------------------------------------------------

    @app.get(
        "/api/v1/repos/{owner}/{repo}/labels",
        tags=["labels"],
        summary="Список лейблов репозитория",
        description=(
            "Возвращает доступные лейблы репозитория. Требует claim "
            "`issue.label.read` или `issue.read`."
        ),
        response_model=LabelListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_labels(
        request: Request,
        owner: str,
        repo: str,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.list_labels(get_app_state(request), ctx, owner, repo)

    @app.put(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/labels",
        tags=["labels"],
        summary="Заменить лейблы ишуя",
        description=(
            "Полностью заменяет набор лейблов ишуя. Принимает ID или имена "
            "лейблов. Требует claim `issue.label.write` или `issue.update`."
        ),
        response_model=IssueOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def replace_labels(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        payload: LabelsRequest,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.replace_labels(
            get_app_state(request), ctx, owner, repo, index, payload
        )

    @app.post(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/labels",
        tags=["labels"],
        summary="Добавить лейблы ишую",
        description=(
            "Добавляет лейблы к существующим. Принимает ID или имена лейблов. "
            "Требует claim `issue.label.write` или `issue.update`."
        ),
        response_model=IssueOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def add_labels(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        payload: LabelsRequest,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.add_labels(
            get_app_state(request), ctx, owner, repo, index, payload
        )

    @app.delete(
        "/api/v1/repos/{owner}/{repo}/issues/{index}/labels/{label_id}",
        tags=["labels"],
        summary="Снять лейбл с ишуя",
        description=(
            "Снимает один лейбл по ID. Требует claim `issue.label.write` или "
            "`issue.update`."
        ),
        response_model=IssueOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def remove_label(
        request: Request,
        owner: str,
        repo: str,
        index: int,
        label_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return issue_service.remove_label(
            get_app_state(request), ctx, owner, repo, index, label_id
        )

    # ---- projects -------------------------------------------------------

    @app.get(
        "/api/v1/orgs/{org}/projects",
        tags=["projects"],
        summary="Список проектов организации",
        description=(
            "Возвращает проекты организации, отфильтрованные по claims "
            "`projects`, если они заданы. Требует claim `project.read`."
        ),
        response_model=ProjectListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_projects(
        request: Request,
        org: str,
        state: str = Query("open", description="`open`, `closed` или `all`."),
        q: str | None = Query(None, description="Поисковый запрос."),
        sort: str | None = Query(None, description="Сортировка: `oldest`, `recentupdate`, `leastupdate`."),
        page: int = Query(1, description="Номер страницы, начиная с 1."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.list_projects(
            get_app_state(request),
            ctx,
            org,
            project_state=state,
            q=q,
            sort=sort,
            page=page,
        )

    @app.get(
        "/api/v1/orgs/{org}/projects/{project_id}",
        tags=["projects"],
        summary="Доска проекта",
        description=(
            "Возвращает проект с колонками и карточками ишуев. Требует claim "
            "`project.read` и доступ к проекту."
        ),
        response_model=BoardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def get_project(
        request: Request,
        org: str,
        project_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.get_project(
            get_app_state(request), ctx, org, project_id
        )

    @app.get(
        "/api/v1/orgs/{org}/projects/{project_id}/issues",
        tags=["projects"],
        summary="Ишуи проекта",
        description=(
            "Возвращает карточки ишуев проекта. Параметр `repo` ограничивает "
            "выборку одним репозиторием организации. Требует claim "
            "`project.issue.list`."
        ),
        response_model=ProjectIssuesOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_project_issues(
        request: Request,
        org: str,
        project_id: int,
        repo: str | None = Query(None, description="Фильтр: `repo` или `owner/repo`."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.list_project_issues(
            get_app_state(request), ctx, org, project_id, repo=repo
        )

    @app.post(
        "/api/v1/orgs/{org}/projects/{project_id}/issues",
        tags=["projects"],
        summary="Добавить ишуй в проект",
        description=(
            "Привязывает существующий ишуй к проекту. Если указан `column_id`, "
            "карточка перемещается в эту колонку. Требует claim "
            "`project.issue.add` и доступ к репозиторию. Результат проверяется "
            "повторным чтением доски; при неподтверждённой операции возвращается "
            "`502 UPSTREAM_ERROR`."
        ),
        response_model=ProjectCardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def add_issue_to_project(
        request: Request,
        org: str,
        project_id: int,
        payload: ProjectIssueAdd,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.add_issue_to_project(
            get_app_state(request), ctx, org, project_id, payload
        )

    @app.delete(
        "/api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}",
        tags=["projects"],
        summary="Убрать ишуй из проекта",
        description=(
            "Отвязывает ишуй от проекта. Операция идемпотентна: `removed=false`, "
            "если карточки в проекте не было. Требует claim "
            "`project.issue.remove`."
        ),
        response_model=ProjectRemovalOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def remove_issue_from_project(
        request: Request,
        org: str,
        project_id: int,
        issue_index: int,
        repo: str = Query(..., description="Репозиторий: `repo` или `owner/repo`."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.remove_issue_from_project(
            get_app_state(request),
            ctx,
            org,
            project_id,
            issue_index,
            repo=repo,
        )

    @app.post(
        "/api/v1/orgs/{org}/projects/{project_id}/issues/{issue_index}/move",
        tags=["projects"],
        summary="Переместить ишуй между колонками",
        description=(
            "Перемещает карточку ишуя в указанную колонку и позицию. Требует "
            "claim `project.issue.move`. Результат проверяется повторным чтением "
            "доски."
        ),
        response_model=ProjectCardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def move_issue_in_project(
        request: Request,
        org: str,
        project_id: int,
        issue_index: int,
        payload: ProjectIssueMove,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.move_issue_in_project(
            get_app_state(request), ctx, org, project_id, issue_index, payload
        )

    _install_openapi(app)
    return app


app = None  # populated by `fea serve` / uvicorn factory
