from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .auth import (
    AppState,
    FEAUserContext,
    RateLimiter,
    TokenContext,
    _consume_or_429 as consume_or_429,
    authenticate_action,
    authenticate_control,
    authenticate_control_ready,
    client_ip,
    get_app_state,
)
from .claims import ACTION_KINDS
from .config import Settings, load_settings, normalize_root_path
from .db import Database
from .errors import FEAError
from .forgejo.client import ForgejoAPIClient
from .forgejo.web import WebSessionManager
from .jwt_auth import SESSION_COOKIE_NAME
from .schemas import (
    AuditListOut,
    BoardOut,
    CommentCreate,
    CommentListOut,
    CommentOut,
    CommentUpdate,
    ErrorEnvelope,
    FeaUserCreate,
    FeaUserCreatedOut,
    FeaUserListOut,
    FeaUserOut,
    FeaUserPasswordResetOut,
    FeaUserUpdate,
    ForgejoCredentialsIn,
    ForgejoPatIn,
    ForgejoUserListOut,
    ForgejoUserOut,
    HealthOut,
    IssueCreate,
    IssueListOut,
    IssueOut,
    IssueUpdate,
    LabelListOut,
    LabelsRequest,
    LoginOut,
    LoginRequest,
    LogoutOut,
    MeOut,
    PasswordChangeRequest,
    PasswordChangedOut,
    ProjectColumnCreate,
    ProjectColumnDeletedOut,
    ProjectColumnOut,
    ProjectColumnUpdate,
    ProjectColumnsMove,
    ProjectCreate,
    ProjectDeletedOut,
    ProjectIssueAdd,
    ProjectIssueMove,
    ProjectIssuesOut,
    ProjectListOut,
    ProjectOut,
    ProjectRemovalOut,
    ProjectCardOut,
    ProjectUpdate,
    SessionOut,
    TokenCreate,
    TokenCreatedOut,
    TokenDeletedOut,
    TokenListOut,
    TokenOut,
    TokenReissue,
    TokenReissuedOut,
    TokenRevokedOut,
    TokenUpdate,
    TokenValidateOut,
    TokenValidateRequest,
)
from .services import control as control_service
from .services import issues as issue_service
from .services import projects as project_service

logger = logging.getLogger("fea")
_STATIC_DIR = Path(__file__).resolve().parent / "static"

OPENAPI_DESCRIPTION = """
FEA (**Forgejo Extended API**) — action-based шлюз перед Forgejo для ИИ-агентов
и автоматизаций, с web-UI и control API для управления токенами.

Агент не получает cookie, пароль или персональный токен Forgejo. Он получает
собственный action-токен FEA, в котором явно перечислены разрешённые действия
и ресурсы. FEA проверяет claims и выполняет операцию от имени заранее
настроенного аккаунта Forgejo: через официальный REST API, а для операций,
которых в API ещё нет (проекты/доски Forgejo 17.0.4), — через ограниченный
web-адаптер. Проекты поддерживаются как на уровне организации, так и на уровне
пользователя Forgejo (`/api/v1/users/{username}/projects...`).

## Аутентификация

- **Action API** (`/api/v1/repos/...`, `/api/v1/orgs/.../projects...`,
  `/api/v1/users/.../projects...`, `/api/v1/me`): `Authorization: Bearer
  fea_act_<id>_<secret>`.
- **Control API** (`/api/v1/fea-users`, `/api/v1/forgejo-users`,
  `/api/v1/tokens`, `/api/v1/audit`): JWT FEA-пользователя (`Authorization:
  Bearer <JWT>`), control-токен `Authorization: Bearer fea_ctl_<id>_<secret>`
  или HttpOnly cookie сессии web-UI `fea_session`. Для изменяющих запросов с
  cookie обязателен заголовок `X-FEA-CSRF` (значение выдаёт `/api/v1/auth/login`
  и `/api/v1/auth/session`).
- `/api/v1/healthz`, `/api/v1/auth/login`, `/api/v1/openapi.json` и web-UI
  доступны без аутентификации.

Control-токены не принимаются в action API, action-токены не принимаются в
control API. Токены хранятся в БД только как SHA-256-хэш секрета и показываются
один раз при выпуске/перевыпуске.

## Права (claims)

Права выдаются в YAML и проверяются по принципу deny-by-default:

- действия: `issue.*`, `issue.comment.*`, `issue.label.*`, `project.*`;
- режимы: `r` — чтение, `w` — запись, `rw` — чтение и запись, `x` — запрет
  (нормализуется в отсутствие claim); у действий только на чтение остаётся
  только `r` (`rw` → `r`, `w` отбрасывается), у действий только на запись —
  только `w` (`rw` → `w`, `r` отбрасывается);
- обязательный `expiresAt` (ISO 8601 / .NET round-trip), `forgejoAPIVersion`;
- явные allowlist'ы ресурсов `repos: ["Owner/repo", "Owner/*"]` и
  `projects: ["Owner/1", "Owner/ProjectName"]`: пустой или отсутствующий
  список не разрешает ни один репозиторий/проект соответственно; шаблоны без
  `/` (голые имена/ID) отклоняются при валидации claims;
- карточки на доске и в списке ишуев проекта дополнительно фильтруются по
  allowlist `repos`; право на проект не раскрывает карточки репозиториев вне
  `repos`.

## Режимы Forgejo (`forgejo_mode`)

- `hybrid` — REST API и web-адаптер (проекты) доступны;
- `api` — web-адаптер и cookie-операции отключены, проектные эндпоинты
  недоступны;
- `web` — только web-адаптер: проектные операции работают, REST-эндпоинты
  ишуев/комментариев/лейблов отключены.

## Rate limit и лимит тела

- `POST /api/v1/auth/login` ограничивается по IP+username и отдельно по IP;
  control API (JWT/cookie/control token) — по IP и пользователю/токену;
  action API — по токену и IP. При превышении возвращается `429 RATE_LIMITED`
  с заголовком `Retry-After`. `X-Forwarded-For` не учитывается.
- Лимит `max_body_bytes` применяется к фактически прочитанным байтам тела,
  включая `Transfer-Encoding: chunked`; некорректный `Content-Length` даёт
  `400`.

## Роли FEA-пользователей

- `admin`: управляет пользователями FEA, любыми токенами (включая
  control-токены), смотрит аудит.
- `user`: управляет пользователями Forgejo (добавляет по cookie, обновляет
  cookie, проверяет сессию, задаёт/очищает PAT), видит список пользователей
  Forgejo, создаёт action-токены и видит/обслуживает только свои токены; чужие
  токены скрыты, control-токены создаёт только администратор. Менять claims и
  привязку к Forgejo у существующего токена может только администратор.

## Формат ошибок

Ошибки всегда возвращаются в едином виде:

```json
{"error": {"code": "PERMISSION_DENIED", "message": "..."}}
```

Основные коды: `INVALID_REQUEST`, `UNAUTHENTICATED`, `PERMISSION_DENIED`,
`NOT_FOUND`, `CONFLICT`, `RATE_LIMITED`, `PASSWORD_CHANGE_REQUIRED`,
`UPSTREAM_ERROR`, `UPSTREAM_UNAVAILABLE`, `UPSTREAM_SESSION_EXPIRED`.

## DTO и безопасность

Ответы формируются по allowlist: сырые поля Forgejo (внутренние ID,
`repository`, `original_author`, `assets` и т.п.) наружу не отдаются.
Cookie и PAT Forgejo, а также пароли FEA-пользователей хранятся только в
защищённом виде (AES-GCM с раздельными AAD) и никогда не возвращаются API,
web-UI, в логи или аудит. PAT можно задать в web-UI (у пользователя Forgejo
или при создании/редактировании action-токена); при отсутствии PAT
используется глобальный `forgejo_token`/`FEA_FORGEJO_TOKEN`. Каждый запрос
пишется в аудит-лог без секретов.

Подробная документация: `README.md` и каталог `docs/` репозитория.
"""

