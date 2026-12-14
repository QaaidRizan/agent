import logging

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.audit import AuditMiddleware, error_headers
from app.core.config import get_settings
from app.core.security import bearer_scheme
from app.modules.agents.router import catalog_router
from app.modules.agents.router import router as agents_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import identity_router
from app.modules.auth.router import router as auth_router
from app.modules.clients.router import router as clients_router
from app.modules.connections.router import router as connections_router
from app.modules.runs.router import agent_runs_router
from app.modules.runs.router import router as runs_router
from app.modules.tools.router import router as tools_router


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="ERP Agent Platform", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id", "Retry-After"],
    )
    app.add_middleware(
        AuditMiddleware,
        auth_enabled=settings.auth_enabled,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(map(str, e["loc"])), "issue": e["type"]} for e in exc.errors()
        ]
        return JSONResponse(
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Invalid request",
                    "details": details,
                }
            },
            status_code=400,
        )

    @app.exception_handler(HTTPException)
    async def http_handler(request: Request, exc: HTTPException) -> JSONResponse:
        code = {
            400: "validation_error",
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            409: "conflict",
            429: "rate_limited",
            502: "service_unavailable",
            503: "service_unavailable",
        }.get(exc.status_code, "internal_error")
        detail = (
            exc.detail
            if isinstance(exc.detail, dict)
            else {"code": code, "message": str(exc.detail), "details": []}
        )
        return JSONResponse(
            content={"error": detail}, status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(Exception)
    async def internal_handler(request: Request, exc: Exception) -> JSONResponse:
        # Database exceptions can contain credentials; log no exception text or traceback.
        logging.error(
            "Unhandled API error type=%s method=%s path=%s",
            type(exc).__name__,
            request.method,
            getattr(request.scope.get("route"), "path", "<unmatched>"),
        )
        return JSONResponse(
            content={
                "error": {
                    "code": "internal_error",
                    "message": "Internal server error",
                    "details": [],
                }
            },
            status_code=500,
            headers=error_headers(request.scope),
        )

    @app.get("/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    if settings.auth_enabled:
        app.include_router(auth_router, prefix="/api/v1")

    optional_routers = []
    if settings.agent_chat_enabled:
        # Keep disabled deployments compatible with the pre-chat schema.
        from app.modules.agent_chat.router import router as chat_router

        optional_routers.append(chat_router)

    for router in (
        *optional_routers,
        clients_router,
        connections_router,
        tools_router,
        agents_router,
        catalog_router,
        runs_router,
        agent_runs_router,
        identity_router,
        audit_router,
    ):
        app.include_router(
            router,
            prefix="/api/v1",
            dependencies=[Depends(bearer_scheme)] if settings.auth_enabled else [],
        )
    return app


app = create_app()
