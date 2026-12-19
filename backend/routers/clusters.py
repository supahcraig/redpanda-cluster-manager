import shlex

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import kube
import ports
import render
from config import get_settings
from database import get_db
from engine import Busy, NothingToRetry
from models import BUSY_STATES, Cluster, Operation, Step
from clouds import get_cloud
from operations import leaving_pods, uneven_removal, zones_spread
from schemas import ANY_ZONE, ZONES_PER_SPREAD, ClusterDefinition

router = APIRouter()


def held_zones(c: Cluster):
    return list(c.zones or [])


def view(c: Cluster):
    defn = ClusterDefinition.stored(c.definition)
    zones = held_zones(c)
    return {
        "id": c.id, "name": c.name, "state": c.state, "kafka_nodeport": c.kafka_nodeport,
        # zones: where the cluster's machines are, empty when it holds none. zone: kept for callers that read
        # one; that zone for a one-zone cluster, null for a three-zone one.
        "zones": zones, "zone": zones[0] if len(zones) == 1 else None,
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


def check_zone(defn):
    """A named zone must be one this install places clusters in. Three zones may be any three of them, and the
    install must be able to place this machine type in all three: refused here, before anything is reserved."""
    settings = get_settings()
    zones = settings.zone_list
    for zone in defn.zones:
        if zone != ANY_ZONE and zone not in zones:
            raise HTTPException(422, f"zone {zone} is not one of this install's zones: {', '.join(zones)}")
    if len(defn.zones) == ZONES_PER_SPREAD:
        reason = get_cloud().three_zones(settings, list(defn.zones), defn.machine_type)
        if reason:
            raise HTTPException(422, f"a three-zone cluster cannot be made here: {reason}")


@router.post("/clusters", status_code=201)
async def create_cluster(defn: ClusterDefinition, db: AsyncSession = Depends(get_db)):
    check_zone(defn)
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
    check_zone(defn)
    c.definition = defn.model_dump()
    await db.commit()
    return view(c)


@router.delete("/clusters/{cluster_id}")
async def delete_cluster(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """A cluster that is down and has never held anything goes at once; otherwise it is torn down first."""
    c = await load(db, cluster_id)
    if c.state in BUSY_STATES:
        raise HTTPException(409, f"{c.name} is {c.state}; wait for that to finish")
    # Under the engine's lock, so no operation can start on a row that is being removed.
    async with request.app.state.engine.lock:
        await db.refresh(c)
        if c.state in BUSY_STATES:
            raise HTTPException(409, f"{c.name} is {c.state}; wait for that to finish")
        has_history = (await db.execute(select(Operation.id).where(Operation.cluster_id == c.id))).first()
        if c.state == "defined" and not has_history:    # never built: there is nothing anywhere to remove
            await db.delete(c)
            await db.commit()
            return Response(status_code=204)
    # Anything that has ever been built goes through the delete operation, so a failure is recorded and shown.
    return JSONResponse(op_view(await start(request, c, "delete")), status_code=202)


async def start(request, cluster, kind, params=None):
    try:
        return await request.app.state.engine.start(cluster.id, kind, params)
    except Busy as e:
        raise HTTPException(409, f"{cluster.name} is busy: {e}") from None


def op_view(op, steps=None):
    out = {"id": op.id, "cluster_id": op.cluster_id, "kind": op.kind, "status": op.status, "error": op.error,
           "started_at": op.started_at.isoformat(), "finished_at": op.finished_at.isoformat() if op.finished_at else None}
    if steps is not None:
        out["steps"] = [{"idx": s.idx, "name": s.name, "status": s.status, "output": s.output} for s in steps]
    return out


@router.post("/clusters/{cluster_id}/up", status_code=202)
async def bring_up(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    if c.state != "defined":
        raise HTTPException(409, f"{c.name} is {c.state}; only a cluster that is down can be brought up")
    return op_view(await start(request, c, "bring up"))


@router.post("/clusters/{cluster_id}/down", status_code=202)
async def bring_down(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    if c.state in BUSY_STATES:
        raise HTTPException(409, f"{c.name} is {c.state}; wait for that to finish")
    return op_view(await start(request, c, "bring down"))


SCALE_KINDS = ("add brokers", "remove broker")


def spread(c):
    """How many zones the cluster's brokers are spread over: they are added and removed that many at a time."""
    return zones_spread(c.definition)


class AddBrokers(BaseModel):
    count: int = Field(ge=1)


class RemoveBroker(BaseModel):
    skip_drain: bool = False     # stop the broker without moving its data off first


class FailBroker(BaseModel):
    pod: str = Field(pattern=r"^redpanda-[0-9]+$")


async def ready_to_scale(db, c):
    """A broker change needs a running cluster with no earlier change left half done."""
    if c.state != "running":
        raise HTTPException(409, f"{c.name} is {c.state}; brokers can only be added or removed while it is running")
    last = (await db.execute(select(Operation).where(Operation.cluster_id == c.id)
                             .order_by(Operation.id.desc()))).scalars().first()
    # A failed change that already altered the broker count still has clean-up to do (a machine or a
    # reservation). One that changed nothing, such as a refused reservation or a stalled drain, does not.
    if (last is not None and last.status == "failed" and last.kind in SCALE_KINDS
            and (last.params or {}).get("brokers") == c.definition["brokers"]):
        raise HTTPException(409, f"the last {last.kind} did not finish. Press Retry to complete it first.")


async def nothing_held_down(request, c):
    status = await live_status(request, c)
    if status.held_down:
        raise HTTPException(409, f"{', '.join(status.held_down)} {'is' if len(status.held_down) == 1 else 'are'} "
                                 "held down to fail a broker. Restore brokers first.")
    return status


@router.post("/clusters/{cluster_id}/brokers/add", status_code=202)
async def add_brokers(cluster_id: int, body: AddBrokers, request: Request, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    await ready_to_scale(db, c)
    step = spread(c)
    if body.count % step:
        raise HTTPException(422, f"{c.name} is spread over {step} zones, so brokers are added {step} at a time, one "
                                 f"in each zone: give a multiple of {step}")
    await nothing_held_down(request, c)
    return op_view(await start(request, c, "add brokers", {"brokers": c.definition["brokers"] + body.count}))


@router.post("/clusters/{cluster_id}/brokers/remove", status_code=202)
async def remove_broker(cluster_id: int, body: RemoveBroker, request: Request, db: AsyncSession = Depends(get_db)):
    """Remove the highest-numbered broker. By default its data is moved to the others first."""
    c = await load(db, cluster_id)
    await ready_to_scale(db, c)
    brokers, step = c.definition["brokers"], spread(c)
    if step > 1:
        if brokers <= step:
            raise HTTPException(409, f"{c.name} has one broker in each of its {step} zones. Bring down stops them "
                                     "and releases their machines.")
        if body.skip_drain:
            raise HTTPException(409, f"on a {step}-zone cluster the drain cannot be skipped: every partition has a "
                                     "replica in each zone, and one may have all its replicas on the brokers that go. "
                                     "To see a broker fail, use Fail broker.")
        status = await nothing_held_down(request, c)
        uneven = uneven_removal(status, leaving_pods(brokers, brokers - step))
        if uneven:
            raise HTTPException(409, uneven)
        return op_view(await start(request, c, "remove broker", {"brokers": brokers - step, "skip_drain": False}))
    if brokers <= 1:
        raise HTTPException(409, f"{c.name} has one broker. Bring down stops it and releases its machine.")
    if body.skip_drain and brokers == 2:
        raise HTTPException(409, "with two brokers the drain cannot be skipped: stopping one first leaves the other "
                                 "without the majority it needs to remove it. Remove it with the drain.")
    await nothing_held_down(request, c)
    return op_view(await start(request, c, "remove broker", {"brokers": brokers - 1, "skip_drain": body.skip_drain}))


@router.post("/clusters/{cluster_id}/brokers/fail", status_code=202)
async def fail_broker(cluster_id: int, body: FailBroker, request: Request, db: AsyncSession = Depends(get_db)):
    """Stop one broker and keep it down, for failure testing. Its machine and reservation stay; Restore brings it back."""
    c = await load(db, cluster_id)
    if c.state != "running":
        raise HTTPException(409, f"{c.name} is {c.state}; a broker can only be failed while it is running")
    status = await live_status(request, c)
    broker = next((b for b in status.brokers if b.pod == body.pod), None)
    if broker is None or not broker.ready or not broker.node:
        raise HTTPException(409, f"{body.pod} is not a running broker of {c.name}")
    return op_view(await start(request, c, "fail broker", {"pod": body.pod}))


@router.post("/clusters/{cluster_id}/brokers/restore", status_code=202)
async def restore_brokers(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Bring back every broker failed on purpose."""
    c = await load(db, cluster_id)
    if c.state != "running":
        raise HTTPException(409, f"{c.name} is {c.state}; brokers can only be restored while it is running")
    return op_view(await start(request, c, "restore brokers"))


@router.post("/clusters/{cluster_id}/retry", status_code=202)
async def retry(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    try:
        return op_view(await request.app.state.engine.retry(c.id))
    except Busy as e:
        raise HTTPException(409, f"{c.name} is busy: {e}") from None
    except NothingToRetry as e:
        raise HTTPException(409, str(e)) from None


@router.get("/clusters/{cluster_id}/operations")
async def list_operations(cluster_id: int, db: AsyncSession = Depends(get_db)):
    await load(db, cluster_id)
    ops = (await db.execute(select(Operation).where(Operation.cluster_id == cluster_id)
                            .order_by(Operation.id.desc()))).scalars().all()
    return [op_view(op) for op in ops]


@router.get("/operations/{operation_id}")
async def get_operation(operation_id: int, db: AsyncSession = Depends(get_db)):
    op = await db.get(Operation, operation_id)
    if op is None:
        raise HTTPException(404, f"no operation with id {operation_id}")
    steps = (await db.execute(select(Step).where(Step.operation_id == op.id).order_by(Step.idx))).scalars().all()
    return op_view(op, steps)


async def live_status(request, c):
    defn = ClusterDefinition.stored(c.definition)
    return await request.app.state.engine.kube.status(render.namespace(c.name), c.name, defn.brokers)


@router.get("/clusters/{cluster_id}/status")
async def cluster_status(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    status = await live_status(request, c)
    # A zone is recorded from the moment a reservation may exist there, and cleared when it is released.
    # The reservation bills whether or not its nodes ever came up, so it is reported with or without nodes.
    held = None
    if c.state == "failed" and held_zones(c):
        last = (await db.execute(select(Operation).where(Operation.cluster_id == c.id)
                                 .order_by(Operation.id.desc()))).scalars().first()
        since = (last.finished_at or last.started_at) if last else c.updated_at
        held = {"machines": status.brokers_total, "zones": held_zones(c), "since": since.isoformat()}
    return {**status.as_dict(), "held": held}


@router.get("/clusters/{cluster_id}/connection")
async def connection(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    c = await load(db, cluster_id)
    status = await live_status(request, c)
    grafana = get_settings().grafana_url
    engine = request.app.state.engine
    ns, settings = render.namespace(c.name), engine.settings
    found = await engine.kube.console(ns)
    public = bool(settings.ui_allowed_cidr_list)
    url = f"http://{found['address']}:{render.console_port(c.kafka_nodeport)}" if public and found["address"] else None
    console = {
        "url": url,
        # internal: the install allows no outside address. starting: the load balancer has no address yet.
        "state": "none" if not found["exists"] else "internal" if not public else "ready" if url else "starting",
        "port_forward": f"kubectl -n {ns} port-forward svc/{render.CONSOLE_NAME} 8080:{render.CONSOLE_TARGET_PORT}",
    }
    return {"console": console, "seed_brokers": kube.seed_brokers(status, c.kafka_nodeport), "scrape_targets": kube.scrape_targets(status),
            "grafana_path": render.grafana_dashboard_url(grafana, c.name), "kafka_nodeport": c.kafka_nodeport, "namespace": render.namespace(c.name),
            "zones": held_zones(c)}


@router.get("/clusters/{cluster_id}/resource")
async def resource(cluster_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """The Redpanda resource in use: as applied if the cluster is up, else as it would be applied."""
    c = await load(db, cluster_id)
    defn = ClusterDefinition.stored(c.definition)
    rendered, ignored = render.redpanda_resource(defn, defn.derived(), c.kafka_nodeport)
    k = request.app.state.engine.kube
    applied = await k.get_redpanda(render.namespace(c.name))
    if applied is not None:
        applied = {key: value for key, value in applied.items() if key != "status"}
        applied.get("metadata", {}).pop("managedFields", None)
    return {"applied": applied is not None, "yaml": render.to_yaml(applied or rendered), "ignored_overrides": ignored,
            "chart_version": get_settings().chart_version, "storage_class": render.STORAGE_CLASS, **(await k.versions())}


class RpkCommand(BaseModel):
    command: str


@router.post("/clusters/{cluster_id}/rpk")
async def run_rpk(cluster_id: int, body: RpkCommand, request: Request, db: AsyncSession = Depends(get_db)):
    """Run an rpk command inside one of the cluster's brokers, where rpk is already configured for it."""
    c = await load(db, cluster_id)
    if c.state != "running":
        raise HTTPException(409, f"rpk needs a running cluster; this one is {c.state}")
    try:
        args = shlex.split(body.command)
    except ValueError as e:
        raise HTTPException(422, f"could not read the command: {e}")
    if args and args[0] == "rpk":
        args = args[1:]
    if not args:
        raise HTTPException(422, "type an rpk command, for example: cluster info")
    status = await live_status(request, c)
    broker = next((b.pod for b in status.brokers if b.ready), None)
    if broker is None:
        raise HTTPException(409, "no broker is ready to run the command")
    engine = request.app.state.engine
    code, output = await engine.kube.rpk(render.namespace(c.name), broker, args, engine.settings.rpk_timeout_s)
    return {"command": "rpk " + shlex.join(args), "exit_code": code, "output": output, "broker": broker}
