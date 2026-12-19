"""SQLite through SQLAlchemy's async engine. Tests replace SessionLocal."""
from sqlalchemy import event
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

    # The default journal lets one reader block a writer (and the reverse) until SQLite gives up after 5 s
    # with "database is locked". The UI polls while operations write, so: write-ahead logging, where readers
    # and the writer do not block each other, and a long wait before giving up on another writer.
    @event.listens_for(_engine.sync_engine, "connect")
    def _pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)
    SessionLocal = async_sessionmaker(_engine, expire_on_commit=False)


def _add_missing_columns(conn):
    """create_all never alters a table that exists, so columns added since a database was made are added here."""
    have = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(operations)")}
    if "params" not in have:
        conn.exec_driver_sql("ALTER TABLE operations ADD COLUMN params JSON")
    # 0.1.11: the one recorded zone became the list of zones held. Nothing is carried over: clusters made
    # before it are deleted first (README, upgrade notes).
    have = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(clusters)")}
    if "zones" not in have:
        conn.exec_driver_sql("ALTER TABLE clusters ADD COLUMN zones JSON")
    if "zone" in have:
        conn.exec_driver_sql("ALTER TABLE clusters DROP COLUMN zone")


async def get_db():
    async with SessionLocal() as session:
        yield session
