"""HTTP endpoints for agents."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_role
from app.api.schemas import DEFAULT_PAGE_SIZE, Page
from app.core.model_catalog import Provider
from app.core.security import Ctx
from app.db.session import get_db
from app.modules.agents import model_selection, service
from app.modules.agents.schemas import (
    AgentResponse,
    CreateAgent,
    ModelCatalogResponse,
    ModelSelectionRequest,
    ModelSelectionResponse,
    ProviderList,
    RunPreflightResponse,
    UpdateAgent,
)

router = APIRouter(prefix="/agents", tags=["agents"])
catalog_router = APIRouter(tags=["models"])


@catalog_router.get("/model-catalog", response_model=ModelCatalogResponse)
async def get_model_catalog(
    provider: Provider | None = None,
    free_only: bool = False,
    ctx: Ctx = Depends(require_role("viewer")),
):
    return model_selection.model_catalog(ctx, provider, free_only)


@catalog_router.get("/model-providers", response_model=ProviderList)
async def get_model_providers(ctx: Ctx = Depends(require_role("viewer"))):
    return model_selection.list_providers(ctx)


@router.get("/{agent_id}/run-preflight", response_model=RunPreflightResponse)
async def get_run_preflight(
    agent_id: UUID,
    response: Response,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    """Check saved configuration only; this does not run the model or any tools."""
    response.headers["Cache-Control"] = "no-store"
    return await service.run_preflight(agent_id, db, ctx)


@router.get("/{agent_id}/model-selection", response_model=ModelSelectionResponse)
async def get_model_selection(
    agent_id: UUID, db: AsyncSession = Depends(get_db), ctx: Ctx = Depends(require_role("viewer"))
):
    return await service.get_model_selection(agent_id, db, ctx)


@router.put("/{agent_id}/model-selection", response_model=ModelSelectionResponse)
async def set_model_selection(
    agent_id: UUID,
    body: ModelSelectionRequest,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    return await service.set_model_selection(agent_id, body, db, ctx)


@router.get("", response_model=Page[AgentResponse], response_model_exclude_unset=True)
async def list_agents(
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("viewer")),
):
    return await service.list_agents(limit=limit, cursor=cursor, db=db, ctx=ctx)


@router.post("", status_code=201, response_model=AgentResponse, response_model_exclude_unset=True)
async def create_agent(
    body: CreateAgent,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    return await service.create_agent(body=body, db=db, ctx=ctx)


@router.get("/{agent_id}", response_model=AgentResponse, response_model_exclude_unset=True)
async def get_agent(
    agent_id: UUID, db: AsyncSession = Depends(get_db), ctx: Ctx = Depends(require_role("viewer"))
):
    return await service.get_agent(agent_id=agent_id, db=db, ctx=ctx)


@router.patch("/{agent_id}", response_model=AgentResponse, response_model_exclude_unset=True)
async def update_agent(
    agent_id: UUID,
    body: UpdateAgent,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    return await service.update_agent(agent_id=agent_id, body=body, db=db, ctx=ctx)


@router.delete("/{agent_id}", status_code=204)
async def delete_agent(
    agent_id: UUID, db: AsyncSession = Depends(get_db), ctx: Ctx = Depends(require_role("builder"))
):
    await service.delete_agent(agent_id=agent_id, db=db, ctx=ctx)
    return Response(status_code=204)
