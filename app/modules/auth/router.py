import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.api.dependencies import get_ctx
from app.core import security
from app.core.audit import identify_actor
from app.core.security import Ctx, bearer_scheme
from app.modules.auth import service
from app.modules.auth.schemas import AuthRequest, IdentityResponse, RefreshRequest, SignoutResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", status_code=201)
async def signup(body: AuthRequest) -> dict:
    return await service.signup(body.email, body.password)


@router.post("/signin")
async def signin(body: AuthRequest) -> dict:
    return await service.signin(body.email, body.password)


@router.post("/refresh")
async def refresh(body: RefreshRequest) -> dict:
    return await service.refresh(body.refresh_token)


@router.post("/signout", response_model=SignoutResponse)
async def signout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, str]:
    if credentials is None:
        raise HTTPException(401, "Bearer access token required")
    try:
        claims = await asyncio.to_thread(security.verify_token, credentials.credentials)
        identify_actor(UUID(claims["sub"]), "bearer")
    except (HTTPException, KeyError, ValueError, TypeError):
        # Supabase still decides whether signout succeeds; never trust a decoded-only JWT.
        pass
    await service.signout(credentials.credentials)
    return {"message": "Signed out"}


identity_router = APIRouter()


@identity_router.get("/me", tags=["identity"], response_model=IdentityResponse)
async def me(ctx: Ctx = Depends(get_ctx)):
    active = next(((cid, name) for cid, _, name in ctx.memberships if cid == ctx.client_id), None)
    return {
        "user_id": ctx.user_id,
        "client": {"id": active[0], "name": active[1]} if active else None,
        "role": ctx.role,
        "platform_admin": ctx.platform_admin,
        "memberships": [
            {"client_id": cid, "name": name, "role": role} for cid, role, name in ctx.memberships
        ],
    }
