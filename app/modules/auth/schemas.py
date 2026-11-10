from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.api.schemas import StrictRequest


class AuthRequest(StrictRequest):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if "@" not in value or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("A valid email address is required")
        return value


class RefreshRequest(StrictRequest):
    refresh_token: str = Field(min_length=1, max_length=4096)


class IdentityClient(BaseModel):
    id: UUID
    name: str


class MembershipResponse(BaseModel):
    client_id: UUID
    name: str
    role: str


class IdentityResponse(BaseModel):
    user_id: UUID
    client: IdentityClient | None
    role: str | None
    platform_admin: bool
    memberships: list[MembershipResponse]


class SignoutResponse(BaseModel):
    message: str
