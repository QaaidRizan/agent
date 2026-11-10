from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.schemas import StrictRequest


class CreateClient(StrictRequest):
    name: str = Field(min_length=1, max_length=120)


class AddMember(StrictRequest):
    user_id: UUID
    role: str = Field(pattern="^(viewer|builder|admin)$")


class ClientResponse(BaseModel):
    id: UUID
    name: str
    enabled: bool
    created_at: datetime


class MemberResponse(BaseModel):
    client_id: UUID
    user_id: UUID
    role: str
