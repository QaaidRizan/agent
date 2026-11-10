"""Pure ASGI request auditing; never capture bodies, headers, or arbitrary paths."""

import asyncio
import ipaddress
import logging
import time
from uuid import UUID, uuid4

from sqlalchemy.orm import Session
from starlette.responses import JSONResponse
from starlette.routing import compile_path

from app.core.audit import AuditContext, current_audit
from app.core.config import get_settings
from app.db.audit import AuditEvent
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)


def error_headers(scope) -> dict[str, str]:
    headers = {"X-Request-Id": scope.get("state", {}).get("request_id", "unavailable")}
    origin = dict(scope.get("headers", [])).get(b"origin", b"").decode("latin-1")
    if origin:
        headers.update(
            {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Expose-Headers": "X-Request-Id, Retry-After",
            }
        )
    return headers


async def write_event(values: dict) -> None:
    async with asyncio.timeout(get_settings().audit_write_timeout_seconds):
        # These explicit request rows do not need business-row trigger attribution.
        async with SessionLocal(sync_session_class=Session) as db:
            db.add(AuditEvent(**values))
            await db.commit()


def route_metadata(scope) -> tuple[str, str, str | None]:
    # Public OpenAPI templates also work with FastAPI's lazy included routers.
    paths = list(scope["app"].openapi()["paths"])
    paths.extend(route.path for route in scope["app"].routes if hasattr(route, "path"))
    for path in paths:
        match = compile_path(path)[0].fullmatch(scope["path"])
        if match:
            ids = []
            for value in match.groupdict().values():
                try:
                    ids.append(str(UUID(value)))
                except ValueError:
                    pass
            return path, f"{scope['method']} {path}", ":".join(ids) or None
    return "<unmatched>", "unmatched", None


class AuditMiddleware:
    def __init__(self, app, *, auth_enabled: bool):
        self.app = app
        self.auth_mode = "authenticated" if auth_enabled else "development"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        route, action, resource_id = route_metadata(scope)
        peer_ip = None
        if peer := scope.get("client"):
            try:
                peer_ip = str(ipaddress.ip_address(peer[0]))
            except ValueError:
                pass
        method = scope["method"]
        if method not in {"GET", "POST", "PATCH", "DELETE", "PUT", "HEAD", "OPTIONS", "TRACE"}:
            method = "OTHER"
        action = f"{method} {route}"
        audit = AuditContext(uuid4(), method, route, action, self.auth_mode, peer_ip=peer_ip)
        scope.setdefault("state", {})["request_id"] = str(audit.request_id)
        token = current_audit.set(audit)
        started = time.monotonic()
        status, completed = 500, False

        def values(event_type, outcome):
            return {
                "event_type": event_type,
                "request_id": audit.request_id,
                "actor_user_id": audit.actor_user_id,
                "actor_source": audit.actor_source,
                "client_id": audit.client_id,
                "auth_mode": audit.auth_mode,
                "method": audit.method,
                "route": audit.route,
                "action": audit.action,
                "resource_id": resource_id,
                "peer_ip": audit.peer_ip,
                "outcome": outcome,
                "changed_fields": [],
            }

        async def audited_send(message):
            nonlocal status, completed
            if message["type"] == "http.response.start":
                status = message["status"]
                message = dict(message)
                message["headers"] = list(message.get("headers", [])) + [
                    (b"x-request-id", str(audit.request_id).encode())
                ]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                completed = True

        try:
            try:
                await write_event(values("request_started", "started"))
            except Exception:
                logger.error("Audit start unavailable request_id=%s", audit.request_id)
                response = JSONResponse(
                    {
                        "error": {
                            "code": "audit_unavailable",
                            "message": "Audit storage unavailable",
                        }
                    },
                    status_code=503,
                    headers=error_headers(scope),
                )
                await response(scope, receive, send)
                return
            try:
                await self.app(scope, receive, audited_send)
            finally:
                outcome = "succeeded" if status < 400 else "rejected" if status < 500 else "failed"
                if not completed and status < 500:
                    outcome = "disconnected"
                finished = values("request_finished", outcome)
                finished.update(
                    status_code=status, duration_ms=int((time.monotonic() - started) * 1000)
                )
                try:
                    await write_event(finished)
                except Exception:
                    logger.error("Audit finish unavailable request_id=%s", audit.request_id)
        finally:
            current_audit.reset(token)
