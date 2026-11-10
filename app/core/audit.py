"""Request-local audit identity, resolved only by trusted server code."""

from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID

from app.core.security import Ctx


@dataclass
class AuditContext:
    request_id: UUID
    method: str
    route: str
    action: str
    auth_mode: str
    actor_user_id: UUID | None = None
    actor_source: str | None = None
    client_id: UUID | None = None
    peer_ip: str | None = None


current_audit: ContextVar[AuditContext | None] = ContextVar("current_audit", default=None)


def identify_actor(user_id: UUID, source: str) -> None:
    if audit := current_audit.get():
        audit.actor_user_id = user_id
        audit.actor_source = source


def identify_tenant(ctx: Ctx, *, development: bool = False) -> Ctx:
    if audit := current_audit.get():
        audit.actor_user_id = ctx.user_id
        audit.actor_source = "development" if development else "bearer"
        audit.client_id = ctx.client_id
    return ctx
