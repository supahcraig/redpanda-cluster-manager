import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

import database
from config import get_settings
from operations import build_engine
from routers import clusters, meta

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


def make_engine(settings):
    """The real Terraform and Kubernetes, or stand-ins when CM_FAKE=1."""
    if settings.fake:
        from fakes import FakeKube, FakeTerraform
        kube, terraform = FakeKube(auto=True), FakeTerraform(delay_s=settings.fake_delay_s)
        kube.terraform = terraform
    else:
        from kube import Kube
        from terraform_runner import TerraformRunner
        kube = Kube()
        terraform = TerraformRunner(settings.module_dir, settings.work_root, settings.state_bucket)
    return build_engine(kube, terraform, settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await database.init_db()
    await app.state.engine.recover()
    yield


def create_app():
    app = FastAPI(title="Redpanda Cluster Manager", version="0.1.0", lifespan=lifespan)
    app.state.engine = make_engine(get_settings())
    app.include_router(clusters.router, prefix="/api", tags=["clusters"])
    app.include_router(meta.router, prefix="/api", tags=["meta"])
    return app


app = create_app()
