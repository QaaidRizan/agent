from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint("length(name) between 1 and 120"),
        CheckConstraint("max_steps between 1 and 15"),
        CheckConstraint("timeout_seconds between 5 and 300"),
        UniqueConstraint("client_id", "name"),
        UniqueConstraint("id", "client_id"),
        Index("agents_client_idx", "client_id"),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    client_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.clients.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    model: Mapped[str] = mapped_column(Text, nullable=False)
    internal_prompt: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    external_prompt: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    manual_run_trigger: Mapped[dict[str, bool | float] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    max_steps: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("8"))
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("60"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AgentTool(Base):
    __tablename__ = "agent_tools"
    __table_args__ = (
        PrimaryKeyConstraint("agent_id", "tool_id"),
        Index("agent_tools_tool_idx", "tool_id"),
        {"schema": "app"},
    )

    agent_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.agents.id", ondelete="CASCADE"), nullable=False
    )
    tool_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.tools.id", ondelete="RESTRICT"), nullable=False
    )


class ModelSelection(Base):
    """One current provider/model choice per agent, owned by its tenant."""

    __tablename__ = "model_selections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["agent_id", "client_id"],
            ["app.agents.id", "app.agents.client_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("agent_id"),
        UniqueConstraint("id", "agent_id", "client_id"),
        CheckConstraint("provider in ('gemini','openai','anthropic','deepseek','groq')"),
        CheckConstraint("length(model) between 1 and 120"),
        Index("model_selections_client_idx", "client_id"),
        {"schema": "app"},
    )
    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    client_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    updated_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
