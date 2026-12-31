from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings

application_engine: AsyncEngine = create_async_engine(
    settings.application_async_database_url,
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
