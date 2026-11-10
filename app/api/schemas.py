"""Shared API request rules and response envelopes."""

from pydantic import BaseModel, ConfigDict

DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 100


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page[Item](BaseModel):
    data: list[Item]
    next_cursor: str | None
    total: int | None = None


class ExecutionError(BaseModel):
    code: str
    message: str
