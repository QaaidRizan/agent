from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import HTTPException
from fastapi.security import HTTPBearer
from jwt import PyJWKClient

from app.core.config import get_settings

bearer_scheme = HTTPBearer(auto_error=False, scheme_name="BearerAuth")


@dataclass(frozen=True)
class Ctx:
    user_id: UUID
    client_id: UUID | None
    role: str | None
    platform_admin: bool
    memberships: tuple[tuple[UUID, str, str], ...]


@lru_cache
def _jwks_client(url: str) -> PyJWKClient:
    return PyJWKClient(url, lifespan=300)


def verify_token(token: str) -> dict:
    settings = get_settings()
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") == "HS256" and settings.supabase_jwt_secret:
            key = settings.supabase_jwt_secret
            algorithms = ["HS256"]
        elif header.get("alg") in {"RS256", "ES256"} and settings.supabase_jwks_url:
            key = _jwks_client(settings.supabase_jwks_url).get_signing_key_from_jwt(token).key
            algorithms = [header["alg"]]
        else:
            raise ValueError("Unsupported signing key")
        claims = jwt.decode(
            token,
            key,
            algorithms=algorithms,
            audience="authenticated",
            options={"require": ["sub", "exp", "aud"]},
        )
        if claims.get("role") != "authenticated":
            raise ValueError("Not a user access token")
        return claims
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise HTTPException(401, "Invalid access token") from exc


def require_client(ctx: Ctx) -> UUID:
    if ctx.client_id is None:
        raise HTTPException(400, "X-Client-Id required")
    return ctx.client_id
