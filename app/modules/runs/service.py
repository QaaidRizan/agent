"""Runs business operations, authorization, and persistence."""

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import api_error, not_found
from app.core.logging import redact
from app.core.security import Ctx, require_client
from app.modules.agents.models import Agent, AgentTool
from app.modules.runs.models import AgentRunAudit, Run, RunStep
from app.modules.tools.models import Tool


def serialize(row: Run, platform_admin: bool) -> dict:
    data = {
        "id": row.id,
        "agent_id": row.agent_id,
        "status": row.status,
        "input": row.input,
        "context": row.context,
        "output": row.output,
        "error": row.error,
        "model": row.model,
        "provider": row.provider,
        "model_selection_id": row.model_selection_id,
        "usage": {"input_tokens": row.total_input_tokens, "output_tokens": row.total_output_tokens},
        "started_at": row.started_at,
        "finished_at": row.finished_at,
    }
    if platform_admin:
        data["system_prompt_snapshot"] = row.system_prompt_snapshot
    return data


async def owned_run(db: AsyncSession, cid: UUID, run_id: UUID) -> Run:
    row = await db.scalar(select(Run).where(Run.id == run_id, Run.client_id == cid))
    if row is None:
        raise not_found()
    return row


async def list_rows(
    db: AsyncSession,
    ctx: Ctx,
    agent_id: UUID | None,
    status: str | None,
    from_: datetime | None,
    to: datetime | None,
    limit: int,
    cursor: UUID | None,
):
    cid = require_client(ctx)
    if not 1 <= limit <= 100 or status not in {
        None,
        "running",
        "succeeded",
        "failed",
        "max_steps",
        "timeout",
    }:
        raise HTTPException(400, "Invalid filter")
    query = select(Run).where(Run.client_id == cid)
    if agent_id:
        query = query.where(Run.agent_id == agent_id)
    if status:
        query = query.where(Run.status == status)
    if from_:
        query = query.where(Run.started_at >= from_)
    if to:
        query = query.where(Run.started_at <= to)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    if cursor:
        cursor_result = await db.execute(
            select(Run.started_at, Run.id).where(Run.id == cursor, Run.client_id == cid)
        )
        cursor_row = cursor_result.one_or_none()
        if cursor_row is None:
            raise HTTPException(400, "Invalid cursor")
        cursor_started_at, cursor_id = cursor_row
        query = query.where(
            or_(
                Run.started_at < cursor_started_at,
                and_(Run.started_at == cursor_started_at, Run.id < cursor_id),
            )
        )
    query = query.order_by(Run.started_at.desc(), Run.id.desc()).limit(limit + 1)
    rows = list((await db.scalars(query)).all())
    return {
        "data": [serialize(x, ctx.platform_admin) for x in rows[:limit]],
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
        "total": total,
    }


async def list_runs(
    agent_id: UUID | None,
    status: str | None,
    from_: datetime | None,
    to: datetime | None,
    limit: int,
    cursor: UUID | None,
    db: AsyncSession,
    ctx: Ctx,
):
    return await list_rows(db, ctx, agent_id, status, from_, to, limit, cursor)


async def get_run(run_id: UUID, db: AsyncSession, ctx: Ctx):
    row = await owned_run(db, require_client(ctx), run_id)
    steps = list(
        (
            await db.scalars(
                select(RunStep)
                .join(Run, Run.id == RunStep.run_id)
                .where(Run.client_id == require_client(ctx), RunStep.run_id == run_id)
                .order_by(RunStep.seq)
            )
        ).all()
    )
    data = serialize(row, ctx.platform_admin)
    data["steps"] = [
        {
            "seq": x.seq,
            "loop_no": x.loop_no,
            "type": x.type,
            "tool_name": x.tool_name,
            "input": x.input,
            "output": x.output,
            "output_truncated": x.output_truncated,
            "error": x.error,
            "duration_ms": x.duration_ms,
            "input_tokens": x.input_tokens,
            "output_tokens": x.output_tokens,
        }
        for x in steps
    ]
    return data


async def list_agent_runs(
    agent_id: UUID, status: str | None, limit: int, cursor: UUID | None, db: AsyncSession, ctx: Ctx
):
    if not await db.scalar(
        select(Agent.id).where(Agent.id == agent_id, Agent.client_id == require_client(ctx))
    ):
        raise not_found()
    return await list_rows(db, ctx, agent_id, status, None, None, limit, cursor)


