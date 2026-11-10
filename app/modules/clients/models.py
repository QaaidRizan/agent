from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    PrimaryKeyConstraint,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = (CheckConstraint("length(name) between 1 and 120"), {"schema": "app"})

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ClientMember(Base):
    __tablename__ = "client_members"
    __table_args__ = (
        PrimaryKeyConstraint("client_id", "user_id"),
        Index("client_members_user_idx", "user_id"),
        {"schema": "app"},
    )

    client_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("app.clients.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        # Supabase owns auth.users, so keep that FK in the SQL migration only.
        # Registering it here makes SQLAlchemy try to resolve an external table
        # that is intentionally absent from this application's ORM metadata.
        PG_UUID(as_uuid=True),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(
        ENUM("admin", "builder", "viewer", name="member_role", schema="app", create_type=False),
        nullable=False,
        server_default=text("'viewer'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
