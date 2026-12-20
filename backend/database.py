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
    # 0.1.15: a caller became a name with one or more ranges. Each old row is a caller with its one range.
    # SQLite cannot drop a UNIQUE column, so the table is made again without it, in this same transaction.
    have = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(api_callers)")}
    if "cidr" in have:
        conn.exec_driver_sql("INSERT INTO api_caller_ranges (cidr, caller_name, added_at) "
                             "SELECT cidr, name, added_at FROM api_callers ORDER BY added_at, name")
        conn.exec_driver_sql("CREATE TABLE api_callers__new (name VARCHAR(40) NOT NULL, added_at DATETIME NOT NULL, "
                             "PRIMARY KEY (name))")
        conn.exec_driver_sql("INSERT INTO api_callers__new (name, added_at) "
                             "SELECT name, COALESCE(added_at, CURRENT_TIMESTAMP) FROM api_callers")
        conn.exec_driver_sql("DROP TABLE api_callers")
        conn.exec_driver_sql("ALTER TABLE api_callers__new RENAME TO api_callers")


async def get_db():
    async with SessionLocal() as session:
        yield session
