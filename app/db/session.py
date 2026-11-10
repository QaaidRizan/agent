"""Shared async SQLAlchemy engine and session factory."""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.audit import AuditedSession


def _create_session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        get_settings().database_url,
        # Avoid an extra network query on every checkout; recycle idle connections
        # periodically so the pooler does not keep old client connections forever.
        pool_pre_ping=False,
        pool_recycle=300,
        # Reuse a small number of client connections to the Supabase pooler.
        # Keep the client-side pool bounded; transaction pooling is server-side.
        pool_size=5,
        max_overflow=0,
        connect_args={"statement_cache_size": 0},
    )
    return async_sessionmaker(
        bind=engine, expire_on_commit=False, sync_session_class=AuditedSession
    )


SessionLocal = _create_session_factory()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
