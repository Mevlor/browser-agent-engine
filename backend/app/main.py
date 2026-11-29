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
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api.routes import profiles, results, system, tasks, workflows
from .core.config import Settings, load_settings
from .core.engine import ENGINE_VERSION, BrowserAgentEngine
from .mcp.server import mcp_app, mcp_server, set_engine
from .utils.errors import (
    BrowserAgentError,
    BrowserStartError,
    ConfigError,
    EngineAlreadyRunning,
    PortAlreadyInUse,
    ProfileAlreadyExists,
    ProfileConflict,
    ProfileDisabled,
    ProfileInUse,
    ProfileNotFound,
    SchedulerDegraded,
    SchedulerNotRunning,
    TaskNotFound,
    TaskStateError,
    WorkflowDisabled,
    WorkflowImportError,
    WorkflowInvalid,
    WorkflowLoadError,
    WorkflowNotFound,
    WorkflowParamError,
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
    ((ProfileNotFound, WorkflowNotFound, TaskNotFound), 404),
    (
        (
            ProfileConflict,
            ProfileDisabled,
            WorkflowDisabled,
            ProfileAlreadyExists,
            EngineAlreadyRunning,
            PortAlreadyInUse,
            ProfileInUse,
            TaskStateError,
        ),
        409,
    ),
    ((SchedulerNotRunning, SchedulerDegraded), 503),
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

    # 配置了访问令牌才启用校验；默认空令牌 = 只依赖回环地址边界。
    # 任务产物包含下载文件、截图等潜在敏感信息，必须与 API 使用相同的鉴权边界。
    token = (settings.server.auth_token or "").strip()
    if token:

        @app.middleware("http")
        async def require_token(request: Request, call_next):
            path = request.url.path
            protected = (
                path == "/api"
                or path.startswith("/api/")
                or path == "/mcp"
                or path.startswith("/mcp/")
                or path == "/files"
                or path.startswith("/files/")
            )
            if protected:
                supplied = request.headers.get("x-auth-token", "")
                if not supplied:
                    authorization = request.headers.get("authorization", "")
                    if authorization.lower().startswith("bearer "):
                        supplied = authorization[7:].strip()
                if not supplied:
                    # 同源浏览器资源请求（img / a / CSS）无法附加自定义请求头；
                    # 由已认证的 API 请求建立 HttpOnly Cookie，供静态产物请求使用。
                    supplied = request.cookies.get("ba_auth_token", "")
                if not secrets.compare_digest(supplied, token):
                    return JSONResponse(
                        status_code=401,
                        content={
                            "success": False,
                            "error": {"type": "Unauthorized", "message": "缺少或错误的访问令牌"},
                        },
                    )
                response = await call_next(request)
                response.set_cookie(
                    key="ba_auth_token",
                    value=token,
                    httponly=True,
                    secure=request.url.scheme == "https",
                    samesite="strict",
                    path="/",
                    max_age=12 * 60 * 60,
                )
                return response
            return await call_next(request)

    app.include_router(profiles.router)
    app.include_router(workflows.router)
    app.include_router(tasks.router)
    app.include_router(results.router)
    app.include_router(system.router)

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