async def prepare_run(agent_id: UUID, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    agent = await db.scalar(select(Agent).where(Agent.id == agent_id, Agent.client_id == cid))
    if agent is None:
        raise not_found()
    if not agent.enabled:
        raise api_error(409, "agent_disabled", "Agent is disabled")
    recent = await db.scalar(
        select(func.count())
        .select_from(Run)
        .where(Run.client_id == cid, Run.started_at >= datetime.now(UTC) - timedelta(seconds=60))
    )
    if recent >= 10:
        raise HTTPException(
            429,
            {"code": "rate_limited", "message": "10 runs per minute per client", "details": []},
            headers={"Retry-After": "60"},
        )
    tools = list(
        (
            await db.scalars(
                select(Tool)
                .join(AgentTool, AgentTool.tool_id == Tool.id)
                .where(
                    AgentTool.agent_id == agent_id,
                    Tool.enabled.is_(True),
                    (Tool.client_id == cid) | (Tool.scope == "internal"),
                )
            )
        ).all()
    )
    return (agent, tools)


def limit_step_output(value: object) -> tuple[object, bool]:
    safe = redact(value)
    payload = json.dumps(safe, default=str)
    if len(payload.encode()) <= 64 * 1024:
        return (safe, False)
    low, high = (0, len(payload))
    while low < high:
        middle = (low + high + 1) // 2
        if len(json.dumps({"truncated": payload[:middle]}).encode()) <= 64 * 1024:
            low = middle
        else:
            high = middle - 1
    return ({"truncated": payload[:low]}, True)


def limit_audit_payload(value: object, max_bytes: int = 512 * 1024) -> tuple[object, bool]:
    """Redact credential-like fields and cap each persisted provider/tool payload."""
    safe = redact(value)
    encoded = json.dumps(safe, default=str, ensure_ascii=False)
    if len(encoded.encode()) <= max_bytes:
        return safe, False
    low, high = 0, len(encoded)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = {"_truncated": True, "preview": encoded[:middle]}
        if len(json.dumps(candidate, ensure_ascii=False).encode()) <= max_bytes:
            low = middle
        else:
            high = middle - 1
    return {"_truncated": True, "preview": encoded[:low]}, True


async def record_agent_audit(db: AsyncSession, **values) -> AgentRunAudit:
    commit = values.pop("commit", True)
    request_payload, request_truncated = limit_audit_payload(values.pop("request_payload", None))
    response_payload, response_truncated = limit_audit_payload(values.pop("response_payload", None))
    row = AgentRunAudit(
        **values,
        request_payload=request_payload,
        response_payload=response_payload,
        request_truncated=request_truncated,
        response_truncated=response_truncated,
    )
    db.add(row)
    if commit:
        await db.commit()
    return row


async def get_run_audit(run_id: UUID, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    await owned_run(db, cid, run_id)
    rows = list(
        (
            await db.scalars(
                select(AgentRunAudit)
                .where(AgentRunAudit.client_id == cid, AgentRunAudit.run_id == run_id)
                .order_by(AgentRunAudit.seq)
            )
        ).all()
    )
    data = []
    for row in rows:
        request_payload = row.request_payload
        if (
            not ctx.platform_admin
            and row.event_type == "llm_request"
            and isinstance(request_payload, dict)
        ):
            # These fields contain private platform and developer instructions.
            request_payload = dict(request_payload)
            for field in ("system", "instructions", "systemInstruction"):
                if field in request_payload:
                    request_payload[field] = "[platform and internal instructions hidden]"
        data.append(
            {
                key: (
                    str(row.id)
                    if key == "id"
                    else request_payload
                    if key == "request_payload"
                    else getattr(row, key)
                )
                for key in (
                    "id",
                    "client_id",
                    "agent_id",
                    "run_id",
                    "seq",
                    "event_type",
                    "loop_no",
                    "provider",
                    "model",
                    "method",
                    "url",
                    "tool_id",
                    "tool_name",
                    "request_payload",
                    "response_payload",
                    "request_truncated",
                    "response_truncated",
                    "status_code",
                    "duration_ms",
                    "error",
                    "created_at",
                )
            }
        )
    return {"data": data}


async def create_run(
    db: AsyncSession,
    *,
    client_id: UUID,
    agent_id: UUID,
    triggered_by: UUID,
    input: str,
    context: dict,
    model: str,
    provider: str,
    model_selection_id: UUID | None,
    system_prompt_snapshot: str,
    status: str,
) -> Run:
    """Persist the initial run before any LLM or tool calls."""
    row = Run(
        client_id=client_id,
        agent_id=agent_id,
        triggered_by=triggered_by,
        input=input,
        context=context,
        model=model,
        provider=provider,
        model_selection_id=model_selection_id,
        system_prompt_snapshot=system_prompt_snapshot,
        status=status,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def record_step(
    db: AsyncSession,
    *,
    run_id: UUID,
    seq: int,
    loop_no: int,
    type: str,
    input: dict,
    output: dict,
    duration_ms: int,
    tool_name: str | None = None,
    error: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> None:
    """Redact and limit recorded data before saving a run step."""
    safe_output, truncated = limit_step_output(output)
    db.add(
        RunStep(
            run_id=run_id,
            seq=seq,
            loop_no=loop_no,
            type=type,
            input=redact(input),
            output=safe_output,
            output_truncated=truncated,
            duration_ms=duration_ms,
            tool_name=tool_name,
            error=error,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
    )
    await db.commit()


async def finish_run(db: AsyncSession, row: Run) -> Run:
    row.finished_at = datetime.now(UTC)
    await db.commit()
    return row
