# SQLAlchemy connection pooling for Postgres

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def create_async_db_engine(url: str | None = None) -> AsyncEngine:
    return create_async_engine(
        url or settings.analytics_async_database_url,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
    )


engine: AsyncEngine = create_async_db_engine(settings.analytics_async_database_url)


async def get_db_connection() -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as connection:
        yield connection


async def check_db_health(db_engine: AsyncEngine | None = None) -> bool:
    target_engine = db_engine or engine
    try:
        async with target_engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Database health check failed: %s", exc)
        return False
