from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

EventType = Literal["request_started", "request_finished", "data_change"]
AuditScope = Literal["tenant", "platform"]


class AuditEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # String avoids JavaScript precision loss for PostgreSQL bigint identifiers.
    id: str
    occurred_at: datetime
    event_type: EventType
    request_id: UUID | None
    actor_user_id: UUID | None
    actor_source: str | None
    client_id: UUID | None
    auth_mode: str
    method: str | None
    route: str | None
    action: str
    resource_type: str | None
    resource_id: str | None
    status_code: int | None
    outcome: str
    duration_ms: int | None
    peer_ip: str | None
    before_values: dict[str, Any] | None
    after_values: dict[str, Any] | None
    changed_fields: list[str]
