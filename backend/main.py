import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

import database
from config import get_settings
from operations import build_engine
import families
from routers import callers as callers_router
from routers import clusters, meta
from routers import families as families_router

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
logger = logging.getLogger(__name__)
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


def make_engine(settings):
    """The real Terraform and Kubernetes, or stand-ins when CM_FAKE=1."""
    if settings.fake:
        from fakes import FakeKube, FakeTerraform
        kube, terraform = FakeKube(auto=True), FakeTerraform(delay_s=settings.fake_delay_s)
        kube.terraform, terraform.kube = terraform, kube
        from fakes import FakeCloud
        cloud = FakeCloud(kube)
    else:
        from kube import Kube
        from terraform_runner import TerraformRunner
        kube = Kube()
        from clouds import get_cloud
        cloud = get_cloud()
        terraform = TerraformRunner(settings.module_dir, settings.work_root, settings.state_bucket,
                                    cloud=cloud, region=settings.region)
    return build_engine(kube, terraform, settings, cloud=cloud)


async def ensure_consoles(engine):
    """Give every running cluster its Console, and bring its public Service in line with the install's allowed
    ranges. Covers clusters brought up before Console existed, and a change to the ranges."""
    from sqlalchemy import select

    from models import Cluster
    from operations import ensure_console
    async with database.SessionLocal() as db:
        running = [(c.name, c.kafka_nodeport) for c in (await db.execute(select(Cluster).where(Cluster.state == "running"))).scalars()]
    for name, nodeport in running:
        try:
            await ensure_console(engine.kube, engine.settings, name, nodeport)
        except Exception:
            logger.exception("could not start the Console of %s", name)


async def ensure_api_service(engine):
    """Bring the internal load balancer for API callers in line with the stored list: recreated if it was deleted,
    corrected if it was changed, removed if a failed remove left it behind."""
    import callers
    try:
        async with database.SessionLocal() as db:
            await callers.sync(engine.kube, db)
    except Exception:
        logger.exception("could not bring the API callers' load balancer in line")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await database.init_db()
    await families.seed()
    await app.state.engine.recover()
    consoles = asyncio.create_task(ensure_consoles(app.state.engine))
    api_service = asyncio.create_task(ensure_api_service(app.state.engine))
    yield
    consoles.cancel()
    api_service.cancel()
    # Stopping: let any running Terraform finish what it is doing, so no lock or half-made resource is left.
    shutdown = getattr(app.state.engine.terraform, "shutdown", None)
    if shutdown is not None:
        await shutdown(grace_s=get_settings().shutdown_grace_s)


def create_app():
    app = FastAPI(title="Redpanda Cluster Manager", version="0.1.0", lifespan=lifespan)
    app.state.engine = make_engine(get_settings())
    app.include_router(clusters.router, prefix="/api", tags=["clusters"])
    app.include_router(meta.router, prefix="/api", tags=["meta"])
    app.include_router(families_router.router, prefix="/api", tags=["families"])
    app.include_router(callers_router.router, prefix="/api", tags=["callers"])
    if os.path.isdir(STATIC_DIR):
        mount_frontend(app)
    return app


def mount_frontend(app):
    """Serve the built React app; any path that is not a file or the API is a client-side route."""
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    assets = os.path.join(STATIC_DIR, "assets")
    if os.path.isdir(assets):
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            from fastapi import HTTPException
            raise HTTPException(404, "not found")
        return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app = create_app()
