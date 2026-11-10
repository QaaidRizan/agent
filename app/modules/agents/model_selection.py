"""Tenant model choices and shared server provider configuration."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import api_error
from app.core.config import get_settings
from app.core.model_catalog import (
    CATALOG_VERIFIED_AT,
    DEFAULT_MODEL,
    MODELS,
    PROVIDER_LABELS,
    SOURCES,
    Provider,
    selected_model,
)
from app.core.security import Ctx, require_client
from app.integrations.llm import ModelConfig
from app.modules.agents.models import ModelSelection


def validate_selection(model: str, provider: Provider | None = None):
    try:
        return selected_model(model, provider)
    except ValueError as exc:
        raise api_error(422, "model_selection_invalid", str(exc)) from None


async def find_selection(db: AsyncSession, client_id: UUID, agent_id: UUID):
    return await db.scalar(
        select(ModelSelection).where(
            ModelSelection.agent_id == agent_id,
            ModelSelection.client_id == client_id,
        )
    )


async def save_selection(
    db: AsyncSession, ctx: Ctx, agent_id: UUID, model: str, provider: Provider | None = None
) -> ModelSelection:
    choice = validate_selection(model, provider)
    statement = insert(ModelSelection).values(
        client_id=require_client(ctx),
        agent_id=agent_id,
        provider=choice.provider,
        model=choice.id,
        created_by=ctx.user_id,
        updated_by=ctx.user_id,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[ModelSelection.agent_id],
        set_={"provider": choice.provider, "model": choice.id, "updated_by": ctx.user_id},
        where=ModelSelection.client_id == require_client(ctx),
    ).returning(ModelSelection)
    return (await db.scalars(statement.execution_options(populate_existing=True))).one()


def serialize_selection(row: ModelSelection) -> dict:
    return {
        key: getattr(row, key)
        for key in (
            "id",
            "client_id",
            "agent_id",
            "provider",
            "model",
            "created_by",
            "updated_by",
            "created_at",
            "updated_at",
        )
    }


def provider_key(provider: Provider) -> str:
    secret = getattr(get_settings(), f"{provider.value}_api_key")
    return secret.get_secret_value().strip() if secret else ""


def provider_response(provider: Provider) -> dict:
    return {
        "provider": provider,
        "label": PROVIDER_LABELS[provider],
        "configured": bool(provider_key(provider)),
    }


def list_providers(ctx: Ctx) -> dict:
    require_client(ctx)
    return {"data": [provider_response(provider) for provider in Provider]}


def model_catalog(ctx: Ctx, provider: Provider | None, free_only: bool) -> dict:
    require_client(ctx)
    return {
        "verified_at": CATALOG_VERIFIED_AT,
        "free_tier_note": "Free tier is subject to provider quotas and project eligibility. "
        "A billing-enabled key can incur charges; this is not a spending cap.",
        "data": [
            {
                "id": m.id,
                "provider": m.provider,
                "label": m.label,
                "free_tier": m.free_tier,
                "preview": m.preview,
                "access_note": m.access_note,
                "credentials_configured": bool(provider_key(m.provider)),
                "recommended": m.id == DEFAULT_MODEL,
                "source": SOURCES[m.provider],
            }
            for m in MODELS
            if (provider is None or m.provider == provider) and (not free_only or m.free_tier)
        ],
    }


async def execution_config(db: AsyncSession, cid: UUID, agent_id: UUID) -> ModelConfig:
    selection = await find_selection(db, cid, agent_id)
    if selection is None:
        raise api_error(409, "model_not_selected", "Select a provider and model for this agent")
    choice = validate_selection(selection.model, Provider(selection.provider))
    key = provider_key(choice.provider)
    if not key:
        raise api_error(
            409,
            "provider_not_configured",
            "The server API key for the selected provider is not configured",
        )
    return ModelConfig(choice.provider, choice.id, key, selection.id)
