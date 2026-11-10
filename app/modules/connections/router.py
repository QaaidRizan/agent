"""HTTP endpoints for connections."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_role
from app.api.schemas import DEFAULT_PAGE_SIZE, Page
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.connections import service
from app.modules.connections.schemas import (
    ConnectionResponse,
    ConnectionTestResponse,
    CreateConnection,
    TestConnection,
    UpdateConnection,
)

router = APIRouter(prefix="/connections", tags=["connections"])


@router.get("", response_model=Page[ConnectionResponse], response_model_exclude_unset=True)
async def list_connections(
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("viewer")),
):
    return await service.list_connections(limit=limit, cursor=cursor, db=db, ctx=ctx)


@router.post(
    "", status_code=201, response_model=ConnectionResponse, response_model_exclude_unset=True
)
async def create_connection(
    body: CreateConnection,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("admin")),
):
    return await service.create_connection(body=body, db=db, ctx=ctx)


@router.get(
    "/{connection_id}", response_model=ConnectionResponse, response_model_exclude_unset=True
)
async def get_connection(
    connection_id: UUID,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("viewer")),
):
    return await service.get_connection(connection_id=connection_id, db=db, ctx=ctx)


@router.patch(
    "/{connection_id}", response_model=ConnectionResponse, response_model_exclude_unset=True
)
async def update_connection(
    connection_id: UUID,
    body: UpdateConnection,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("admin")),
):
    return await service.update_connection(connection_id=connection_id, body=body, db=db, ctx=ctx)


@router.delete("/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: UUID,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("admin")),
):
    await service.delete_connection(connection_id=connection_id, db=db, ctx=ctx)
    return Response(status_code=204)


@router.post(
    "/{connection_id}/test",
    response_model=ConnectionTestResponse,
    response_model_exclude_unset=True,
)
async def test_connection(
    connection_id: UUID,
    body: TestConnection,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("admin")),
):
    return await service.test_connection(connection_id=connection_id, body=body, db=db, ctx=ctx)