OPENAPI_TAGS = [
    {
        "name": "health",
        "description": "Проверка доступности сервиса. Аутентификация не требуется.",
    },
    {
        "name": "fea-auth",
        "description": (
            "Вход, сессия, обновление JWT, выход и смена пароля FEA-пользователя. "
            "Web-UI использует HttpOnly cookie и CSRF-заголовок `X-FEA-CSRF`."
        ),
    },
    {
        "name": "auth",
        "description": "Информация о текущем action-токене и его claims.",
    },
    {
        "name": "control",
        "description": (
            "Control API: FEA-пользователи, пользователи Forgejo (cookie, PAT), "
            "action/control-токены, валидация YAML claims и аудит. Недоступно "
            "для action-токенов. Для cookie-сессии изменяющие запросы требуют "
            "`X-FEA-CSRF`."
        ),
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
            "Проекты и доски уровня организации и уровня пользователя. "
            "В Forgejo 17.0.4 у проектов нет REST API, поэтому FEA использует "
            "ограниченный web-адаптер и проверяет результат повторным чтением доски."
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
    429: {"model": ErrorEnvelope, "description": "Превышен rate limit (см. заголовок `Retry-After`)."},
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


_PUBLIC_OPERATIONS = {
    "/api/v1/healthz",
    "/api/v1/auth/login",
}
_AUTH_SESSION_PATHS = {
    "/api/v1/auth/session",
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
    "/api/v1/auth/password",
}
_CONTROL_PATHS = {
    "/api/v1/fea-users",
    "/api/v1/fea-users/{user_id}",
    "/api/v1/fea-users/{user_id}/reset-password",
    "/api/v1/forgejo-users",
    "/api/v1/forgejo-users/{user_id}",
    "/api/v1/forgejo-users/{user_id}/cookie",
    "/api/v1/forgejo-users/{user_id}/check",
    "/api/v1/forgejo-users/{user_id}/pat",
    "/api/v1/tokens",
    "/api/v1/tokens/validate",
    "/api/v1/tokens/{token_id}",
    "/api/v1/tokens/{token_id}/reissue",
    "/api/v1/tokens/{token_id}/delete",
    "/api/v1/tokens/{token_id}/permanent",
    "/api/v1/audit",
}


def _install_openapi(app: FastAPI, root_path: str = "") -> None:
    """Add auth schemes to the schema and mark protected operations."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            tags=OPENAPI_TAGS,
            servers=[{"url": root_path or "/", "description": "Текущий хост FEA"}],
        )
        components = schema.setdefault("components", {})
        schemes = components.setdefault("securitySchemes", {})
        schemes["ActionToken"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "fea_act_<id>_<secret>",
            "description": (
                "Action-токен FEA. Передаётся как `Authorization: Bearer "
                "fea_act_<id>_<secret>`. Control-токены, JWT и cookie здесь не "
                "принимаются."
            ),
        }
        schemes["ControlToken"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "fea_ctl_<id>_<secret>",
            "description": (
                "Control-токен FEA, привязанный к FEA-пользователю. Даёт права "
                "роли этого пользователя. В action API не принимается."
            ),
        }
        schemes["FeaJWT"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": (
                "Короткоживущий JWT FEA-пользователя (`Authorization: Bearer "
                "<JWT>`), полученный через `/api/v1/auth/login`."
            ),
        }
        schemes["CookieSession"] = {
            "type": "apiKey",
            "in": "cookie",
            "name": SESSION_COOKIE_NAME,
            "description": (
                "HttpOnly cookie сессии web-UI. Для POST/PATCH/PUT/DELETE "
                "обязателен заголовок `X-FEA-CSRF` со значением из сессии."
            ),
        }
        control_security: list[dict[str, list[str]]] = [
            {"CookieSession": []},
            {"FeaJWT": []},
            {"ControlToken": []},
        ]
        session_security: list[dict[str, list[str]]] = [
            {"CookieSession": []},
            {"FeaJWT": []},
        ]
        for path, operations in schema.get("paths", {}).items():
            for method, operation in operations.items():
                if method.lower() not in {"get", "post", "put", "patch", "delete"} or not isinstance(
                    operation, dict
                ):
                    continue
                if path in _PUBLIC_OPERATIONS:
                    operation.pop("security", None)
                    continue
                if path in _CONTROL_PATHS:
                    operation["security"] = control_security
                elif path in _AUTH_SESSION_PATHS:
                    operation["security"] = session_security
                elif path.startswith("/api/v1/"):
                    operation["security"] = [{"ActionToken": []}]
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


def create_app(
    settings: Settings | None = None,
    *,
    api_client: Any | None = None,
    web_manager: Any | None = None,
    bootstrap_admin: bool = True,
) -> FastAPI:
    settings = settings or load_settings()
    settings.root_path = normalize_root_path(settings.root_path)
    logger.info(
        "FEA %s starting (forgejo_mode=%s)",
        __version__,
        settings.forgejo_mode,
    )
    db = Database(settings.db_path)
    api = api_client or ForgejoAPIClient(settings, db=db)

    app = FastAPI(
        title="FEA — Forgejo Extended API",
        version=__version__,
        summary=(
            "Ограниченный action-based API к Forgejo для ИИ-агентов, "
            "web-UI и control API управления токенами."
        ),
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

    if web_manager is None and settings.forgejo_mode != "api":
        web_manager = WebSessionManager(settings, db)

    if settings.forgejo_mode == "api":
        web_manager = None
    app.state.fea = AppState(
        settings=settings,
        db=db,
        api=api,
        web=web_manager,
        limiter=RateLimiter(settings.default_rate_limit),
    )
    if bootstrap_admin:
        control_service.ensure_primary_admin(app.state.fea)
    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
    else:  # pragma: no cover - packaging safety
        logger.warning("Static UI directory is missing: %s", _STATIC_DIR)

    def _set_session_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=max(30, int(settings.session_ttl_seconds)),
            httponly=True,
            samesite="lax",
            secure=bool(settings.cookie_secure),
            path=settings.root_path or "/",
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

    _BODY_TOO_LARGE = object()

    async def _read_limited_body(request: Request) -> bytes | object:
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            if not chunk:
                continue
            total += len(chunk)
            if total > settings.max_body_bytes:
                return _BODY_TOO_LARGE
            chunks.append(chunk)
        return b"".join(chunks)

    @app.middleware("http")
    async def guard_and_audit(request: Request, call_next):
        started = time.perf_counter()
        state: AppState = request.app.state.fea
        early: JSONResponse | None = None

        # Публичный URL-префикс (root_path): выставляем scope["root_path"] и
        # приводим путь к виду с префиксом, чтобы Starlette/FastAPI одинаково
        # обрабатывали и /fea/..., и запросы без префикса (healthcheck, proxy
        # со strip-prefix). Дальше Starlette сам снимает root_path при матчинге.
        root_path = settings.root_path
        if root_path:
            scope = request.scope
            scope["root_path"] = root_path
            path = scope.get("path", "") or "/"
            if path == root_path:
                scope["path"] = root_path + "/"
                scope["raw_path"] = (root_path + "/").encode("latin1")
            elif not path.startswith(root_path + "/"):
                scope["path"] = root_path + path
                raw = scope.get("raw_path")
                if isinstance(raw, (bytes, bytearray)):
                    scope["raw_path"] = root_path.encode("latin1") + bytes(raw)
    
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
            raw_content_length = request.headers.get("content-length")
            if raw_content_length is not None:
                value = raw_content_length.strip()
                if not value.isdigit():
                    early = _error_response(
                        400, "INVALID_REQUEST", "Invalid Content-Length header"
                    )
                    early_request_state_error = "INVALID_REQUEST"
                elif int(value) > settings.max_body_bytes:
                    early = _error_response(
                        413, "INVALID_REQUEST", "Request body is too large"
                    )
                    early_request_state_error = "INVALID_REQUEST"
            if early is None:
                body = await _read_limited_body(request)
                if body is _BODY_TOO_LARGE:
                    early = _error_response(
                        413, "INVALID_REQUEST", "Request body is too large"
                    )
                    early_request_state_error = "INVALID_REQUEST"
                else:
                    # Cache the validated body so downstream receives it (also
                    # for chunked requests without Content-Length).
                    request._body = body  # type: ignore[attr-defined]
    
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
    def root() -> HTMLResponse:
        html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
        html = html.replace("__FEA_ROOT__", settings.root_path)
        html = html.replace("__FEA_VERSION__", __version__)
        return HTMLResponse(
            html.replace(
                "__FEA_CLAIM_KINDS__",
                json.dumps(ACTION_KINDS, ensure_ascii=False),
            )
        )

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

    # ---- FEA auth (web session / JWT) -----------------------------------

    @app.post(
        "/api/v1/auth/login",
        tags=["fea-auth"],
        summary="Вход FEA-пользователя",
        description=(
            "Проверяет логин и пароль, возвращает JWT и CSRF-токен и "
            "устанавливает HttpOnly cookie `fea_session` на срок скользящей "
            "сессии (`session_ttl_seconds`, по умолчанию 7 дней). При первом "
            "входе `fea_user.must_change_password=true` — до смены пароля "
            "control API отвечает `403 PASSWORD_CHANGE_REQUIRED`. Попытки "
            "ограничены rate limit'ом по IP+username и по IP (`429` с `Retry-After`)."
        ),
        response_model=LoginOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def auth_login(
        request: Request, response: Response, payload: LoginRequest
    ) -> dict[str, Any]:
        state = get_app_state(request)
        username = payload.username.strip().lower()
        ip = client_ip(request)
        request.state.actor_id = f"fea_login:{username}"
        consume_or_429(
            state,
            [
                (
                    f"login-user:{ip}:{username}",
                    state.settings.login_rate_limit,
                ),
                (f"login-ip:{ip}", state.settings.login_ip_rate_limit),
            ],
        )
        result = control_service.login(state, payload)
        request.state.actor_id = f"fea_user:{result['fea_user']['id']}"
        _set_session_cookie(response, result["access_token"])
        return result

    @app.get(
        "/api/v1/auth/session",
        tags=["fea-auth"],
        summary="Текущая сессия FEA-пользователя",
        description=(
            "Возвращает FEA-пользователя, CSRF-токен и срок действия сессии по "
            "cookie или Bearer JWT."
        ),
        response_model=SessionOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def auth_session(
        request: Request, ctx: FEAUserContext = Depends(authenticate_control)
    ) -> dict[str, Any]:
        return control_service.session_info(get_app_state(request), ctx)

    @app.post(
        "/api/v1/auth/refresh",
        tags=["fea-auth"],
        summary="Обновить JWT и cookie сессии",
        description=(
            "Продлевает серверную сессию и переустанавливает `fea_session` с "
            "новым JWT и сроком (CSRF стабилен в рамках сессии). Доступно по "
            "cookie или Bearer JWT; для cookie требуется `X-FEA-CSRF`."
        ),
        response_model=LoginOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def auth_refresh(
        request: Request,
        response: Response,
        ctx: FEAUserContext = Depends(authenticate_control),
    ) -> dict[str, Any]:
        result = control_service.refresh_session(get_app_state(request), ctx)
        _set_session_cookie(response, result["access_token"])
        return result

    @app.post(
        "/api/v1/auth/logout",
        tags=["fea-auth"],
        summary="Выход из web-UI",
        description=(
            "Отзывает текущую сессию на сервере и очищает `fea_session`. Для "
            "cookie-аутентификации требуется `X-FEA-CSRF`."
        ),
        response_model=LogoutOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def auth_logout(
        request: Request,
        response: Response,
        ctx: FEAUserContext = Depends(authenticate_control),
    ) -> dict[str, Any]:
        result = control_service.logout_session(get_app_state(request), ctx)
        response.delete_cookie(
            key=SESSION_COOKIE_NAME, path=settings.root_path or "/"
        )
        return result

    @app.post(
        "/api/v1/auth/password",
        tags=["fea-auth"],
        summary="Сменить пароль FEA-пользователя",
        description=(
            "Меняет пароль текущего FEA-пользователя, снимает флаг "
            "`must_change_password` и отзывает все его сессии. Для "
            "cookie-аутентификации требуется `X-FEA-CSRF`."
        ),
        response_model=PasswordChangedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def auth_change_password(
        request: Request,
        payload: PasswordChangeRequest,
        ctx: FEAUserContext = Depends(authenticate_control),
    ) -> dict[str, Any]:
        return control_service.change_password(
            get_app_state(request), ctx, payload
        )

    # ---- control API ----------------------------------------------------

    @app.get(
        "/api/v1/fea-users",
        tags=["control"],
        summary="Список FEA-пользователей",
        description="Доступно только роли `admin`.",
        response_model=FeaUserListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_fea_users(
        request: Request, ctx: FEAUserContext = Depends(authenticate_control_ready)
    ) -> dict[str, Any]:
        return control_service.list_fea_users(get_app_state(request), ctx)

    @app.post(
        "/api/v1/fea-users",
        status_code=201,
        tags=["control"],
        summary="Зарегистрировать FEA-пользователя",
        description=(
            "Создаёт FEA-пользователя с ролью `admin` или `user`. Временный "
            "пароль возвращается один раз; при первом входе его нужно сменить."
        ),
        response_model=FeaUserCreatedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_fea_user(
        request: Request,
        payload: FeaUserCreate,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.create_fea_user(get_app_state(request), ctx, payload)

    @app.patch(
        "/api/v1/fea-users/{user_id}",
        tags=["control"],
        summary="Изменить роль или статус FEA-пользователя",
        description="Нельзя оставить FEA без хотя бы одного активного администратора.",
        response_model=FeaUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_fea_user(
        request: Request,
        user_id: int,
        payload: FeaUserUpdate,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.update_fea_user(
            get_app_state(request), ctx, user_id, payload
        )

    @app.post(
        "/api/v1/fea-users/{user_id}/reset-password",
        tags=["control"],
        summary="Сбросить пароль FEA-пользователя",
        description="Генерирует новый временный пароль и требует смену при входе.",
        response_model=FeaUserPasswordResetOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def reset_fea_user_password(
        request: Request,
        user_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.reset_fea_user_password(
            get_app_state(request), ctx, user_id
        )

    @app.get(
        "/api/v1/forgejo-users",
        tags=["control"],
        summary="Список пользователей Forgejo",
        description=(
            "Возвращает подключённые аккаунты Forgejo без cookie и шифртекста. "
            "Доступно всем FEA-пользователям."
        ),
        response_model=ForgejoUserListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_forgejo_users(
        request: Request, ctx: FEAUserContext = Depends(authenticate_control_ready)
    ) -> dict[str, Any]:
        return control_service.list_forgejo_users(get_app_state(request), ctx)

    @app.post(
        "/api/v1/forgejo-users",
        status_code=201,
        tags=["control"],
        summary="Добавить пользователя Forgejo по cookie",
        description=(
            "Проверяет cookie веб-маршрутом Forgejo `GET /user/settings`, "
            "сохраняет её только в зашифрованном виде и возвращает логин и "
            "статус сессии. Cookie в ответ и аудит не попадает. Доступно всем "
            "FEA-пользователям. Недоступно при `forgejo_mode=api`."
        ),
        response_model=ForgejoUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def add_forgejo_user(
        request: Request,
        payload: ForgejoCredentialsIn,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.add_forgejo_user(get_app_state(request), ctx, payload)

    @app.get(
        "/api/v1/forgejo-users/{user_id}",
        tags=["control"],
        summary="Получить пользователя Forgejo",
        description="Метаданные подключённого аккаунта Forgejo без секретов.",
        response_model=ForgejoUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def get_forgejo_user(
        request: Request,
        user_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.get_forgejo_user(get_app_state(request), ctx, user_id)

    @app.post(
        "/api/v1/forgejo-users/{user_id}/cookie",
        tags=["control"],
        summary="Обновить cookie пользователя Forgejo",
        description=(
            "Проверяет новую cookie и заменяет сохранённую сессию. Полезно после "
            "истечения срока или перепривязки аккаунта."
        ),
        response_model=ForgejoUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_forgejo_user_cookie(
        request: Request,
        user_id: int,
        payload: ForgejoCredentialsIn,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.update_forgejo_user_cookie(
            get_app_state(request), ctx, user_id, payload
        )

    @app.post(
        "/api/v1/forgejo-users/{user_id}/check",
        tags=["control"],
        summary="Проверить сессию пользователя Forgejo",
        description=(
            "Проверяет cookie веб-маршрутом `GET /user/settings` и обновляет "
            "статус. Недоступно при `forgejo_mode=api`."
        ),
        response_model=ForgejoUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def check_forgejo_user(
        request: Request,
        user_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.check_forgejo_user(
            get_app_state(request), ctx, user_id
        )

    @app.post(
        "/api/v1/forgejo-users/{user_id}/pat",
        tags=["control"],
        summary="Задать или обновить PAT пользователя Forgejo",
        description=(
            "Проверяет PAT запросом к Forgejo `GET /api/v1/user` с "
            "`Authorization: token <PAT>` и сверяет логин с логином "
            "пользователя Forgejo. PAT хранится только в зашифрованном виде "
            "(AES-GCM, отдельный AAD) и никогда не возвращается в ответах, "
            "web-UI, логах и аудите. Доступно всем FEA-пользователям."
        ),
        response_model=ForgejoUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def set_forgejo_user_pat(
        request: Request,
        user_id: int,
        payload: ForgejoPatIn,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.set_forgejo_user_pat(
            get_app_state(request), ctx, user_id, payload
        )

    @app.delete(
        "/api/v1/forgejo-users/{user_id}/pat",
        tags=["control"],
        summary="Очистить PAT пользователя Forgejo",
        description=(
            "Удаляет сохранённый PAT (идемпотентно). После очистки REST API "
            "использует fallback `forgejo_token`/`FEA_FORGEJO_TOKEN`, если он "
            "задан. Секрет не возвращается."
        ),
        response_model=ForgejoUserOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def clear_forgejo_user_pat(
        request: Request,
        user_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.clear_forgejo_user_pat(
            get_app_state(request), ctx, user_id
        )

    @app.get(
        "/api/v1/tokens",
        tags=["control"],
        summary="Список токенов",
        description=(
            "Admin видит все токены, роль `user` — только свои. Секреты токенов "
            "никогда не возвращаются."
        ),
        response_model=TokenListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_tokens(
        request: Request,
        kind: str | None = Query(None, description="Фильтр: `action` или `control`."),
        forgejo_user_id: int | None = Query(
            None, description="Фильтр по ID пользователя Forgejo.", ge=1
        ),
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.list_tokens(
            get_app_state(request),
            ctx,
            kind=kind,
            forgejo_user_id=forgejo_user_id,
        )

    @app.post(
        "/api/v1/tokens",
        status_code=201,
        tags=["control"],
        summary="Выпустить токен",
        description=(
            "Создаёт action-токен (требует `forgejo_user_id`) или control-токен "
            "текущего FEA-пользователя. Action-токен может выпускать любой "
            "FEA-пользователь (владельцем становится текущий пользователь); "
            "control-токен — только роль `admin`. Claims передаются как "
            "`claims_yaml` или `claims` (JSON-объект). Для action-токена можно "
            "передать `forgejo_pat`: он проверится и сохранится у выбранного "
            "пользователя Forgejo. Полный секрет токена возвращается один раз."
        ),
        response_model=TokenCreatedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_token(
        request: Request,
        payload: TokenCreate,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.create_token(get_app_state(request), ctx, payload)

    @app.post(
        "/api/v1/tokens/validate",
        tags=["control"],
        summary="Проверить YAML claims",
        description=(
            "Валидирует YAML claims и возвращает канонический разрежённый вид. "
            "Не сохраняет токен; используется редактором web-UI."
        ),
        response_model=TokenValidateOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def validate_token_claims(
        request: Request,
        payload: TokenValidateRequest,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.validate_token_claims(
            get_app_state(request), ctx, payload
        )

    @app.get(
        "/api/v1/tokens/{token_id}",
        tags=["control"],
        summary="Получить токен",
        description="Метаданные и claims токена без секрета.",
        response_model=TokenOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def get_token(
        request: Request,
        token_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.get_token(get_app_state(request), ctx, token_id)

    @app.patch(
        "/api/v1/tokens/{token_id}",
        tags=["control"],
        summary="Изменить токен",
        description=(
            "Меняет имя/описание; admin также может изменить claims, срок и "
            "привязку к пользователю Forgejo. Для action-токена можно передать "
            "`forgejo_pat`, чтобы проверить и заменить PAT пользователя "
            "Forgejo. Секрет токена при этом не меняется — для нового секрета "
            "используйте `POST .../reissue`."
        ),
        response_model=TokenOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_token(
        request: Request,
        token_id: int,
        payload: TokenUpdate,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.update_token(
            get_app_state(request), ctx, token_id, payload
        )

    @app.post(
        "/api/v1/tokens/{token_id}/reissue",
        tags=["control"],
        summary="Перевыпустить секрет токена",
        description=(
            "Генерирует новый секрет; старый перестаёт действовать сразу. "
            "Без тела claims и срок сохраняются; отозванный токен становится "
            "активным. С `ttl_minutes` срок становится `now + ttl_minutes` "
            "(claims и срок обновляются, в том числе для отозванного или "
            "истёкшего токена). Новый секрет показывается один раз."
        ),
        response_model=TokenReissuedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def reissue_token(
        request: Request,
        token_id: int,
        payload: TokenReissue | None = None,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.reissue_token(
            get_app_state(request), ctx, token_id, payload
        )

    @app.delete(
        "/api/v1/tokens/{token_id}",
        tags=["control"],
        summary="Отозвать токен",
        description=(
            "Отзывает токен (обратимо: токен можно редактировать и "
            "перевыпустить); операция идемпотентна (`revoked=false`, если уже "
            "отозван)."
        ),
        response_model=TokenRevokedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def revoke_token(
        request: Request,
        token_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.revoke_token(get_app_state(request), ctx, token_id)

    @app.post(
        "/api/v1/tokens/{token_id}/delete",
        tags=["control"],
        summary="Удалить токен без возможности восстановления",
        description=(
            "Удаляет запись токена из БД; секрет сразу перестаёт действовать, "
            "восстановление невозможно. Для обратимого отзыва используйте "
            "`DELETE /api/v1/tokens/{token_id}`."
        ),
        response_model=TokenDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    @app.delete(
        "/api/v1/tokens/{token_id}/delete",
        tags=["control"],
        summary="Удалить токен без возможности восстановления",
        description="Алиас `POST /api/v1/tokens/{token_id}/delete`.",
        response_model=TokenDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    @app.delete(
        "/api/v1/tokens/{token_id}/permanent",
        tags=["control"],
        summary="Удалить токен без возможности восстановления",
        description="Алиас `POST /api/v1/tokens/{token_id}/delete`.",
        response_model=TokenDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def delete_token(
        request: Request,
        token_id: int,
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.delete_token(get_app_state(request), ctx, token_id)

    @app.get(
        "/api/v1/audit",
        tags=["control"],
        summary="Последние записи аудита",
        description="Доступно только роли `admin`. Секреты в аудит не пишутся.",
        response_model=AuditListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_audit(
        request: Request,
        limit: int = Query(100, ge=1, le=500),
        ctx: FEAUserContext = Depends(authenticate_control_ready),
    ) -> dict[str, Any]:
        return control_service.list_audit(
            get_app_state(request), ctx, limit=limit
        )

    # ---- issues ---------------------------------------------------------

    @app.get(
        "/api/v1/repos/{owner}/{repo}/issues",
        tags=["issues"],
        summary="Список ишуев",
        description=(
            "Постраничный список ишуев репозитория. Требует claim `issue.read` "
            "(режим `r`; `rw` нормализуется в `r`) и доступ к репозиторию."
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
            "Создаёт ишуй. Требует claim `issue.create` (режим `w`; `rw` "
            "нормализуется в `w`). "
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
            "переоткрытие — через `state`. Для `labels` нужен claim "
            "`issue.label.write`, остальные поля — `issue.update`."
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
        description=(
            "Удаляет ишуй. Требует claim `issue.delete` (режим `w`; `rw` "
            "нормализуется в `w`)."
        ),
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
            "Возвращает только проекты организации, разрешённые claims "
            "`projects` (пустой список — ни одного проекта). Требует claim `project.read`."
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
            "`project.read` и доступ к проекту; карточки репозиториев вне "
            "allowlist `repos` скрываются."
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
            "Возвращает карточки ишуев проекта, отфильтрованные по allowlist "
            "`repos`. Параметр `repo` ограничивает выборку одним репозиторием "
            "организации. Требует claim `project.issue.list`."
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


    @app.post(
        "/api/v1/orgs/{org}/projects",
        tags=["projects"],
        summary="Создать проект организации",
        description=(
            "Создаёт проект через web-маршрут Forgejo `POST /{org}/-/projects/new`. "
            "Требует claim `project.create`; allowlist `projects` проверяется по "
            "заголовку нового проекта (`org/Title` или `org/*`). FEA находит id "
            "созданного проекта по списку проектов и возвращает его DTO."
        ),
        response_model=ProjectOut,
        status_code=201,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_project(
        request: Request,
        org: str,
        payload: ProjectCreate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.create_project(
            get_app_state(request), ctx, org, payload
        )

    @app.patch(
        "/api/v1/orgs/{org}/projects/{project_id}",
        tags=["projects"],
        summary="Изменить проект организации",
        description=(
            "Меняет `title`, `description`, `card_type` (web-форма редактирования) "
            "и/или `state` (`open`/`closed`) проекта. Требует claim "
            "`project.update` и доступ к проекту; результат проверяется повторным "
            "чтением доски и формы редактирования."
        ),
        response_model=BoardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_project(
        request: Request,
        org: str,
        project_id: int,
        payload: ProjectUpdate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.update_project(
            get_app_state(request), ctx, org, project_id, payload
        )

    @app.delete(
        "/api/v1/orgs/{org}/projects/{project_id}",
        tags=["projects"],
        summary="Удалить проект организации",
        description=(
            "Удаляет проект через web-маршрут `POST /{org}/-/projects/{id}/delete` "
            "и проверяет, что проект исчез из списков open/closed. Требует claim "
            "`project.delete` и доступ к проекту."
        ),
        response_model=ProjectDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def delete_project(
        request: Request,
        org: str,
        project_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.delete_project(
            get_app_state(request), ctx, org, project_id
        )

    @app.post(
        "/api/v1/orgs/{org}/projects/{project_id}/columns",
        tags=["projects"],
        summary="Создать колонку проекта организации",
        description=(
            "Создаёт колонку (`title`, опциональный `color` в формате `#rrggbb`). "
            "Требует claim `project.column.create` и доступ к проекту; результат "
            "проверяется повторным чтением доски."
        ),
        response_model=ProjectColumnOut,
        status_code=201,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_project_column(
        request: Request,
        org: str,
        project_id: int,
        payload: ProjectColumnCreate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.create_project_column(
            get_app_state(request), ctx, org, project_id, payload
        )

    @app.post(
        "/api/v1/orgs/{org}/projects/{project_id}/columns/move",
        tags=["projects"],
        summary="Изменить порядок колонок проекта организации",
        description=(
            "Задаёт полный порядок колонок: `column_ids` должен перечислять все "
            "колонки проекта ровно один раз. Требует claim `project.column.move`; "
            "порядок проверяется повторным чтением доски."
        ),
        response_model=BoardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def move_project_columns(
        request: Request,
        org: str,
        project_id: int,
        payload: ProjectColumnsMove,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.move_project_columns(
            get_app_state(request), ctx, org, project_id, payload
        )

    @app.put(
        "/api/v1/orgs/{org}/projects/{project_id}/columns/{column_id}",
        tags=["projects"],
        summary="Изменить колонку проекта организации",
        description=(
            "Меняет `title` и/или `color` колонки (пустой `color`/`null` очищает "
            "цвет). Требует claim `project.column.update` и доступ к проекту; "
            "результат проверяется повторным чтением доски."
        ),
        response_model=ProjectColumnOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_project_column(
        request: Request,
        org: str,
        project_id: int,
        column_id: int,
        payload: ProjectColumnUpdate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.update_project_column(
            get_app_state(request), ctx, org, project_id, column_id, payload
        )

    @app.delete(
        "/api/v1/orgs/{org}/projects/{project_id}/columns/{column_id}",
        tags=["projects"],
        summary="Удалить колонку проекта организации",
        description=(
            "Удаляет колонку и проверяет её отсутствие на доске. Требует claim "
            "`project.column.delete` и доступ к проекту."
        ),
        response_model=ProjectColumnDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def delete_project_column(
        request: Request,
        org: str,
        project_id: int,
        column_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.delete_project_column(
            get_app_state(request), ctx, org, project_id, column_id
        )

    @app.post(
        "/api/v1/orgs/{org}/projects/{project_id}/columns/{column_id}/default",
        tags=["projects"],
        summary="Сделать колонку проекта организации колонкой по умолчанию",
        description=(
            "Назначает колонку колонкой по умолчанию для новых карточек. Требует "
            "claim `project.column.default` и доступ к проекту; результат "
            "проверяется повторным чтением доски."
        ),
        response_model=ProjectColumnOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def set_default_project_column(
        request: Request,
        org: str,
        project_id: int,
        column_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.set_default_project_column(
            get_app_state(request), ctx, org, project_id, column_id
        )

    # ---- user-level projects -------------------------------------------

    @app.get(
        "/api/v1/users/{username}/projects",
        tags=["projects"],
        summary="Список проектов пользователя",
        description=(
            "Проекты уровня пользователя Forgejo (не организации). Использует "
            "web-маршрут `/{username}/-/projects` и allowlist claims `projects` "
            "(пустой список — ни одного проекта). Требует claim `project.read`."
        ),
        response_model=ProjectListOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_user_projects(
        request: Request,
        username: str,
        state: str = Query("open", description="`open`, `closed` или `all`."),
        q: str | None = Query(None, description="Поисковый запрос."),
        sort: str | None = Query(
            None, description="Сортировка: `oldest`, `recentupdate`, `leastupdate`."
        ),
        page: int = Query(1, description="Номер страницы, начиная с 1."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.list_projects(
            get_app_state(request),
            ctx,
            username,
            project_state=state,
            q=q,
            sort=sort,
            page=page,
        )

    @app.get(
        "/api/v1/users/{username}/projects/{project_id}",
        tags=["projects"],
        summary="Доска проекта пользователя",
        description=(
            "Возвращает проект уровня пользователя с колонками и карточками. "
            "Требует claim `project.read` и доступ к проекту; карточки "
            "репозиториев вне allowlist `repos` скрываются."
        ),
        response_model=BoardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def get_user_project(
        request: Request,
        username: str,
        project_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.get_project(
            get_app_state(request), ctx, username, project_id
        )

    @app.get(
        "/api/v1/users/{username}/projects/{project_id}/issues",
        tags=["projects"],
        summary="Ишуи проекта пользователя",
        description=(
            "Возвращает карточки ишуев проекта пользователя, отфильтрованные "
            "по allowlist `repos`. Параметр `repo` ограничивает выборку одним "
            "репозиторием этого пользователя. Требует claim "
            "`project.issue.list`."
        ),
        response_model=ProjectIssuesOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def list_user_project_issues(
        request: Request,
        username: str,
        project_id: int,
        repo: str | None = Query(None, description="Фильтр: `repo` или `username/repo`."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.list_project_issues(
            get_app_state(request), ctx, username, project_id, repo=repo
        )

    @app.post(
        "/api/v1/users/{username}/projects/{project_id}/issues",
        tags=["projects"],
        summary="Добавить ишуй в проект пользователя",
        description=(
            "Привязывает ишуй репозитория пользователя к его проекту. Если указан "
            "`column_id`, карточка перемещается в эту колонку. Требует claim "
            "`project.issue.add` и доступ к репозиторию."
        ),
        response_model=ProjectCardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def add_user_project_issue(
        request: Request,
        username: str,
        project_id: int,
        payload: ProjectIssueAdd,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.add_issue_to_project(
            get_app_state(request), ctx, username, project_id, payload
        )

    @app.delete(
        "/api/v1/users/{username}/projects/{project_id}/issues/{issue_index}",
        tags=["projects"],
        summary="Убрать ишуй из проекта пользователя",
        description=(
            "Отвязывает ишуй от проекта пользователя. Идемпотентно: `removed=false`, "
            "если карточки в проекте не было. Требует claim `project.issue.remove`."
        ),
        response_model=ProjectRemovalOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def remove_user_project_issue(
        request: Request,
        username: str,
        project_id: int,
        issue_index: int,
        repo: str = Query(..., description="Репозиторий: `repo` или `username/repo`."),
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.remove_issue_from_project(
            get_app_state(request),
            ctx,
            username,
            project_id,
            issue_index,
            repo=repo,
        )

    @app.post(
        "/api/v1/users/{username}/projects/{project_id}/issues/{issue_index}/move",
        tags=["projects"],
        summary="Переместить ишуй в проекте пользователя",
        description=(
            "Перемещает карточку ишуя в указанную колонку и позицию проекта "
            "пользователя. Требует claim `project.issue.move`; результат "
            "проверяется повторным чтением доски."
        ),
        response_model=ProjectCardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def move_user_project_issue(
        request: Request,
        username: str,
        project_id: int,
        issue_index: int,
        payload: ProjectIssueMove,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.move_issue_in_project(
            get_app_state(request), ctx, username, project_id, issue_index, payload
        )

    @app.post(
        "/api/v1/users/{username}/projects",
        tags=["projects"],
        summary="Создать проект пользователя",
        description=(
            "Создаёт проект уровня пользователя Forgejo через web-маршрут "
            "`POST /{username}/-/projects/new`. Требует claim `project.create`; "
            "allowlist `projects` проверяется по заголовку нового проекта."
        ),
        response_model=ProjectOut,
        status_code=201,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_user_project(
        request: Request,
        username: str,
        payload: ProjectCreate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.create_project(
            get_app_state(request), ctx, username, payload
        )

    @app.patch(
        "/api/v1/users/{username}/projects/{project_id}",
        tags=["projects"],
        summary="Изменить проект пользователя",
        description=(
            "Меняет `title`, `description`, `card_type` и/или `state` проекта "
            "пользователя. Требует claim `project.update` и доступ к проекту."
        ),
        response_model=BoardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_user_project(
        request: Request,
        username: str,
        project_id: int,
        payload: ProjectUpdate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.update_project(
            get_app_state(request), ctx, username, project_id, payload
        )

    @app.delete(
        "/api/v1/users/{username}/projects/{project_id}",
        tags=["projects"],
        summary="Удалить проект пользователя",
        description=(
            "Удаляет проект пользователя и проверяет, что он исчез из списков. "
            "Требует claim `project.delete` и доступ к проекту."
        ),
        response_model=ProjectDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def delete_user_project(
        request: Request,
        username: str,
        project_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.delete_project(
            get_app_state(request), ctx, username, project_id
        )

    @app.post(
        "/api/v1/users/{username}/projects/{project_id}/columns",
        tags=["projects"],
        summary="Создать колонку проекта пользователя",
        description=(
            "Создаёт колонку проекта пользователя (`title`, опциональный `color`). "
            "Требует claim `project.column.create` и доступ к проекту."
        ),
        response_model=ProjectColumnOut,
        status_code=201,
        responses=COMMON_ERROR_RESPONSES,
    )
    def create_user_project_column(
        request: Request,
        username: str,
        project_id: int,
        payload: ProjectColumnCreate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.create_project_column(
            get_app_state(request), ctx, username, project_id, payload
        )

    @app.post(
        "/api/v1/users/{username}/projects/{project_id}/columns/move",
        tags=["projects"],
        summary="Изменить порядок колонок проекта пользователя",
        description=(
            "Задаёт полный порядок колонок (`column_ids` — все колонки проекта "
            "ровно один раз). Требует claim `project.column.move`."
        ),
        response_model=BoardOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def move_user_project_columns(
        request: Request,
        username: str,
        project_id: int,
        payload: ProjectColumnsMove,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.move_project_columns(
            get_app_state(request), ctx, username, project_id, payload
        )

    @app.put(
        "/api/v1/users/{username}/projects/{project_id}/columns/{column_id}",
        tags=["projects"],
        summary="Изменить колонку проекта пользователя",
        description=(
            "Меняет `title` и/или `color` колонки проекта пользователя. Требует "
            "claim `project.column.update` и доступ к проекту."
        ),
        response_model=ProjectColumnOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def update_user_project_column(
        request: Request,
        username: str,
        project_id: int,
        column_id: int,
        payload: ProjectColumnUpdate,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.update_project_column(
            get_app_state(request), ctx, username, project_id, column_id, payload
        )

    @app.delete(
        "/api/v1/users/{username}/projects/{project_id}/columns/{column_id}",
        tags=["projects"],
        summary="Удалить колонку проекта пользователя",
        description=(
            "Удаляет колонку проекта пользователя. Требует claim "
            "`project.column.delete` и доступ к проекту."
        ),
        response_model=ProjectColumnDeletedOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def delete_user_project_column(
        request: Request,
        username: str,
        project_id: int,
        column_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.delete_project_column(
            get_app_state(request), ctx, username, project_id, column_id
        )

    @app.post(
        "/api/v1/users/{username}/projects/{project_id}/columns/{column_id}/default",
        tags=["projects"],
        summary="Сделать колонку проекта пользователя колонкой по умолчанию",
        description=(
            "Назначает колонку колонкой по умолчанию. Требует claim "
            "`project.column.default` и доступ к проекту."
        ),
        response_model=ProjectColumnOut,
        responses=COMMON_ERROR_RESPONSES,
    )
    def set_default_user_project_column(
        request: Request,
        username: str,
        project_id: int,
        column_id: int,
        ctx: TokenContext = Depends(authenticate_action),
    ) -> dict[str, Any]:
        return project_service.set_default_project_column(
            get_app_state(request), ctx, username, project_id, column_id
        )

    if settings.forgejo_mode == "api":
        def _disabled_route(route: Any) -> bool:
            path = getattr(route, "path", "")
            methods = getattr(route, "methods", set()) or set()
            if path.startswith("/api/v1/orgs/") or path.startswith("/api/v1/users/"):
                return True
            if path == "/api/v1/forgejo-users" and "POST" in methods:
                return True
            if path in {
                "/api/v1/forgejo-users/{user_id}/cookie",
                "/api/v1/forgejo-users/{user_id}/check",
            } and "POST" in methods:
                return True
            return False
    elif settings.forgejo_mode == "web":
        def _disabled_route(route: Any) -> bool:
            return getattr(route, "path", "").startswith("/api/v1/repos/")
    else:
        def _disabled_route(route: Any) -> bool:
            return False
    app.router.routes = [
        route for route in app.router.routes if not _disabled_route(route)
    ]

    _install_openapi(app, settings.root_path)
    return app


app = None  # populated by `fea serve` / uvicorn factory
