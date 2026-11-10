"""Admin-only audit queries; every tenant read has an explicit tenant predicate."""

from datetime import datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import not_found
from app.core.security import Ctx, require_client
from app.db.audit import AuditEvent
from app.modules.audit.schemas import AuditEventResponse


def scoped_query(ctx: Ctx, scope: str):
    query = select(AuditEvent)
    if scope == "platform":
        if not ctx.platform_admin:
            raise HTTPException(403, "Platform admin required for global audit history")
        return query
    if not ctx.platform_admin and ctx.role != "admin":
        raise HTTPException(403, "Client admin required for audit history")
    return query.where(AuditEvent.client_id == require_client(ctx))


def serialize(row: AuditEvent) -> dict:
    return {
        field: str(row.id) if field == "id" else getattr(row, field)
        for field in AuditEventResponse.model_fields
    }


async def list_events(
    *,
    db: AsyncSession,
    ctx: Ctx,
    scope: str,
    limit: int,
    cursor: int | None,
    request_id: UUID | None,
    actor_user_id: UUID | None,
    event_type: str | None,
    resource_type: str | None,
    resource_id: str | None,
    method: str | None,
    status_code: int | None,
    from_: datetime | None,
    to: datetime | None,
):
    query = scoped_query(ctx, scope)
    for value in (from_, to):
        if value and value.utcoffset() is None:
            raise HTTPException(400, "Audit date filters require a timezone")
    if from_ and to and from_ > to:
        raise HTTPException(400, "from must not be after to")
    for key, value in {
        "request_id": request_id,
        "actor_user_id": actor_user_id,
        "event_type": event_type,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "method": method,
        "status_code": status_code,
    }.items():
        if value is not None:
            query = query.where(getattr(AuditEvent, key) == value)
    if from_:
        query = query.where(AuditEvent.occurred_at >= from_)
    if to:
        query = query.where(AuditEvent.occurred_at <= to)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    if cursor is not None:
        query = query.where(AuditEvent.id < cursor)
    rows = list((await db.scalars(query.order_by(AuditEvent.id.desc()).limit(limit + 1))).all())
    return {
        "data": [serialize(row) for row in rows[:limit]],
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
        "total": total,
    }


async def get_event(event_id: int, *, db: AsyncSession, ctx: Ctx, scope: str):
    row = await db.scalar(scoped_query(ctx, scope).where(AuditEvent.id == event_id))
    if row is None:
        raise not_found()
    return serialize(row)
