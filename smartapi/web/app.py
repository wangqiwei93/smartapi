"""FastAPI Web 应用 - SmartAPI-Test REST API"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from smartapi.web.routers import auth, cases, environments, execution, reports, mock_routes, logs, docs


def _start_case_cache_warmup() -> None:
    """后台线程预热用例解析缓存，避免服务重启后首次请求全量解析卡顿数秒"""
    import threading

    from loguru import logger

    def _warmup() -> None:
        try:
            from smartapi.web.state import app_state
            files = app_state.case_cache.list_case_files(app_state.testcase_dir)
            logger.info(f"用例缓存预热完成: {len(files)} 个用例文件")
        except Exception as e:  # noqa: BLE001 - 预热失败不影响服务启动
            logger.warning(f"用例缓存预热失败: {e}")

    threading.Thread(target=_warmup, daemon=True, name="case-cache-warmup").start()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期"""
    # 启动时初始化
    from smartapi.web import db

    db.init_schema()
    from smartapi.web.auth import ensure_default_admin, ensure_default_roles

    ensure_default_roles()
    ensure_default_admin()
    from smartapi.web.state import app_state
    app_state.initialize()
    _start_case_cache_warmup()
    yield
    # 关闭时清理
    app_state.cleanup()


def create_app() -> FastAPI:
    """创建 FastAPI 应用"""
    app = FastAPI(
        title="SmartAPI-Test",
        description="智能声明式 API 自动化测试平台",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def normalize_legacy_api_path(request: Request, call_next):
        """Keep stale frontend bundles from producing duplicated API prefixes."""
        path = request.scope.get("path", "")
        while path.startswith("/api/v1/api/v1/"):
            path = "/api/v1/" + path[len("/api/v1/api/v1/"):]
        request.scope["path"] = path
        request.scope["raw_path"] = path.encode("utf-8")
        return await call_next(request)

    # GZip 压缩大响应
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    # 操作日志中间件：自动记录所有 API 写操作（POST/PUT/DELETE/PATCH）
    @app.middleware("http")
    async def operation_log_middleware(request: Request, call_next):
        import time

        from smartapi.web import operation_log, sanitize

        method = request.method
        path = request.url.path
        # 只记录 /api/v1 下的写操作，其余（GET、静态资源、SPA）跳过
        if method not in ("POST", "PUT", "DELETE", "PATCH") or not path.startswith("/api/v1/"):
            return await call_next(request)

        body_text = ""
        try:
            raw = await request.body()
            if raw:
                body_text = raw.decode("utf-8", errors="replace")[:1000]
        except Exception:  # noqa: BLE001 - 读取失败不影响请求处理
            body_text = "<读取请求体失败>"
        # 敏感信息脱敏：登录密码、Token 等不入日志
        try:
            body_text = sanitize.mask_text(body_text)
        except Exception:  # noqa: BLE001
            pass

        # 记录真实操作用户（鉴权中间件已写入 request.state.user）
        user = getattr(request.state, "user", None)
        operator = user["username"] if user else (request.client.host if request.client else "unknown")

        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # 业务异常时也记录失败日志
            status_code = 500
            cost_ms = int((time.perf_counter() - start) * 1000)
            try:
                operation_log.record(
                    action=operation_log.map_action(method, path),
                    target=path,
                    status=status_code,
                    operator=operator,
                    detail=body_text,
                    cost_ms=cost_ms,
                )
            except Exception:  # noqa: BLE001 - 日志失败不影响响应
                pass
            raise
        status_code = response.status_code
        cost_ms = int((time.perf_counter() - start) * 1000)
        try:
            operation_log.record(
                action=operation_log.map_action(method, path),
                target=path,
                status=status_code,
                operator=operator,
                detail=body_text,
                cost_ms=cost_ms,
            )
        except Exception:  # noqa: BLE001 - 日志失败不影响响应
            pass
        return response

    # 统一鉴权中间件：登录/健康检查放行，其余 API 校验 Token 并按角色控制写权限
    @app.middleware("http")
    async def auth_guard_middleware(request: Request, call_next):
        from smartapi.web.auth import auth_guard

        return await auth_guard(request, call_next)

    # CORS：可配置白名单（环境变量 SMARTAPI_CORS_ORIGINS，逗号分隔；默认本地开发端口）
    import os

    _cors_origins = [
        o.strip()
        for o in os.environ.get(
            "SMARTAPI_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if o.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials="*" not in _cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 路由
    app.include_router(auth.router, prefix="/api/v1", tags=["认证"])
    app.include_router(cases.router, prefix="/api/v1/cases", tags=["用例管理"])
    app.include_router(environments.router, prefix="/api/v1/environments", tags=["环境管理"])
    app.include_router(execution.router, prefix="/api/v1/execution", tags=["执行管理"])
    app.include_router(reports.router, prefix="/api/v1/reports", tags=["报告管理"])
    app.include_router(mock_routes.router, prefix="/api/v1/mock", tags=["Mock管理"])
    app.include_router(logs.router, prefix="/api/v1", tags=["操作日志"])
    app.include_router(docs.router, prefix="/api/v1", tags=["文档"])

    @app.get("/api/v1/health")
    async def health():
        return {"status": "ok", "version": "0.1.0"}

    # 生产模式：提供前端静态文件
    static_dir = Path(__file__).parent.parent.parent / "web" / "dist"
    if static_dir.is_dir():
        from fastapi.responses import FileResponse

        app.mount("/assets", StaticFiles(directory=str(static_dir / "assets")), name="static")

        @app.get("/")
        async def serve_root():
            """根路径返回 index.html"""
            return FileResponse(str(static_dir / "index.html"))

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            """SPA fallback - 所有非 API 路由返回 index.html"""
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API 路由不存在")
            file_path = static_dir / full_path
            if file_path.is_file():
                return FileResponse(str(file_path))
            return FileResponse(str(static_dir / "index.html"))

    return app
