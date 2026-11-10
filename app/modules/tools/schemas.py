from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.api.schemas import StrictRequest
from app.modules.connections.schemas import ConnectionTestResponse


class CreateTool(StrictRequest):
    name: str = Field(pattern="^[a-z][a-z0-9_]{2,63}$")
    description: str = Field(min_length=10, max_length=1000)
    connection_id: UUID
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] | None = "GET"
    url_template: str = Field(pattern="^/")
    input_schema: dict[str, Any]
    response_fields: list[str] = Field(default_factory=list)


class UpdateTool(StrictRequest):
    name: str | None = Field(default=None, pattern="^[a-z][a-z0-9_]{2,63}$")
    description: str | None = Field(default=None, min_length=10, max_length=1000)
    connection_id: UUID | None = None
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] | None = None
    url_template: str | None = Field(default=None, pattern="^/")
    input_schema: dict[str, Any] | None = None
    response_fields: list[str] | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def no_nulls(self):
        if any(
            getattr(self, key) is None for key in self.model_fields_set if key != "method"
        ):
            raise ValueError("Tool fields cannot be null")
        return self


class TestTool(StrictRequest):
    input: dict[str, Any]
    confirm_write: bool = False


class ToolResponse(BaseModel):
    id: UUID
    name: str
    description: str
    scope: Literal["client", "internal"]
    type: Literal["read", "write"]
    connection_id: UUID | None
    method: str | None
    url_template: str | None
    input_schema: dict[str, Any]
    response_fields: list[str]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class ToolTestResponse(ConnectionTestResponse):
    raw_size_bytes: int | None = None
    truncated: bool | None = None
    result: Any = None
