"""HTTP endpoints for runs."""

import logging
import time
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_role
from app.api.schemas import DEFAULT_PAGE_SIZE, Page
from app.core.security import Ctx, require_client
from app.db.session import get_db
from app.modules.agents.model_selection import execution_config
from app.modules.runs import service
from app.modules.runs.schemas import (
    AgentRunAuditPage,
    CreateRun,
    RunDetailResponse,
    RunResponse,
)
from app.runtime.run_agent import run_agent

router = APIRouter(prefix="/runs", tags=["runs"])
agent_runs_router = APIRouter(prefix="/agents", tags=["runs"])
logger = logging.getLogger(__name__)


def _log_start_phase(phase: str, started: float) -> None:
    elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.info("agent_run_setup_timing phase=%s duration_ms=%d", phase, elapsed_ms)


@router.get("", response_model=Page[RunResponse], response_model_exclude_unset=True)
async def list_runs(
    agent_id: UUID | None = None,
    status: str | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("viewer")),
):
    return await service.list_runs(
        agent_id=agent_id,
        status=status,
        from_=from_,
        to=to,
        limit=limit,
        cursor=cursor,
        db=db,
        ctx=ctx,
    )


@router.get("/{run_id}", response_model=RunDetailResponse, response_model_exclude_unset=True)
async def get_run(
    run_id: UUID, db: AsyncSession = Depends(get_db), ctx: Ctx = Depends(require_role("viewer"))
):
    return await service.get_run(run_id=run_id, db=db, ctx=ctx)


@router.get("/{run_id}/audit", response_model=AgentRunAuditPage)
async def get_run_audit(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    """Return the ordered, redacted provider/tool trace for a tenant-owned run."""
    return await service.get_run_audit(run_id=run_id, db=db, ctx=ctx)


@agent_runs_router.get(
    "/{agent_id}/runs", response_model=Page[RunResponse], response_model_exclude_unset=True
)
async def list_agent_runs(
    agent_id: UUID,
    status: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("viewer")),
):
    return await service.list_agent_runs(
        agent_id=agent_id, status=status, limit=limit, cursor=cursor, db=db, ctx=ctx
    )


@agent_runs_router.post(
    "/{agent_id}/runs",
    status_code=201,
    response_model=RunResponse,
    response_model_exclude_unset=True,
)
async def start_run(
    agent_id: UUID,
    body: CreateRun,
    db: AsyncSession = Depends(get_db),
    ctx: Ctx = Depends(require_role("builder")),
):
    request_started = time.monotonic()
    phase_started = time.monotonic()
    agent, tools = await service.prepare_run(agent_id=agent_id, db=db, ctx=ctx)
    _log_start_phase("prepare_run", phase_started)
    phase_started = time.monotonic()
    config = await execution_config(db, require_client(ctx), agent_id)
    _log_start_phase("execution_config", phase_started)
    row = await run_agent(
        db, agent, tools, require_client(ctx), ctx.user_id, body.input, body.context, config
    )
    _log_start_phase("request_to_run_complete", request_started)
    return service.serialize(row, ctx.platform_admin)
