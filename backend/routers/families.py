import asyncio

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

import families
from clouds import get_cloud
from database import get_db
from models import MachineFamily

router = APIRouter()


class NewFamily(BaseModel):
    name: str


def view(cloud, name):
    return {"name": name, "sizes": [cloud.size_dict(t) for t in cloud.sizes(name)]}


def require_editable():
    if not families.editable():
        raise HTTPException(409, f"machine families are fixed on {get_cloud().name}")
    return get_cloud()


@router.get("/families")
async def list_families(db: AsyncSession = Depends(get_db)):
    if not families.editable():
        return []
    from clouds.aws import CatalogueError
    cloud = get_cloud()
    cloud.families = await families.names(db)
    try:
        return await asyncio.to_thread(lambda: [view(cloud, name) for name in cloud.families])
    except CatalogueError as e:
        raise HTTPException(502, f"the EC2 catalogue could not be read: {e}") from None


@router.post("/families", status_code=201)
async def add_family(body: NewFamily, db: AsyncSession = Depends(get_db)):
    cloud = require_editable()
    from clouds.aws import FAMILY_RE, CatalogueError
    name = body.name.strip()
    if not FAMILY_RE.match(name):
        raise HTTPException(422, "a family is lower-case letters and digits, such as i4i or m7gd")
    if await db.get(MachineFamily, name) is not None:
        raise HTTPException(409, f"{name} is already in the list")
    try:
        every = await asyncio.to_thread(cloud.ec2.types, name)      # asked afresh: the answer decides what is saved
    except CatalogueError as e:
        raise HTTPException(502, f"the EC2 catalogue could not be read: {e}") from None
    if not every:
        raise HTTPException(404, f"EC2 has no instance types named {name}.* in this region")
    if not any(t.usable for t in every):
        raise HTTPException(422, f"no size of {name} has local NVMe storage, so brokers cannot run on it")
    db.add(MachineFamily(name=name))
    await db.commit()
    cloud.families = await families.names(db)
    return await asyncio.to_thread(view, cloud, name)


@router.delete("/families/{name}", status_code=204)
async def remove_family(name: str, db: AsyncSession = Depends(get_db)):
    cloud = require_editable()
    found = await db.get(MachineFamily, name)
    if found is None:
        raise HTTPException(404, f"{name} is not in the list")
    await db.delete(found)
    await db.commit()
    cloud.families = await families.names(db)
    return Response(status_code=204)
