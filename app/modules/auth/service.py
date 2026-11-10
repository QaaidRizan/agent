from uuid import UUID

import httpx
from fastapi import HTTPException

from app.core.audit import identify_actor
from app.core.config import get_settings


async def _auth_request(
    path: str,
    *,
    payload: dict | None = None,
    access_token: str | None = None,
) -> dict:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise HTTPException(503, "Supabase Auth is not configured")

    headers = {"apikey": settings.supabase_publishable_key}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{settings.supabase_url.rstrip('/')}/auth/v1/{path}",
                headers=headers,
                json=payload,
            )
    except httpx.RequestError as exc:
        raise HTTPException(502, "Supabase Auth is unavailable") from exc

    if not response.is_success:
        if response.status_code == 429:
            raise HTTPException(429, "Too many authentication attempts; try again later")
        if path.startswith("token"):
            raise HTTPException(401, "Invalid email, password, or refresh token")
        if path == "logout":
            raise HTTPException(401, "Invalid or expired access token")
        raise HTTPException(400, "Unable to create account with these details")
    if response.status_code == 204 or not response.content:
        return {}
    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(502, "Supabase Auth returned an invalid response") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "Supabase Auth returned an invalid response")
    user = data.get("user")
    if isinstance(user, dict):
        try:
            identify_actor(UUID(str(user.get("id"))), "auth_provider")
        except ValueError:
            pass
    return data


async def signup(email: str, password: str) -> dict:
    return await _auth_request("signup", payload={"email": email, "password": password})


async def signin(email: str, password: str) -> dict:
    return await _auth_request(
        "token?grant_type=password", payload={"email": email, "password": password}
    )


async def refresh(refresh_token: str) -> dict:
    return await _auth_request(
        "token?grant_type=refresh_token", payload={"refresh_token": refresh_token}
    )


async def signout(access_token: str) -> dict:
    return await _auth_request("logout", access_token=access_token)
