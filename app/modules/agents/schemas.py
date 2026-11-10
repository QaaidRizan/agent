from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.api.schemas import StrictRequest
from app.core.model_catalog import DEFAULT_MODEL, ModelId, Provider


class CreateAgent(StrictRequest):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    provider: Provider | None = None
    model: ModelId = DEFAULT_MODEL
    external_prompt: str = ""
    internal_prompt: str | None = None
    max_steps: int = Field(default=8, ge=1, le=15)
    timeout_seconds: int = Field(default=60, ge=5, le=300)
    tool_ids: list[UUID] = Field(default_factory=list)


class UpdateAgent(StrictRequest):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    provider: Provider | None = None
    model: ModelId | None = None
    external_prompt: str | None = None
    internal_prompt: str | None = None
    max_steps: int | None = Field(default=None, ge=1, le=15)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    tool_ids: list[UUID] | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def no_nulls(self):
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Agent fields cannot be null")
        return self


class AgentToolResponse(BaseModel):
    id: UUID
    name: str
    scope: Literal["client", "internal"]


class AgentResponse(BaseModel):
    id: UUID
    name: str
    description: str
    model: str
    provider: Provider | None = None
    model_selection_id: UUID | None = None
    external_prompt: str
    internal_prompt: str | None = None
    max_steps: int
    timeout_seconds: int
    enabled: bool
    tools: list[AgentToolResponse]
    created_at: datetime
    updated_at: datetime


class ModelSelectionRequest(StrictRequest):
    provider: Provider
    model: ModelId


class ModelSelectionResponse(BaseModel):
    id: UUID
    client_id: UUID
    agent_id: UUID
    provider: Provider
    model: str
    created_by: UUID | None
    updated_by: UUID | None
    created_at: datetime
    updated_at: datetime


class ProviderResponse(BaseModel):
    provider: Provider
    label: str
    configured: bool
    credential_scope: Literal["server"] = "server"


class ProviderList(BaseModel):
    data: list[ProviderResponse]


class ModelResponse(BaseModel):
    id: ModelId
    provider: Provider
    label: str
    free_tier: bool
    preview: bool
    access_note: str | None
    credentials_configured: bool
    recommended: bool
    supports_tools: bool = True
    source: str


class ModelCatalogResponse(BaseModel):
    data: list[ModelResponse]
    verified_at: str
    scope: Literal["text_and_tool_calling"] = "text_and_tool_calling"
    free_tier_note: str
