"""SQLite through SQLAlchemy's async engine. Tests replace SessionLocal."""
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from config import get_settings
from models import Base

SessionLocal = None
_engine = None


async def init_db():
    global SessionLocal, _engine
    if SessionLocal is not None:
        return
    _engine = create_async_engine(f"sqlite+aiosqlite:///{get_settings().db_path}")
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    SessionLocal = async_sessionmaker(_engine, expire_on_commit=False)


async def get_db():
    async with SessionLocal() as session:
        yield session
