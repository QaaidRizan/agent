"""Mapping for the private chat tables. Supabase SQL is authoritative."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AgentChat(Base):
    __tablename__ = "agent_chats"
    __table_args__ = (
        ForeignKeyConstraint(
            ["agent_id", "client_id"],
            ["app.agents.id", "app.agents.client_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "client_id", "agent_id", "owner_id"),
        Index(
            "agent_chats_owner_updated_idx",
            "client_id",
            "agent_id",
            "owner_id",
            text("updated_at desc"),
            text("id desc"),
        ),
        Index(
            "agent_chats_archive_idx",
            "archived_at",
            postgresql_where=text("archived_at is not null"),
        ),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    client_id: Mapped[UUID]
    agent_id: Mapped[UUID]
    owner_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pending_id: Mapped[UUID | None] = mapped_column(unique=True)
    pending_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    pending_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentChatTurn(Base):
    __tablename__ = "agent_chat_turns"
    __table_args__ = (
        ForeignKeyConstraint(
            ["chat_id", "client_id", "agent_id", "owner_id"],
            [
                "app.agent_chats.id",
                "app.agent_chats.client_id",
                "app.agent_chats.agent_id",
                "app.agent_chats.owner_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "agent_id", "client_id"],
            ["app.runs.id", "app.runs.agent_id", "app.runs.client_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("chat_id", "seq"),
        UniqueConstraint("chat_id", "request_id"),
        Index(
            "agent_chat_one_active_idx",
            "chat_id",
            unique=True,
            postgresql_where=text("state = 'running'"),
        ),
        Index(
            "agent_chat_one_decision_idx",
            "proposal_id",
            unique=True,
            postgresql_where=text("proposal_id is not null"),
        ),
        Index("agent_chat_turn_run_idx", "run_id", postgresql_where=text("run_id is not null")),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    client_id: Mapped[UUID]
    agent_id: Mapped[UUID]
    owner_id: Mapped[UUID]
    chat_id: Mapped[UUID]
    seq: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[UUID]
    fingerprint: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    user_text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    assistant_id: Mapped[UUID | None] = mapped_column(unique=True)
    assistant_text: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[UUID | None]
    decision: Mapped[str | None] = mapped_column(Text)
    proposal_id: Mapped[UUID | None]
