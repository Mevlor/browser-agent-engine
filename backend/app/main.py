"""FastAPI 应用入口。

同一个进程内：
- REST API（/api/*）
- MCP Streamable HTTP（/mcp）
- 唯一的 BrowserAgentEngine 实例（lifespan 创建）
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import secrets

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api.routes import credentials, profiles, results, schedules, system, tasks, workflows
from .core.config import Settings, load_settings
from .core.engine import ENGINE_VERSION, BrowserAgentEngine
from .core.signing import verify_path
from .mcp.server import mcp_app, mcp_server, set_engine
from .utils.errors import (
    BrowserAgentError,
    BrowserStartError,
    ConfigError,
    CredentialNotFound,
    EngineAlreadyRunning,
    PortAlreadyInUse,
    ProfileAlreadyExists,
    ProfileConflict,
    ProfileDisabled,
    ProfileInUse,
    ScheduleNotFound,
    ProfileIsolated,
    ProfileNotFound,
    SchedulerDegraded,
    SchedulerNotRunning,
    SchedulerPaused,
    TaskNotFound,
    TaskStateError,
    WorkflowDisabled,
    WorkflowConflict,
    WorkflowImportError,
    WorkflowInvalid,
    WorkflowLoadError,
    WorkflowNotFound,
    WorkflowParamError,
    WorkflowWriteDisabled,
)
from .utils.logger import configure_logging
from .utils.paths import PROJECT_ROOT, ensure_dir

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


class SpaStaticFiles(StaticFiles):
    """托管前端构建产物，并把未知路径回落到 index.html（前端路由）。"""

    async def get_response(self, path: str, scope):
        # Windows 下 StaticFiles 会把路径规范化为反斜杠
        normalized = path.replace("\\", "/")
        if normalized.startswith(("api/", "files/")):
            return JSONResponse(status_code=404, content={"success": False, "error": {"message": "接口不存在"}})
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404:
                return await super().get_response("index.html", scope)
            raise
        if response.status_code == 404:
            return await super().get_response("index.html", scope)
        return response

#: 异常 -> HTTP 状态码
ERROR_STATUS: tuple[tuple[tuple[type[Exception], ...], int], ...] = (
    ((ProfileNotFound, WorkflowNotFound, TaskNotFound, ScheduleNotFound, CredentialNotFound), 404),
    (
        (
            ProfileConflict,
            ProfileDisabled,
            WorkflowDisabled,
            ProfileAlreadyExists,
            EngineAlreadyRunning,
            PortAlreadyInUse,
            ProfileInUse,
            ProfileIsolated,
            TaskStateError,
            WorkflowConflict,
        ),
        409,
    ),
    ((WorkflowWriteDisabled,), 403),
    ((SchedulerNotRunning, SchedulerDegraded, SchedulerPaused), 503),
    (
        (
            WorkflowParamError,
            WorkflowInvalid,
            WorkflowLoadError,
            WorkflowImportError,
            BrowserStartError,
            ConfigError,
        ),
        400,
    ),
    # 兜底：其他业务异常按请求错误处理，避免落到 500
    ((BrowserAgentError,), 400),
)


def create_app(
    settings: Settings | None = None,
    engine: BrowserAgentEngine | None = None,
    browser_factory=None,
    *,
    enable_mcp: bool = True,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings)
    ensure_dir(settings.downloads_dir)
    ensure_dir(settings.screenshots_dir)

    session_manager = mcp_server.session_manager if enable_mcp else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        active_engine = engine or BrowserAgentEngine(settings, browser_factory=browser_factory)
        active_engine.start()
        app.state.engine = active_engine
        set_engine(active_engine)
        try:
            if session_manager is None:
                yield
            else:
                async with session_manager.run():
                    yield
        finally:
            active_engine.shutdown()

    app = FastAPI(
        title="Browser Agent Engine",
        description="本地多 Profile 浏览器自动化引擎：Profile 管身份，Workflow 管能力，Task 管组合，Scheduler 管调度。",
        version=ENGINE_VERSION,
        lifespan=lifespan,
    )

    if enable_mcp:
        # Mount 对 "/mcp"（无尾斜杠）只是部分匹配，会被后注册的根挂载抢先；
        # 这里在路由前统一补成 "/mcp/"。
        @app.middleware("http")
        async def normalize_mcp_path(request: Request, call_next):
            if request.url.path == "/mcp":
                request.scope["path"] = "/mcp/"
                request.scope["raw_path"] = b"/mcp/"
            return await call_next(request)

    # 配置了访问令牌才启用校验；默认空令牌 = 只依赖回环地址边界
    token = (settings.server.auth_token or "").strip()
    if token:

        def _provided_token(request: Request) -> str:
            supplied = request.headers.get("x-auth-token", "")
            if not supplied:
                authorization = request.headers.get("authorization", "")
                if authorization.lower().startswith("bearer "):
                    supplied = authorization[7:].strip()
            return supplied

        def _unauthorized() -> JSONResponse:
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "error": {"type": "Unauthorized", "message": "缺少或错误的访问令牌"},
                },
            )

        @app.middleware("http")
        async def require_token(request: Request, call_next):
            path = request.url.path

            # 产物下载：浏览器无法带 header，接受短期签名链接，也兼容 header 方式
            if path.startswith("/files/"):
                if verify_path(
                    path, token, request.query_params.get("exp"), request.query_params.get("sig")
                ) or secrets.compare_digest(_provided_token(request), token):
                    return await call_next(request)
                return _unauthorized()

            protected = (
                path == "/api"
                or path.startswith("/api/")
                or path == "/mcp"
                or path.startswith("/mcp/")
                # 文档会暴露完整 API Schema，配置令牌后同样需要鉴权
                or path in ("/docs", "/openapi.json", "/redoc")
            )
            if protected and not secrets.compare_digest(_provided_token(request), token):
                return _unauthorized()
            return await call_next(request)

    @app.middleware("http")
    async def harden_file_headers(request: Request, call_next):
        """签名链接相当于短期通行证：禁止缓存与 Referer 外泄。"""
        response = await call_next(request)
        if request.url.path.startswith("/files/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.include_router(profiles.router)
    app.include_router(workflows.router)
    app.include_router(tasks.router)
    app.include_router(results.router)
    app.include_router(system.router)
    app.include_router(credentials.router)
    app.include_router(schedules.router)

    # 产物下载：StaticFiles 自带路径穿越防护
    app.mount("/files/downloads", StaticFiles(directory=str(settings.downloads_dir)), name="downloads")
    app.mount(
        "/files/screenshots", StaticFiles(directory=str(settings.screenshots_dir)), name="screenshots"
    )

    if enable_mcp:
        app.mount("/mcp", mcp_app)

    @app.exception_handler(BrowserAgentError)
    async def handle_browser_agent_error(request: Request, exc: BrowserAgentError) -> JSONResponse:
        status_code = 500
        for types, code in ERROR_STATUS:
            if isinstance(exc, types):
                status_code = code
                break
        detail = {"type": type(exc).__name__, "message": str(exc)}
        if isinstance(exc, WorkflowParamError):
            detail["fields"] = exc.errors
        if isinstance(exc, TaskStateError):
            detail["task_id"] = exc.task_id
        return JSONResponse(status_code=status_code, content={"success": False, "error": detail})

    @app.exception_handler(ValueError)
    async def handle_value_error(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"success": False, "error": {"type": type(exc).__name__, "message": str(exc)}},
        )

    @app.exception_handler(ValidationError)
    async def handle_validation_error(request: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "success": False,
                "error": {"type": "ValidationError", "message": "请求数据校验失败", "fields": exc.errors()},
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """FastAPI 请求体校验（Query/Body/Path）走统一信封，前端能显示字段级原因。"""
        fields = [
            {
                "loc": list(error.get("loc", [])),
                "msg": error.get("msg", ""),
                "type": error.get("type", ""),
            }
            for error in exc.errors()
        ]
        first = fields[0] if fields else None
        message = "请求数据校验失败"
        if first:
            where = ".".join(str(part) for part in first["loc"] if part not in ("body", "query", "path"))
            message = f"请求数据校验失败: {where or '-'} {first['msg']}"
        return JSONResponse(
            status_code=422,
            content={"success": False, "error": {"type": "ValidationError", "message": message, "fields": fields}},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # 未匹配路由的统一 JSON 错误。API/文件路径的 404 不依赖前端构建产物——
        # dist/ 不入库，CI 与新克隆在构建前必须也能返回 {"success": false}
        if exc.status_code == 404:
            path = request.url.path.lstrip("/").replace("\\", "/")
            if path == "api" or path.startswith(("api/", "files/")):
                return JSONResponse(
                    status_code=404,
                    content={"success": False, "error": {"message": "接口不存在"}},
                )
        return JSONResponse(
            status_code=exc.status_code,
            content={"success": False, "error": {"message": str(exc.detail)}},
        )

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    if FRONTEND_DIST.is_dir():
        # 挂在最后：API / docs 已先行注册，未匹配的路径交给前端路由
        app.mount("/", SpaStaticFiles(directory=str(FRONTEND_DIST), html=True), name="admin")
    else:

        @app.get("/")
        def index() -> dict:
            return {
                "name": "Browser Agent Engine",
                "version": ENGINE_VERSION,
                "docs": "/docs",
                "api": "/api/system/status",
                "mcp": "/mcp" if enable_mcp else None,
                "admin": "前端未构建：cd frontend && npm install && npm run build",
            }

    return app


app = create_app()
