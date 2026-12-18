from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import callers
from database import get_db
from models import ApiCaller

router = APIRouter()


class NewCaller(BaseModel):
    name: str
    cidr: str


async def apply_and_view(request, db):
    """Bring the load balancer in line with the list. If Kubernetes refuses, the list stands and the reply says so:
    the next change, or the next start of the control plane, tries again."""
    kube = request.app.state.engine.kube
    error = None
    try:
        await callers.sync(kube, db)
    except Exception as e:
        callers.logger.exception("could not apply the API callers to the load balancer")
        error = f"saved, but not applied to the load balancer yet: {e}"
    return await callers.view(kube, db, error)


@router.get("/callers")
async def list_callers(request: Request, db: AsyncSession = Depends(get_db)):
    return await callers.view(request.app.state.engine.kube, db)


@router.post("/callers", status_code=201)
async def add_caller(body: NewCaller, request: Request, db: AsyncSession = Depends(get_db)):
    try:
        name, cidr = callers.check_name(body.name), callers.check_cidr(body.cidr)
    except callers.CallerError as e:
        raise HTTPException(422, str(e)) from None
    if await db.get(ApiCaller, name) is not None:
        raise HTTPException(409, f"there is already a caller named {name}")
    same = (await db.execute(select(ApiCaller).where(ApiCaller.cidr == cidr))).scalar_one_or_none()
    if same is not None:
        raise HTTPException(409, f"{cidr} is already allowed, as {same.name}")
    db.add(ApiCaller(name=name, cidr=cidr))
    await db.commit()
    return await apply_and_view(request, db)


@router.delete("/callers/{name}")
async def remove_caller(name: str, request: Request, db: AsyncSession = Depends(get_db)):
    caller = await db.get(ApiCaller, name)
    if caller is None:
        raise HTTPException(404, f"no caller named {name}")
    await db.delete(caller)
    await db.commit()
    return await apply_and_view(request, db)
