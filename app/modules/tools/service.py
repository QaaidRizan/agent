"""Tools business operations, authorization, and persistence."""

import time
from uuid import UUID

from fastapi import HTTPException
from jsonschema import Draft202012Validator, ValidationError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import api_error, conflict, not_found
from app.core.security import Ctx, require_client
from app.modules.agents.models import Agent, AgentTool
from app.modules.connections.models import Connection
from app.modules.connections.service import find_owned
from app.modules.tools.http_executor import (
    PLACEHOLDER,
    build_path,
    execute_tool,
    fetch_erp,
    validate_tool_config,
)
from app.modules.tools.models import Tool
from app.modules.tools.schemas import CreateTool, TestTool, UpdateTool


def serialize(row: Tool) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "scope": row.scope,
        "type": row.type,
        "connection_id": row.connection_id,
        "method": row.method or "GET",
        "url_template": row.url_template,
        "input_schema": row.input_schema,
        "response_fields": row.response_fields,
        "enabled": row.enabled,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def visible(db: AsyncSession, client_id: UUID, tool_id: UUID) -> Tool:
    row = await db.scalar(
        select(Tool).where(
            Tool.id == tool_id, or_(Tool.client_id == client_id, Tool.scope == "internal")
        )
    )
    if row is None:
        raise not_found()
    return row


async def connection_owned(db: AsyncSession, client_id: UUID, connection_id: UUID) -> Connection:
    row = await find_owned(db, client_id, connection_id)
    if row is None:
        raise api_error(422, "tool_config_invalid", "Connection does not belong to this client")
    return row


def check_config(schema: dict, path: str, fields: list[str]) -> None:
    try:
        validate_tool_config(schema, path, fields)
    except ValueError as exc:
        raise api_error(422, "tool_config_invalid", str(exc)) from exc


async def list_tools(
    scope: str | None,
    enabled: bool | None,
    limit: int,
    cursor: UUID | None,
    db: AsyncSession,
    ctx: Ctx,
):
    if scope not in {None, "client", "internal"} or not 1 <= limit <= 100:
        raise HTTPException(400, "Invalid filter")
    query = select(Tool).where(or_(Tool.client_id == require_client(ctx), Tool.scope == "internal"))
    if scope:
        query = query.where(Tool.scope == scope)
    if enabled is not None:
        query = query.where(Tool.enabled == enabled)
    total = await db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    if cursor:
        query = query.where(Tool.id > cursor)
    rows = list((await db.scalars(query.order_by(Tool.id).limit(limit + 1))).all())
    return {
        "data": [serialize(x) for x in rows[:limit]],
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
        "total": total,
    }


async def create_tool(body: CreateTool, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    await connection_owned(db, cid, body.connection_id)
    check_config(body.input_schema, body.url_template, body.response_fields)
    method = body.method or "GET"
    row = Tool(
        client_id=cid,
        scope="client",
        type="read" if method == "GET" else "write",
        **body.model_dump(),
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("Tool name already exists") from exc
    await db.refresh(row)
    return serialize(row)


async def get_tool(tool_id: UUID, db: AsyncSession, ctx: Ctx):
    return serialize(await visible(db, require_client(ctx), tool_id))


async def update_tool(tool_id: UUID, body: UpdateTool, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    row = await visible(db, cid, tool_id)
    if row.scope == "internal":
        raise HTTPException(403, "Internal tools cannot be edited")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("connection_id"):
        await connection_owned(db, cid, changes["connection_id"])
    check_config(
        changes.get("input_schema", row.input_schema),
        changes.get("url_template", row.url_template),
        changes.get("response_fields", row.response_fields),
    )
    if "method" in changes and changes["method"] is None:
        changes.pop("method")
    for key, value in changes.items():
        setattr(row, key, value)
    if "method" in changes:
        row.type = "read" if changes["method"] == "GET" else "write"
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("Tool name already exists") from exc
    await db.refresh(row)
    return serialize(row)


async def delete_tool(tool_id: UUID, db: AsyncSession, ctx: Ctx):
    row = await visible(db, require_client(ctx), tool_id)
    if row.scope == "internal":
        raise HTTPException(403, "Internal tools cannot be deleted")
    await db.execute(
        delete(AgentTool).where(
            AgentTool.tool_id == row.id,
            AgentTool.agent_id.in_(select(Agent.id).where(Agent.client_id == require_client(ctx))),
        )
    )
    await db.delete(row)
    await db.commit()


async def test_tool(tool_id: UUID, body: TestTool, db: AsyncSession, ctx: Ctx):
    cid = require_client(ctx)
    row = await visible(db, cid, tool_id)
    connection = await connection_owned(db, cid, row.connection_id) if row.connection_id else None
    method = row.method or "GET"
    if method != "GET" and not body.confirm_write:
        return {
            "ok": False,
            "error": {
                "code": "write_confirmation_required",
                "message": "Set confirm_write to true to execute this write tool test",
            },
        }
    try:
        Draft202012Validator(row.input_schema).validate(body.input)
    except ValidationError:
        return {
            "ok": False,
            "error": {"code": "invalid_arguments", "message": "Invalid tool input"},
        }
    if connection:
        if not connection.enabled:
            return {
                "ok": False,
                "error": {"code": "erp_unreachable", "message": "Connection is disabled"},
            }
        try:
            path = build_path(row.url_template, body.input)
        except (ValueError, KeyError):
            return {
                "ok": False,
                "error": {"code": "invalid_arguments", "message": "Invalid URL argument"},
            }
        path_args = set(PLACEHOLDER.findall(row.url_template))
        request_body = (
            {key: value for key, value in body.input.items() if key not in path_args}
            if method in {"POST", "PUT", "PATCH", "DELETE"}
            else None
        )
        return await fetch_erp(
            connection, path, row.response_fields, method=method, body=request_body
        )
    start = time.monotonic()
    result = await execute_tool(row, body.input)
    return {
        "ok": "error" not in result,
        "duration_ms": int((time.monotonic() - start) * 1000),
        "result": result,
    }
