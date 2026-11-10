"""Connections business operations, authorization, and persistence."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import conflict, not_found
from app.core.security import Ctx, require_client
from app.integrations.crypto import encrypt_secret
from app.modules.connections.models import Connection
from app.modules.connections.schemas import CreateConnection, TestConnection, UpdateConnection
from app.modules.tools.http_executor import fetch_erp
from app.modules.tools.models import Tool


def database_constraint_name(exc: IntegrityError) -> str | None:
    original = exc.orig
    constraint_name = getattr(original, "constraint_name", None)
    if constraint_name is None:
        diagnostic = getattr(original, "diag", None)
        constraint_name = getattr(diagnostic, "constraint_name", None)
    return constraint_name


def is_connection_name_conflict(exc: IntegrityError) -> bool:
    """Return true only for the connections name unique constraint."""
    original = exc.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    return sqlstate == "23505" and database_constraint_name(exc) == "connections_client_id_name_key"


def is_connection_base_url_violation(exc: IntegrityError) -> bool:
    """Return true only for the connections base URL check constraint."""
    original = exc.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    return sqlstate == "23514" and database_constraint_name(exc) == "connections_base_url_check"


def serialize(row: Connection) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "base_url": row.base_url,
        "auth_type": row.auth_type,
        "auth_header_name": row.auth_header_name,
        "auth_username": row.auth_username,
        "has_secret": bool(row.encrypted_secret),
        "enabled": row.enabled,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def find_owned(db: AsyncSession, client_id: UUID, connection_id: UUID) -> Connection | None:
    return await db.scalar(
        select(Connection).where(Connection.id == connection_id, Connection.client_id == client_id)
    )


async def owned(db: AsyncSession, client_id: UUID, connection_id: UUID) -> Connection:
    row = await find_owned(db, client_id, connection_id)
    if row is None:
        raise not_found()
    return row


async def list_connections(limit: int, cursor: UUID | None, db: AsyncSession, ctx: Ctx):
    if not 1 <= limit <= 100:
        raise HTTPException(400, "limit must be 1..100")
    cid = require_client(ctx)
    total = await db.scalar(
        select(func.count()).select_from(Connection).where(Connection.client_id == cid)
    )
    query = (
        select(Connection)
        .where(Connection.client_id == cid)
        .order_by(Connection.id)
        .limit(limit + 1)
    )
    if cursor:
        query = query.where(Connection.id > cursor)
    rows = list((await db.scalars(query)).all())
    return {
        "data": [serialize(x) for x in rows[:limit]],
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
        "total": total,
    }


async def create_connection(body: CreateConnection, db: AsyncSession, ctx: Ctx):
    row = Connection(
        client_id=require_client(ctx),
        name=body.name,
        base_url=str(body.base_url).rstrip("/"),
        auth_type=body.auth_type,
        auth_header_name=body.auth_header_name,
        auth_username=body.auth_username,
        encrypted_secret=encrypt_secret(body.secret),
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_connection_name_conflict(exc):
            raise conflict("Connection name already exists") from exc
        if is_connection_base_url_violation(exc):
            raise HTTPException(
                400, "base_url must use https (or local HTTP in development)"
            ) from exc
        raise
    await db.refresh(row)
    return serialize(row)


async def get_connection(connection_id: UUID, db: AsyncSession, ctx: Ctx):
    return serialize(await owned(db, require_client(ctx), connection_id))


async def update_connection(
    connection_id: UUID, body: UpdateConnection, db: AsyncSession, ctx: Ctx
):
    row = await owned(db, require_client(ctx), connection_id)
    for key, value in body.model_dump(exclude_unset=True).items():
        if key == "secret":
            row.encrypted_secret = encrypt_secret(value)
            row.secret_key_version = 1
        elif key == "base_url":
            row.base_url = str(value).rstrip("/")
        else:
            setattr(row, key, value)
    if (
        row.auth_type == "api_key_header"
        and (not row.auth_header_name)
        or (row.auth_type == "basic" and (not row.auth_username))
    ):
        raise HTTPException(400, "Auth fields incomplete")
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_connection_name_conflict(exc):
            raise conflict("Connection name already exists") from exc
        if is_connection_base_url_violation(exc):
            raise HTTPException(
                400, "base_url must use https (or local HTTP in development)"
            ) from exc
        raise
    await db.refresh(row)
    return serialize(row)


async def delete_connection(connection_id: UUID, db: AsyncSession, ctx: Ctx):
    row = await owned(db, require_client(ctx), connection_id)
    used = await db.scalar(
        select(exists().where(Tool.connection_id == row.id, Tool.client_id == require_client(ctx)))
    )
    if used:
        raise conflict("Connection has tools")
    await db.delete(row)
    await db.commit()


async def test_connection(connection_id: UUID, body: TestConnection, db: AsyncSession, ctx: Ctx):
    row = await owned(db, require_client(ctx), connection_id)
    result = await fetch_erp(row, body.path, [])
    return {
        key: value
        for key, value in result.items()
        if key in {"ok", "status_code", "duration_ms", "error"}
    }
