"""Audit mapping and transaction-local PostgreSQL request attribution."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Identity, Integer, Text, event, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.audit import current_audit
from app.db.base import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = {"schema": "app"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    event_type: Mapped[str] = mapped_column(Text)
    request_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    actor_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    actor_source: Mapped[str | None] = mapped_column(Text)
    client_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    auth_mode: Mapped[str] = mapped_column(Text)
    method: Mapped[str | None] = mapped_column(Text)
    route: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str | None] = mapped_column(Text)
    resource_id: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    peer_ip: Mapped[str | None] = mapped_column(Text)
    before_values: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_values: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    changed_fields: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )


class AuditedSession(Session):
    """Only application sessions install audit context."""


def set_transaction_context(connection) -> None:
    audit = current_audit.get()
    values = {
        "request_id": str(audit.request_id) if audit else "",
        "actor_user_id": str(audit.actor_user_id) if audit and audit.actor_user_id else "",
        "client_id": str(audit.client_id) if audit and audit.client_id else "",
        "actor_source": (audit.actor_source or "") if audit else "",
        "auth_mode": audit.auth_mode if audit else "database",
        "method": audit.method if audit else "",
        "route": audit.route if audit else "",
    }
    connection.execute(
        text(
            "SELECT " + ", ".join(f"set_config('app.audit_{key}', :{key}, true)" for key in values)
        ),
        values,
    )


@event.listens_for(AuditedSession, "after_begin")
def audit_transaction_begin(session, transaction, connection):
    set_transaction_context(connection)


@event.listens_for(AuditedSession, "before_flush")
def audit_before_flush(session, flush_context, instances):
    # Identity can be resolved after the transaction's first SELECT.
    set_transaction_context(session.connection())


@event.listens_for(AuditedSession, "do_orm_execute")
def audit_bulk_mutation(state):
    if state.is_insert or state.is_update or state.is_delete:
        set_transaction_context(state.session.connection())
