import asyncio
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import identify_actor, identify_tenant
from app.core.config import get_settings
from app.core.security import Ctx, bearer_scheme
from app.db.session import get_db
from app.modules.clients.models import Client, ClientMember


async def get_ctx(
    request: Request,
    x_client_id: UUID | None = Header(None),
    db: AsyncSession = Depends(get_db),
) -> Ctx:
    if not get_settings().auth_enabled:
        return identify_tenant(await development_context(db, x_client_id), development=True)
    credentials = await bearer_scheme(request)
    if credentials is None:
        raise HTTPException(401, "Bearer token required")
    claims = await asyncio.to_thread(security.verify_token, credentials.credentials)
    try:
        user_id = UUID(claims["sub"])
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(401, "Invalid subject") from exc
    identify_actor(user_id, "bearer")
    metadata = claims.get("app_metadata")
    platform_admin = isinstance(metadata, dict) and metadata.get("platform_admin") is True
    rows = (
        await db.execute(
            select(ClientMember.client_id, ClientMember.role, Client.name)
            .join(Client, Client.id == ClientMember.client_id)
            .where(ClientMember.user_id == user_id, Client.enabled.is_(True))
        )
    ).all()
    memberships = tuple(((cid, role, name) for cid, role, name in rows))
    if x_client_id is None:
        if len(memberships) == 1:
            x_client_id = memberships[0][0]
        elif len(memberships) > 1:
            raise HTTPException(400, "X-Client-Id required for multiple memberships")
        elif not platform_admin:
            raise HTTPException(403, "No client membership")
    role = next((r for cid, r, _ in memberships if cid == x_client_id), None)
    if x_client_id and role is None and (not platform_admin):
        raise HTTPException(403, "Not a member of this client")
    if x_client_id and role is None and platform_admin:
        selected_client = await db.scalar(
            select(Client.id).where(Client.id == x_client_id, Client.enabled.is_(True))
        )
        if selected_client is None:
            raise HTTPException(404, "Client not found")
    return identify_tenant(Ctx(user_id, x_client_id, role, platform_admin, memberships))


async def development_context(db: AsyncSession, client_id: UUID | None) -> Ctx:
    """Select a tenant without login while authentication is explicitly disabled."""
    memberships = ()
    if client_id is not None:
        client = await db.scalar(
            select(Client).where(Client.id == client_id, Client.enabled.is_(True))
        )
        if client is None:
            raise HTTPException(404, "Client not found")
        memberships = ((client.id, "admin", client.name),)
    # Tenant admin permissions allow local CRUD but keep internal prompts private.
    return Ctx(get_settings().development_user_id, client_id, "admin", False, memberships)


def require_role(min_role: str):

    async def dependency(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        rank = {"viewer": 0, "builder": 1, "admin": 2}
        if ctx.platform_admin or (ctx.role and rank[ctx.role] >= rank[min_role]):
            return ctx
        raise HTTPException(403, "Insufficient role")

    return dependency


async def require_platform_admin(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    if not get_settings().auth_enabled:
        return ctx
    if not ctx.platform_admin:
        raise HTTPException(403, "Platform admin required")
    return ctx
