"""Agents business operations, authorization, and persistence."""

from uuid import UUID

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import api_error, conflict, not_found
from app.core.model_catalog import Provider, selected_model
from app.core.security import Ctx, require_client
from app.modules.agents import model_selection
from app.modules.agents.models import Agent, AgentTool
from app.modules.agents.schemas import (
    CreateAgent,
    RunPreflightIssue,
    RunPreflightResponse,
    UpdateAgent,
)
from app.modules.connections.models import Connection
from app.modules.runs.models import Run
from app.modules.tools.http_executor import validate_tool_config
from app.modules.tools.models import Tool


def database_constraint_name(exc: IntegrityError) -> str | None:
    original = exc.orig
    constraint_name = getattr(original, "constraint_name", None)
    if constraint_name is None:
        diagnostic = getattr(original, "diag", None)
        constraint_name = getattr(diagnostic, "constraint_name", None)
    return constraint_name


def is_agent_name_conflict(exc: IntegrityError) -> bool:
    """Return true only for the tenant-scoped agent name unique constraint."""
    original = exc.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    return sqlstate == "23505" and database_constraint_name(exc) == "agents_client_id_name_key"


async def owned(db: AsyncSession, client_id: UUID, agent_id: UUID) -> Agent:
    row = await db.scalar(select(Agent).where(Agent.id == agent_id, Agent.client_id == client_id))
    if row is None:
        raise not_found()
    return row


async def agent_tools(db: AsyncSession, client_id: UUID, agent_id: UUID) -> list[Tool]:
    return list(
        (
            await db.scalars(
                select(Tool)
                .join(AgentTool, AgentTool.tool_id == Tool.id)
                .join(Agent, Agent.id == AgentTool.agent_id)
                .where(
                    Agent.id == agent_id,
                    Agent.client_id == client_id,
                    or_(Tool.client_id == client_id, Tool.scope == "internal"),
                )
            )
        ).all()
    )


