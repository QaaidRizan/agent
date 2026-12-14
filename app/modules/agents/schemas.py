from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.api.schemas import StrictRequest
from app.core.model_catalog import DEFAULT_MODEL, ModelId, Provider


class ManualRunTrigger(StrictRequest):
    """Canvas metadata only. Saving this trigger never calls or assigns a tool."""

    connected: bool = Field(strict=True)
    x: float = Field(strict=True, ge=0, le=1100, allow_inf_nan=False)
    y: float = Field(strict=True, ge=0, le=950, allow_inf_nan=False)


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
    manual_run_trigger: ManualRunTrigger | None = None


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
    manual_run_trigger: ManualRunTrigger | None = None

    @model_validator(mode="after")
    def reject_unexpected_nulls(self):
        # Omitting trigger metadata keeps the existing canvas; explicit null removes it.
        required_if_set = self.model_fields_set - {"manual_run_trigger"}
        if any(getattr(self, key) is None for key in required_if_set):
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
    manual_run_trigger: ManualRunTrigger | None = None
    created_at: datetime
    updated_at: datetime


class RunPreflightIssue(BaseModel):
    code: str
    message: str


class RunPreflightResponse(BaseModel):
    ready: bool
    issues: list[RunPreflightIssue]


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
