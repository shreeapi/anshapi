import redis.asyncio as aioredis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from .config import get_settings

s = get_settings()
engine = create_async_engine(
    s.database_url,
    **({"poolclass": NullPool} if s.env == "test" else {"pool_size": 20, "max_overflow": 10, "pool_pre_ping": True}),
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
redis = aioredis.from_url(s.redis_url, decode_responses=True)


async def get_db():
    async with SessionLocal() as db:
        yield db
