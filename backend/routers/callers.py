from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

import callers
from database import get_db
from models import ApiCaller, ApiCallerRange

router = APIRouter()


class NewCaller(BaseModel):
    name: str
    ranges: list[str]


class NewRange(BaseModel):
    range: str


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
        name, ranges = callers.check_name(body.name), callers.check_ranges(body.ranges)
    except callers.CallerError as e:
        raise HTTPException(422, str(e)) from None
    if await db.get(ApiCaller, name) is not None:
        raise HTTPException(409, f"there is already a caller named {name}; add ranges to it instead")
    for cidr in ranges:
        await refuse_held(db, cidr)
    db.add(ApiCaller(name=name, ranges=[ApiCallerRange(cidr=c) for c in ranges]))
    await db.commit()
    return await apply_and_view(request, db)


@router.post("/callers/{name}/ranges", status_code=201)
async def add_range(name: str, body: NewRange, request: Request, db: AsyncSession = Depends(get_db)):
    caller = await found(db, name)
    try:
        cidr = callers.check_cidr(body.range)
    except callers.CallerError as e:
        raise HTTPException(422, str(e)) from None
    await refuse_held(db, cidr)
    caller.ranges.append(ApiCallerRange(cidr=cidr))
    await db.commit()
    return await apply_and_view(request, db)


@router.delete("/callers/{name}/ranges/{cidr:path}")
async def remove_range(name: str, cidr: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Removing a caller's last range removes the caller: a caller with no range would admit nothing."""
    caller = await found(db, name)
    held = next((r for r in caller.ranges if r.cidr == cidr), None)
    if held is None:
        raise HTTPException(404, f"{name} has no range {cidr}")
    if len(caller.ranges) == 1:
        await db.delete(caller)
    else:
        caller.ranges.remove(held)
    await db.commit()
    return await apply_and_view(request, db)


@router.delete("/callers/{name}")
async def remove_caller(name: str, request: Request, db: AsyncSession = Depends(get_db)):
    await db.delete(await found(db, name))
    await db.commit()
    return await apply_and_view(request, db)


async def found(db, name):
    caller = await db.get(ApiCaller, name)
    if caller is None:
        raise HTTPException(404, f"no caller named {name}")
    return caller


async def refuse_held(db, cidr):
    other = await callers.holder(db, cidr)
    if other is not None:
        raise HTTPException(409, f"{cidr} is already allowed, as {other}")
