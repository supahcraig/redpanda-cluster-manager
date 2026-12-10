import os

os.environ.update(CM_REGION="us-central1", CM_ZONES="us-central1-a,us-central1-b,us-central1-c", CM_FAKE="1", CM_POLL_S="0", CM_DEFAULT_CLIENT_CIDRS="10.1.0.0/16,10.68.0.0/14")

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import database
from models import Base

DEFN = dict(name="t1", machine_type="n2d-standard-16", brokers=3, disks=4, zones=["us-central1-c"],
            redpanda_version="v26.3.1", client_cidrs=["10.1.0.0/16"])


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    database.SessionLocal = maker
    yield maker
    await engine.dispose()


@pytest.fixture
async def client(sessions):
    from main import create_app
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        c.app = app
        yield c
