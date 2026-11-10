import re
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from app.api.schemas import ExecutionError, StrictRequest
from app.core.config import get_settings


class AuthType(StrEnum):
    API_KEY_HEADER = "api_key_header"
    BEARER = "bearer"
    BASIC = "basic"


class AuthHeaderName(StrEnum):
    X_API_KEY = "X-API-Key"
    API_KEY = "Api-Key"
    X_AUTH_TOKEN = "X-Auth-Token"
    X_ACCESS_TOKEN = "X-Access-Token"


def _valid_base_url(value: HttpUrl) -> bool:
    if value.scheme == "https":
        return True
    return (
        value.scheme == "http"
        and get_settings().allow_insecure_local_connections
        and (value.host.lower() in {"localhost", "127.0.0.1", "::1"})
    )


def safe_header(value: str | None) -> str | None:
    if value and (
        not re.fullmatch("[A-Za-z0-9-]+", value)
        or value.lower()
        in {"host", "authorization", "content-length", "transfer-encoding", "connection"}
    ):
        raise ValueError("Invalid auth header name")
    return value


def normalize_name(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("name cannot be empty")
    return value


class CreateConnection(StrictRequest):
    name: str = Field(min_length=1, max_length=80)
    base_url: HttpUrl
    auth_type: AuthType
    auth_header_name: AuthHeaderName | None = Field(
        default=None, description="API key header name; required for api_key_header auth."
    )
    auth_username: str | None = None
    secret: str = Field(min_length=1)
    _safe_header = field_validator("auth_header_name")(safe_header)
    _normalize_name = field_validator("name", mode="before")(normalize_name)

    @field_validator("base_url")
    @classmethod
    def https_only(cls, value: HttpUrl) -> HttpUrl:
        if not _valid_base_url(value):
            raise ValueError("base_url must use https (or local HTTP in development)")
        if value.username or value.password or value.query or value.fragment:
            raise ValueError("base_url cannot contain credentials, query, or fragment")
        return value

    @model_validator(mode="after")
    def check_auth(self):
        if self.auth_type == "api_key_header" and (not self.auth_header_name):
            raise ValueError("auth_header_name required")
        if self.auth_type == "basic" and (not self.auth_username):
            raise ValueError("auth_username required")
        return self


class UpdateConnection(StrictRequest):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: HttpUrl | None = None
    auth_type: AuthType | None = None
    auth_header_name: AuthHeaderName | None = Field(
        default=None, description="API key header name; required for api_key_header auth."
    )
    auth_username: str | None = None
    secret: str | None = Field(default=None, min_length=1)
    enabled: bool | None = None
    _safe_header = field_validator("auth_header_name")(safe_header)
    _normalize_name = field_validator("name", mode="before")(normalize_name)

    @model_validator(mode="after")
    def no_required_nulls(self):
        required = {"name", "base_url", "auth_type", "secret", "enabled"}
        if any(getattr(self, key) is None for key in self.model_fields_set & required):
            raise ValueError("Required connection fields cannot be null")
        return self

    @field_validator("base_url")
    @classmethod
    def https_only(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value and (not _valid_base_url(value)):
            raise ValueError("base_url must use https (or local HTTP in development)")
        if value and (value.username or value.password or value.query or value.fragment):
            raise ValueError("base_url cannot contain credentials, query, or fragment")
        return value


class TestConnection(StrictRequest):
    path: str = Field(pattern="^/")


class ConnectionResponse(BaseModel):
    id: UUID
    name: str
    base_url: str
    auth_type: AuthType
    auth_header_name: str | None
    auth_username: str | None
    has_secret: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


class ConnectionTestResponse(BaseModel):
    ok: bool
    status_code: int | None = None
    duration_ms: int | None = None
    error: ExecutionError | None = None