def serialize(row: Agent, tools: list[Tool], platform_admin: bool, selection=None) -> dict:
    value = {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "model": row.model,
        "provider": selection.provider if selection else None,
        "model_selection_id": selection.id if selection else None,
        "external_prompt": row.external_prompt,
        "max_steps": row.max_steps,
        "timeout_seconds": row.timeout_seconds,
        "enabled": row.enabled,
        "manual_run_trigger": row.manual_run_trigger,
        "tools": [{"id": x.id, "name": x.name, "scope": x.scope} for x in tools],
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    if platform_admin:
        value["internal_prompt"] = row.internal_prompt
    return value


async def validate_tools(db: AsyncSession, client_id: UUID, ids: list[UUID]) -> list[Tool]:
    if len(ids) != len(set(ids)):
        raise api_error(422, "tool_config_invalid", "Duplicate tool IDs")
    rows = (
        list(
            (
                await db.scalars(
                    select(Tool).where(
                        Tool.id.in_(ids), or_(Tool.client_id == client_id, Tool.scope == "internal")
                    )
                )
            ).all()
        )
        if ids
        else []
    )
    if len(rows) != len(ids):
        raise api_error(422, "tool_config_invalid", "Tool does not belong to this client")
    if len({row.name for row in rows}) != len(rows):
        raise api_error(422, "tool_config_invalid", "Agent tools must have distinct names")
    return rows


async def list_agents(limit: int, cursor: UUID | None, db: AsyncSession, ctx: Ctx):
    if not 1 <= limit <= 100:
        raise HTTPException(400, "limit must be 1..100")
    cid = require_client(ctx)
    total = await db.scalar(select(func.count()).select_from(Agent).where(Agent.client_id == cid))
    query = select(Agent).where(Agent.client_id == cid).order_by(Agent.id).limit(limit + 1)
    if cursor:
        query = query.where(Agent.id > cursor)
    rows = list((await db.scalars(query)).all())
    return {
        "data": [
            serialize(
                x,
                await agent_tools(db, cid, x.id),
                ctx.platform_admin,
                await model_selection.find_selection(db, cid, x.id),
            )
            for x in rows[:limit]
        ],
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
        "total": total,
    }


async def create_agent(body: CreateAgent, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    if body.internal_prompt is not None and (not ctx.platform_admin):
        raise HTTPException(403, "internal_prompt is platform admin only")
    tools = await validate_tools(db, cid, body.tool_ids)
    choice = model_selection.validate_selection(body.model, body.provider)
    row = Agent(
        client_id=cid,
        name=body.name,
        description=body.description,
        model=choice.id,
        external_prompt=body.external_prompt,
        internal_prompt=body.internal_prompt or "",
        max_steps=body.max_steps,
        timeout_seconds=body.timeout_seconds,
        manual_run_trigger=(
            body.manual_run_trigger.model_dump() if body.manual_run_trigger else None
        ),
    )
    db.add(row)
    try:
        await db.flush()
        selection = await model_selection.save_selection(
            db, ctx, row.id, choice.id, choice.provider
        )
        db.add_all(AgentTool(agent_id=row.id, tool_id=x.id) for x in tools)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_agent_name_conflict(exc):
            raise conflict("Agent name already exists") from exc
        raise
    await db.refresh(row)
    return serialize(row, tools, ctx.platform_admin, selection)


async def get_agent(agent_id: UUID, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    row = await owned(db, cid, agent_id)
    return serialize(
        row,
        await agent_tools(db, cid, agent_id),
        ctx.platform_admin,
        await model_selection.find_selection(db, cid, agent_id),
    )


async def update_agent(agent_id: UUID, body: UpdateAgent, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    row = await owned(db, cid, agent_id)
    changes = body.model_dump(exclude_unset=True)
    if "internal_prompt" in changes and (not ctx.platform_admin):
        raise HTTPException(403, "internal_prompt is platform admin only")
    selection = await model_selection.find_selection(db, cid, agent_id)
    change_model = "model" in changes or "provider" in changes
    provider = changes.pop("provider", None)
    choice = None
    if change_model:
        choice = model_selection.validate_selection(changes.get("model", row.model), provider)
        changes["model"] = choice.id
    ids = changes.pop("tool_ids", None)
    tools = (
        await validate_tools(db, cid, ids)
        if ids is not None
        else await agent_tools(db, cid, agent_id)
    )
    for key, value in changes.items():
        setattr(row, key, value)
    if ids is not None:
        await db.execute(delete(AgentTool).where(AgentTool.agent_id == agent_id))
        db.add_all(AgentTool(agent_id=agent_id, tool_id=x.id) for x in tools)
    try:
        if choice:
            selection = await model_selection.save_selection(
                db, ctx, agent_id, choice.id, choice.provider
            )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_agent_name_conflict(exc):
            raise conflict("Agent name already exists") from exc
        raise
    await db.refresh(row)
    return serialize(row, tools, ctx.platform_admin, selection)


def _valid_tool_definition(tool: Tool) -> bool:
    """Check saved declarations locally. Never echo validator errors or schema values."""
    schema = tool.input_schema
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return False
    try:
        if tool.scope == "internal":
            # Internal tools accept nested invoice objects, unlike the ERP tool editor.
            if not tool.handler_key:
                return False
            Draft202012Validator.check_schema(schema)
        else:
            validate_tool_config(schema, tool.url_template or "", tool.response_fields)
        return all(key in properties for key in schema.get("required", []))
    except (ValueError, TypeError, AttributeError, SchemaError):
        return False


async def run_preflight(agent_id: UUID, db: AsyncSession, ctx: Ctx) -> RunPreflightResponse:
    """Inspect saved configuration without starting a run or contacting external services."""
    cid = require_client(ctx)
    agent = await owned(db, cid, agent_id)
    issues: list[RunPreflightIssue] = []

    def report(code: str, message: str) -> None:
        issues.append(RunPreflightIssue(code=code, message=message))

    if not agent.enabled:
        report("agent_disabled", "Enable the agent before running it.")

    selection = await model_selection.find_selection(db, cid, agent_id)
    if selection is None:
        report("model_not_selected", "Select a provider and model for this agent.")
    else:
        try:
            choice = selected_model(selection.model, Provider(selection.provider))
        except ValueError:
            report("model_selection_invalid", "Choose a supported model for the selected provider.")
        else:
            if not model_selection.provider_key(choice.provider):
                report("provider_not_configured", "Set the selected provider's server API key.")

    # Match the run loop: disabled tools are never offered to the model. No tools is valid.
    tools = [tool for tool in await agent_tools(db, cid, agent_id) if tool.enabled]
    if len({tool.name for tool in tools}) != len(tools):
        report("duplicate_tool_names", "Give each enabled tool a distinct name.")
    if not all(_valid_tool_definition(tool) for tool in tools):
        report("tool_config_invalid", "Check enabled tools' input schemas and request mappings.")

    connection_ids = {tool.connection_id for tool in tools if tool.scope == "client"}
    if connection_ids:
        # Project only IDs: a preflight must not fetch or decrypt ERP credentials.
        available = await db.scalars(
            select(Connection.id).where(
                Connection.client_id == cid,
                Connection.id.in_(connection_ids),
                Connection.enabled.is_(True),
            )
        )
        if set(available.all()) != connection_ids:
            report("connection_unavailable", "An enabled tool needs an active ERP connection.")

    return RunPreflightResponse(ready=not issues, issues=issues)


async def get_model_selection(agent_id: UUID, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    await owned(db, cid, agent_id)
    selection = await model_selection.find_selection(db, cid, agent_id)
    if selection is None:
        raise not_found()
    return model_selection.serialize_selection(selection)


async def set_model_selection(agent_id: UUID, body, db: AsyncSession, ctx: Ctx):
    row = await owned(db, require_client(ctx), agent_id)
    choice = model_selection.validate_selection(body.model, body.provider)
    row.model = choice.id
    selection = await model_selection.save_selection(db, ctx, agent_id, choice.id, choice.provider)
    await db.commit()
    await db.refresh(selection)
    return model_selection.serialize_selection(selection)


async def delete_agent(agent_id: UUID, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    row = await owned(db, cid, agent_id)
    count = await db.scalar(
        select(func.count()).select_from(Run).where(Run.client_id == cid, Run.agent_id == agent_id)
    )
    if count:
        raise conflict("Agent has runs; disable it instead")
    await db.delete(row)
    await db.commit()
