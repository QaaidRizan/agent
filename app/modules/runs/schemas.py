from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.schemas import StrictRequest
from app.core.model_catalog import Provider


class CreateRun(StrictRequest):
    input: str = Field(min_length=1, max_length=4000)
    context: dict[str, str | int | float | bool] | None = None


class RunUsage(BaseModel):
    input_tokens: int
    output_tokens: int


class RunResponse(BaseModel):
    id: UUID
    agent_id: UUID
    status: Literal["running", "succeeded", "failed", "max_steps", "timeout"]
    input: str
    context: dict[str, Any]
    output: str | None
    error: str | None
    model: str
    provider: Provider | None = None
    model_selection_id: UUID | None = None
    usage: RunUsage
    started_at: datetime
    finished_at: datetime | None
    system_prompt_snapshot: str | None = None


class RunStepResponse(BaseModel):
    seq: int
    loop_no: int
    type: Literal["llm", "tool"]
    tool_name: str | None
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    output_truncated: bool
    error: str | None
    duration_ms: int | None
    input_tokens: int | None
    output_tokens: int | None


class RunDetailResponse(RunResponse):
    steps: list[RunStepResponse]


class AgentRunAuditResponse(BaseModel):
    id: str
    client_id: UUID
    agent_id: UUID
    run_id: UUID
    seq: int
    event_type: Literal["llm_request", "llm_response", "tool_call", "tool_result", "run_finished"]
    loop_no: int | None
    provider: Provider | None
    model: str | None
    method: str | None
    url: str | None
    tool_id: UUID | None
    tool_name: str | None
    request_payload: Any | None
    response_payload: Any | None
    request_truncated: bool
    response_truncated: bool
    status_code: int | None
    duration_ms: int | None
    error: str | None
    created_at: datetime


class AgentRunAuditPage(BaseModel):
    data: list[AgentRunAuditResponse]
