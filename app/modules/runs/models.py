from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["agent_id", "client_id"],
            ["app.agents.id", "app.agents.client_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["model_selection_id", "agent_id", "client_id"],
            [
                "app.model_selections.id",
                "app.model_selections.agent_id",
                "app.model_selections.client_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "provider in ('gemini', 'openai', 'anthropic', 'deepseek', 'groq')",
            name="runs_provider_check",
        ),
        UniqueConstraint("id", "agent_id", "client_id", name="runs_trace_identity_uq"),
        Index("runs_model_selection_idx", "model_selection_id", "agent_id", "client_id"),
        Index("runs_client_started_idx", "client_id", text("started_at desc")),
        Index("runs_agent_started_idx", "agent_id", text("started_at desc")),
        Index("runs_agent_client_idx", "agent_id", "client_id"),
        Index("runs_running_idx", "started_at", postgresql_where=text("status = 'running'")),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    client_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    triggered_by: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    output: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        ENUM(
            "running",
            "succeeded",
            "failed",
            "max_steps",
            "timeout",
            name="run_status",
            schema="app",
            create_type=False,
        ),
        nullable=False,
        server_default=text("'running'"),
    )
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str | None] = mapped_column(Text)
    model_selection_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    system_prompt_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    total_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    total_output_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunStep(Base):
    __tablename__ = "run_steps"
    __table_args__ = (UniqueConstraint("run_id", "seq"), {"schema": "app"})

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.runs.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    loop_no: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(
        ENUM("llm", "tool", name="step_type", schema="app", create_type=False), nullable=False
    )
    tool_name: Mapped[str | None] = mapped_column(Text)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AgentRunAudit(Base):
    """Ordered, redacted provider and tool events for debugging one agent run."""

    __tablename__ = "agent_run_audits"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "agent_id", "client_id"],
            ["app.runs.id", "app.runs.agent_id", "app.runs.client_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("run_id", "seq"),
        CheckConstraint(
            "event_type in ("
            "'llm_request', 'llm_response', 'tool_call', 'tool_result', 'run_finished')",
            name="agent_run_audits_event_type_check",
        ),
        CheckConstraint(
            "provider is null or provider in ('gemini', 'openai', 'anthropic', 'deepseek', 'groq')",
            name="agent_run_audits_provider_check",
        ),
        Index("agent_run_audits_tenant_idx", "client_id", "run_id", "seq"),
        {"schema": "app"},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    client_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    loop_no: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    method: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    tool_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    tool_name: Mapped[str | None] = mapped_column(Text)
    request_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    response_payload: Mapped[dict[str, Any] | list | str | None] = mapped_column(JSONB)
    request_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    response_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    status_code: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
