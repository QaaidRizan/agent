"""Clients business operations, authorization, and persistence."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import conflict, not_found
from app.core.security import Ctx
from app.modules.clients.models import Client, ClientMember
from app.modules.clients.schemas import AddMember, CreateClient


async def create_client(body: CreateClient, db: AsyncSession, ctx: Ctx):
    row = Client(name=body.name)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "name": row.name, "enabled": row.enabled, "created_at": row.created_at}


async def list_clients(limit: int, cursor: UUID | None, db: AsyncSession, ctx: Ctx):
    if not 1 <= limit <= 100:
        raise HTTPException(400, "limit must be 1..100")
    total = await db.scalar(select(func.count()).select_from(Client))
    query = select(Client).order_by(Client.id).limit(limit + 1)
    if cursor:
        query = query.where(Client.id > cursor)
    rows = list((await db.scalars(query)).all())
    data = [
        {"id": x.id, "name": x.name, "enabled": x.enabled, "created_at": x.created_at}
        for x in rows[:limit]
    ]
    return {
        "data": data,
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
        "total": total,
    }


async def add_member(client_id: UUID, body: AddMember, db: AsyncSession, ctx: Ctx):
    if not await db.get(Client, client_id):
        raise not_found()
    row = ClientMember(client_id=client_id, user_id=body.user_id, role=body.role)
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("Member exists or user is not in Supabase Auth") from exc
    return {"client_id": client_id, "user_id": body.user_id, "role": body.role}
