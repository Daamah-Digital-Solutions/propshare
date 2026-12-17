"""Async SQLAlchemy engine/session for the existing Postgres.

The engine is created lazily and defensively: if the async driver is missing or
the URL is unreachable, app import still succeeds and /healthz reports the DB as
down (Phase 0 graceful-failure requirement) rather than crashing the process.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None
# sessions for work running on its own event loop (``own_engine``), not the process pool's
_LOCAL_MAKER: ContextVar[async_sessionmaker[AsyncSession] | None] = ContextVar(
    "capimax_local_sessionmaker", default=None
)


def get_engine() -> AsyncEngine:
    """Return the process-wide async engine, creating it on first use."""
    global _engine, _sessionmaker
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            future=True,
        )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    local = _LOCAL_MAKER.get()
    if local is not None:
        return local
    if _sessionmaker is None:
        get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


@asynccontextmanager
async def own_engine(url: str | None = None) -> AsyncIterator[None]:
    """Sessions for work run on another event loop or in another process (``asyncio.run``):
    the pool's connections belong to the main loop, so this opens a small engine of its own on
    the running loop, to ``url`` (by default the same database), and closes it after."""
    engine = create_async_engine(url or get_engine().url, poolclass=NullPool)
    token = _LOCAL_MAKER.set(async_sessionmaker(engine, expire_on_commit=False))
    try:
        yield
    finally:
        _LOCAL_MAKER.reset(token)
        await engine.dispose()


async def _before_commit(session: AsyncSession) -> None:
    """Work every transaction does last: the certificate of each holding whose units moved
    is issued now, not only when the holder opens Certificates (``certificate_auto``)."""
    from app.services import certificate_auto

    await certificate_auto.issue_pending(session)


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Transactional session scope used by services in later phases."""
    maker = get_sessionmaker()
    async with maker() as session:
        async with session.begin():
            yield session
            await _before_commit(session)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a request-scoped session in a single transaction.

    Commits on success, rolls back on exception. Services called within the
    request share this session so a handler's writes are one atomic unit. The route
    dependency (``api.deps.SessionDep``) is function-scoped, so the commit happens before
    the response leaves: a success answer always means the work is saved.
    """
    maker = get_sessionmaker()
    async with maker() as session:
        try:
            yield session
            await _before_commit(session)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def ping_db() -> bool:
    """Return True iff a `SELECT 1` succeeds. Never raises."""
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _sessionmaker = None
