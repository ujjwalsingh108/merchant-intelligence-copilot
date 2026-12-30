from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings


def application_database_url() -> str:
    configured = settings.APPLICATION_DATABASE_URL
    if configured:
        if configured.startswith("postgresql://"):
            return configured.replace("postgresql://", "postgresql+asyncpg://", 1)
        if configured.startswith("postgres://"):
            return configured.replace("postgres://", "postgresql+asyncpg://", 1)
        return configured
    return settings.async_database_url


application_engine: AsyncEngine = create_async_engine(
    application_database_url(),
    pool_pre_ping=True,
)
ApplicationSession = async_sessionmaker(
    application_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_application_db() -> AsyncIterator[AsyncSession]:
    async with ApplicationSession() as session:
        yield session
