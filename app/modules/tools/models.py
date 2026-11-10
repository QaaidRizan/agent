from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Tool(Base):
    __tablename__ = "tools"
    __table_args__ = (
        CheckConstraint("name ~ '^[a-z][a-z0-9_]{2,63}$'"),
        CheckConstraint("length(description) between 10 and 1000"),
        CheckConstraint("jsonb_typeof(input_schema) = 'object'"),
        CheckConstraint("method is null or method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')"),
        CheckConstraint("jsonb_typeof(response_fields) = 'array'"),
        CheckConstraint(
            "(scope = 'internal' and client_id is null and connection_id is null "
            "and url_template is null and method is null and type = 'read' "
            "and handler_key is not null) "
            "or (scope = 'client' and client_id is not null and connection_id is not null "
            "and url_template is not null "
            "and (method is null or method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')) "
            "and type = case when coalesce(method, 'GET') = 'GET' then 'read'::app.tool_type "
            "else 'write'::app.tool_type end and handler_key is null)"
        ),
        ForeignKeyConstraint(
            ["connection_id", "client_id"], ["app.connections.id", "app.connections.client_id"]
        ),
        Index(
            "tools_internal_name_uq",
            "name",
            unique=True,
            postgresql_where=text("client_id is null"),
        ),
        Index(
            "tools_client_name_uq",
            "client_id",
            "name",
            unique=True,
            postgresql_where=text("client_id is not null"),
        ),
        Index("tools_client_idx", "client_id"),
        Index("tools_connection_client_idx", "connection_id", "client_id"),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    client_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.clients.id", ondelete="CASCADE")
    )
    scope: Mapped[str] = mapped_column(
        ENUM("internal", "client", name="tool_scope", schema="app", create_type=False),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(
        ENUM("read", "write", name="tool_type", schema="app", create_type=False),
        nullable=False,
        server_default=text("'read'"),
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    connection_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    method: Mapped[str | None] = mapped_column(Text)
    url_template: Mapped[str | None] = mapped_column(Text)
    response_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    handler_key: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
