"""Owner-scoped chat DTOs. Only a server-issued ID can identify an approval."""

import re
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

from app.api.schemas import StrictRequest

# Keep obvious pasted credentials out of prompts, chat storage, previews and diagnostics.
_CREDENTIAL = re.compile(
    r"""(?ix)
    \bbearer\s+[a-z0-9._~+/-]+=*
    | \bbasic\s+[a-z0-9+/]{8,}={1,2}(?:$|\s)
    | \b(?:api[-_ ]?key|authorization|password|passwd|secret|(?:access|refresh)[-_ ]?token
       |token|private[-_ ]?key|credential|cookie)["']?\s*(?:[:=]|\bis\b)
    | \b(?:sk-|gsk_|gh[pousr]_)[a-z0-9_-]{12,}
    | \beyJ[a-z0-9_-]{6,}\.[a-z0-9_-]+\.[a-z0-9_-]+
    | -----BEGIN[\sA-Z]*PRIVATE\sKEY-----
    | ://[^\s/]+:[^\s/]+@
    | [\x00-\x08\x0b\x0c\x0e-\x1f\x7f]
    """
)


def unsafe_text(value: str) -> bool:
    return bool(_CREDENTIAL.search(value))


Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Decision = Literal["approve", "decline"]
State = Literal["ready", "running", "uncertain", "archived", "full"]


class CreateChat(StrictRequest):
    title: Title | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value and unsafe_text(value):
            raise ValueError("Remove credentials from the chat title.")
        return " ".join(value.split()) if value else None


class PostMessage(StrictRequest):
    request_id: UUID
    content: Content | None = None
    decision: Decision | None = None
    proposal_id: UUID | None = None
    last_message_id: UUID | None = None

    @model_validator(mode="after")
    def validate_turn(self) -> Self:
        if self.content is not None:
            if {"decision", "proposal_id"} & self.model_fields_set or unsafe_text(self.content):
                raise ValueError("Send chat text without secrets or decision fields.")
        elif (
            "content" in self.model_fields_set or self.decision is None or self.proposal_id is None
        ):
            raise ValueError("Use either content or a decision with its proposal ID.")
        return self


class ChatSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_id: UUID
    title: str
    updated_at: datetime


class ChatList(BaseModel):
    data: list[ChatSummary]


class Message(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    run_id: UUID | None = None


class PendingChange(BaseModel):
    id: UUID
    description: str
    expires_at: datetime


class Chat(ChatSummary):
    messages: list[Message]
    pending_change: PendingChange | None
    state: State
