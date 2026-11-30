from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import ports
from database import get_db
from models import Cluster
from schemas import ClusterDefinition

router = APIRouter()


def view(c: Cluster):
    defn = ClusterDefinition(**c.definition)
    return {
        "id": c.id, "name": c.name, "state": c.state, "kafka_nodeport": c.kafka_nodeport, "zone": c.zone,
        "definition": defn.model_dump(), "derived": defn.derived().as_dict(),
        "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat(),
    }


async def load(db, cluster_id):
    c = await db.get(Cluster, cluster_id)
    if c is None:
        raise HTTPException(404, f"no cluster with id {cluster_id}")
    return c


@router.get("/clusters")
async def list_clusters(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Cluster).order_by(Cluster.name))).scalars().all()
    return [view(c) for c in rows]


@router.post("/clusters", status_code=201)
async def create_cluster(defn: ClusterDefinition, db: AsyncSession = Depends(get_db)):
    if (await db.execute(select(Cluster).where(Cluster.name == defn.name))).scalars().first():
        raise HTTPException(409, f"a cluster named {defn.name} already exists")
    used = set((await db.execute(select(Cluster.kafka_nodeport))).scalars().all())
    try:
        port = ports.allocate(used)
    except ports.NoPortsLeft as e:
        raise HTTPException(409, str(e)) from None
    c = Cluster(name=defn.name, definition=defn.model_dump(), kafka_nodeport=port)
    db.add(c)
    await db.commit()
    return view(c)


@router.get("/clusters/{cluster_id}")
async def get_cluster(cluster_id: int, db: AsyncSession = Depends(get_db)):
    return view(await load(db, cluster_id))


@router.put("/clusters/{cluster_id}")
async def update_cluster(cluster_id: int, defn: ClusterDefinition, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    if c.state != "defined":
        raise HTTPException(409, f"{c.name} is {c.state}; a definition can only be edited while the cluster is down")
    if defn.name != c.name:
        raise HTTPException(422, "a cluster cannot be renamed; create a new one")
    c.definition = defn.model_dump()
    await db.commit()
    return view(c)


@router.delete("/clusters/{cluster_id}", status_code=204)
async def delete_cluster(cluster_id: int, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    if c.state != "defined":
        raise HTTPException(409, f"{c.name} is {c.state}; bring it down first")
    await db.delete(c)
    await db.commit()
    return Response(status_code=204)
