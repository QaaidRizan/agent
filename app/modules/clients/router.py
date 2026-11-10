"""HTTP endpoints for clients."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_platform_admin
from app.api.schemas import DEFAULT_PAGE_SIZE, Page
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.clients import service
from app.modules.clients.schemas import AddMember, ClientResponse, CreateClient, MemberResponse

router = APIRouter(prefix="/clients", tags=["clients"])


@router.post("", status_code=201, response_model=ClientResponse, response_model_exclude_unset=True)
async def create_client(
    body: CreateClient,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_platform_admin),
):
    return await service.create_client(body=body, db=db, ctx=ctx)


@router.get("", response_model=Page[ClientResponse], response_model_exclude_unset=True)
async def list_clients(
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_platform_admin),
):
    return await service.list_clients(limit=limit, cursor=cursor, db=db, ctx=ctx)


@router.post(
    "/{client_id}/members",
    status_code=201,
    response_model=MemberResponse,
    response_model_exclude_unset=True,
)
async def add_member(
    client_id: UUID,
    body: AddMember,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_platform_admin),
):
    return await service.add_member(client_id=client_id, body=body, db=db, ctx=ctx)
