from typing import AsyncGenerator
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.config import settings

# Trade-off: Using asyncpg enables high concurrency for PostgreSQL which is ideal for a webhook/queue system
# We configure pool size and max overflow for typical load.
engine = create_async_engine(
    settings.database_url,
    pool_size=10,
    max_overflow=20,
    echo=False,  # Set to True for SQL query debugging
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency to provide a database session for FastAPI endpoints."""
    async with AsyncSessionLocal() as session:
        yield session
