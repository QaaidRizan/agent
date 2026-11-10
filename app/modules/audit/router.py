from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_role
from app.api.schemas import DEFAULT_PAGE_SIZE, Page
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.audit import service
from app.modules.audit.schemas import AuditEventResponse, AuditScope, EventType

router = APIRouter(prefix="/audit-events", tags=["audit"])
BigId = Annotated[int, Path(ge=1, le=9223372036854775807)]


@router.get("", response_model=Page[AuditEventResponse])
async def list_audit_events(
    scope: AuditScope = "tenant",
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=100),
    cursor: int | None = Query(None, ge=1, le=9223372036854775807),
    request_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    event_type: EventType | None = None,
    resource_type: str | None = Query(None, max_length=80),
    resource_id: str | None = Query(None, max_length=160),
    method: Literal["GET", "POST", "PATCH", "DELETE", "PUT", "HEAD", "OPTIONS"] | None = None,
    status_code: int | None = Query(None, ge=100, le=599),
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("admin")),
):
    return await service.list_events(
        db=db,
        ctx=ctx,
        scope=scope,
        limit=limit,
        cursor=cursor,
        request_id=request_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        method=method,
        status_code=status_code,
        from_=from_,
        to=to,
    )


@router.get("/{event_id}", response_model=AuditEventResponse)
async def get_audit_event(
    event_id: BigId,
    scope: AuditScope = "tenant",
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("admin")),
):
    return await service.get_event(event_id, db=db, ctx=ctx, scope=scope)
