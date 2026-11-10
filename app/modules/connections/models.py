from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Connection(Base):
    __tablename__ = "connections"
    __table_args__ = (
        CheckConstraint("length(name) between 1 and 80"),
        CheckConstraint(
            "(base_url ~ '^https://[^/\\s]+(/[^?\\s#]*)?$' "
            "or base_url ~ '^http://(localhost|127\\.0\\.0\\.1|\\[::1\\])"
            "(:[0-9]+)?(/[^?\\s#]*)?$')"
        ),
        CheckConstraint("auth_type <> 'api_key_header' or auth_header_name is not null"),
        CheckConstraint("auth_type <> 'basic' or auth_username is not null"),
        UniqueConstraint("client_id", "name"),
        UniqueConstraint("id", "client_id"),
        Index("connections_client_idx", "client_id"),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    client_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.clients.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    auth_type: Mapped[str] = mapped_column(
        ENUM(
            "api_key_header", "bearer", "basic", name="auth_type", schema="app", create_type=False
        ),
        nullable=False,
    )
    auth_header_name: Mapped[str | None] = mapped_column(Text)
    auth_username: Mapped[str | None] = mapped_column(Text)
    encrypted_secret: Mapped[str] = mapped_column(Text, nullable=False)
    secret_key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
