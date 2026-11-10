"""Shared API request rules and response envelopes."""

from pydantic import BaseModel, ConfigDict


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page[Item](BaseModel):
    data: list[Item]
    next_cursor: str | None


class ExecutionError(BaseModel):
    code: str
    message: str
