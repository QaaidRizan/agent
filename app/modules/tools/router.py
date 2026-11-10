"""HTTP endpoints for tools."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_role
from app.api.schemas import DEFAULT_PAGE_SIZE, Page
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.tools import service
from app.modules.tools.schemas import (
    CreateTool,
    TestTool,
    ToolResponse,
    ToolTestResponse,
    UpdateTool,
)

router = APIRouter(prefix="/tools", tags=["tools"])


@router.get("", response_model=Page[ToolResponse], response_model_exclude_unset=True)
async def list_tools(
    scope: str | None = None,
    enabled: bool | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("viewer")),
):
    return await service.list_tools(
        scope=scope, enabled=enabled, limit=limit, cursor=cursor, db=db, ctx=ctx
    )


@router.post("", status_code=201, response_model=ToolResponse, response_model_exclude_unset=True)
async def create_tool(
    body: CreateTool,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    return await service.create_tool(body=body, db=db, ctx=ctx)


@router.get("/{tool_id}", response_model=ToolResponse, response_model_exclude_unset=True)
async def get_tool(
    tool_id: UUID, db: AsyncSession = Depends(get_db), ctx: Ctx = Depends(require_role("viewer"))
):
    return await service.get_tool(tool_id=tool_id, db=db, ctx=ctx)


@router.put("/{tool_id}", response_model=ToolResponse, response_model_exclude_unset=True)
async def update_tool(
    tool_id: UUID,
    body: UpdateTool,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    return await service.update_tool(tool_id=tool_id, body=body, db=db, ctx=ctx)


@router.delete("/{tool_id}", status_code=204)
async def delete_tool(
    tool_id: UUID, db: AsyncSession = Depends(get_db), ctx: Ctx = Depends(require_role("builder"))
):
    await service.delete_tool(tool_id=tool_id, db=db, ctx=ctx)
    return Response(status_code=204)


@router.post("/{tool_id}/test", response_model=ToolTestResponse, response_model_exclude_unset=True)
async def test_tool(
    tool_id: UUID,
    body: TestTool,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    return await service.test_tool(tool_id=tool_id, body=body, db=db, ctx=ctx)
