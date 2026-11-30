import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

import database
from routers import clusters, meta

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await database.init_db()
    yield


def create_app():
    app = FastAPI(title="Redpanda Cluster Manager", version="0.1.0", lifespan=lifespan)
    app.include_router(clusters.router, prefix="/api", tags=["clusters"])
    app.include_router(meta.router, prefix="/api", tags=["meta"])
    return app


app = create_app()
