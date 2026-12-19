"""Operations: a recorded list of steps, one operation at a time per cluster.

Every step is safe to repeat. A failed operation is retried from its first step
that did not finish. Nothing here releases cloud resources on failure.
"""
import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

import database
from models import BUSY_STATES, Cluster, Operation, Step, now
from schemas import ClusterDefinition

logger = logging.getLogger(__name__)


async def write(fn, tries=60, retry_s=1.0):
    """Run fn(db) and commit, trying again while SQLite reports itself locked or busy.

    A write that gives up here strands an operation as "running", so it waits out a busy database.
    """
    for attempt in range(tries):
        try:
            async with database.SessionLocal() as db:
                result = await fn(db)
                await db.commit()
                return result
        except OperationalError:
            if attempt == tries - 1:
                raise
            logger.warning("database busy; write retried (attempt %s)", attempt + 1)
            await asyncio.sleep(retry_s)


class Busy(Exception):
    """The cluster already has an operation running. str() is that operation's kind."""


class NothingToRetry(Exception):
    pass


@dataclass
class StepDef:
    name: str
    run: Callable[["Ctx"], Awaitable[None]]


@dataclass
class Ctx:
    cluster_id: int
    definition: ClusterDefinition
    nodeport: int
    zones: list
    emit: Callable[[str], None]
    kube: object
    terraform: object
    settings: object
    write_retry_s: float = 1.0
    operation_id: int = 0
    params: dict = field(default_factory=dict)
    cloud: object = None

    async def remember(self, **values):
        """Keep values found by a step, for later steps and for a retry."""
        self.params = {**self.params, **values}
        params = dict(self.params)

        async def save(db):
            (await db.get(Operation, self.operation_id)).params = params
        await write(save, retry_s=self.write_retry_s)

    async def save_definition(self, definition):
        """Record a change to what the cluster is, made by the operation itself (its broker count)."""
        self.definition = definition

        async def save(db):
            (await db.get(Cluster, self.cluster_id)).definition = definition.model_dump()
        await write(save, retry_s=self.write_retry_s)

    async def save_zones(self, zones):
        """Record the zones the cluster's machines are in, or may be in; [] once nothing is held there."""
        self.zones = list(zones)

        async def save(db):
            (await db.get(Cluster, self.cluster_id)).zones = list(zones)
        await write(save, retry_s=self.write_retry_s)


class Engine:
    def __init__(self, kube, terraform, settings, flush_s=0.5, write_retry_s=1.0, cloud=None):
        self.kube, self.terraform, self.settings, self.flush_s = kube, terraform, settings, flush_s
        self.cloud = cloud
        self.write_retry_s = write_retry_s
        self._kinds, self._tasks, self.lock = {}, {}, asyncio.Lock()

    def register(self, kind, build, running_state, done_state, failed_state="failed"):
        """build(cluster) -> list[StepDef]. done_state None: the cluster row is removed on success.

        failed_state: what the cluster is when the operation fails. A change to a running cluster leaves it running.
        """
        self._kinds[kind] = (build, running_state, done_state, failed_state)

    async def start(self, cluster_id, kind, params=None):
        build, running_state, done_state, failed_state = self._kinds[kind]
        async with self.lock:
            async with database.SessionLocal() as db:
                cluster = await db.get(Cluster, cluster_id)
                await self._refuse_if_busy(db, cluster)
                steps = build(cluster)
                op = Operation(cluster_id=cluster_id, kind=kind, done_state=done_state or "", params=dict(params or {}))
                db.add(op)
                await db.flush()
                db.add_all([Step(operation_id=op.id, idx=i, name=s.name) for i, s in enumerate(steps)])
                cluster.state = running_state
                await db.commit()
            self._launch(op.id, cluster_id, steps, done_state, failed_state)
            return op

    async def retry(self, cluster_id):
        async with self.lock:
            async with database.SessionLocal() as db:
                cluster = await db.get(Cluster, cluster_id)
                await self._refuse_if_busy(db, cluster)
                op = (await db.execute(select(Operation).where(Operation.cluster_id == cluster_id)
                                       .order_by(Operation.id.desc()))).scalars().first()
                if op is None or op.status != "failed":
                    raise NothingToRetry(f"{cluster.name} has no failed operation to retry")
                build, running_state, done_state, failed_state = self._kinds[op.kind]
                steps = build(cluster)
                for step in (await db.execute(select(Step).where(Step.operation_id == op.id))).scalars():
                    if step.status != "done":
                        step.status = "pending"
                        step.output += "--- retry ---\n"
                op.status, op.error, op.finished_at, op.started_at = "running", None, None, now()
                cluster.state = running_state
                await db.commit()
            self._launch(op.id, cluster_id, steps, done_state, failed_state)
            return op

    async def _refuse_if_busy(self, db, cluster):
        running = (await db.execute(select(Operation).where(
            Operation.cluster_id == cluster.id, Operation.status == "running"))).scalars().first()
        if running is not None:
            raise Busy(running.kind)
        if cluster.state in BUSY_STATES:
            raise Busy(cluster.state)

    async def recover(self):
        """At start-up: anything still marked running was cut off by a restart."""
        async with database.SessionLocal() as db:
            for op in (await db.execute(select(Operation).where(Operation.status == "running"))).scalars():
                op.status, op.error, op.finished_at = "failed", "control plane restarted", now()
                for step in (await db.execute(select(Step).where(
                        Step.operation_id == op.id, Step.status == "running"))).scalars():
                    step.status = "failed"
                    step.output += "control plane restarted\n"
                cluster = await db.get(Cluster, op.cluster_id)
                if cluster is not None:
                    cluster.state = self._kinds[op.kind][3] if op.kind in self._kinds else "failed"
            await db.commit()

    async def wait(self, operation_id):
        task = self._tasks.get(operation_id)
        if task is not None:
            await task

    def _launch(self, op_id, cluster_id, steps, done_state, failed_state="failed"):
        task = asyncio.create_task(self._run(op_id, cluster_id, steps, done_state, failed_state))
        self._tasks[op_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(op_id, None))

    async def _run(self, op_id, cluster_id, steps, done_state, failed_state="failed"):
        try:
            async with database.SessionLocal() as db:
                cluster = await db.get(Cluster, cluster_id)
                op = await db.get(Operation, op_id)
                rows = (await db.execute(select(Step).where(Step.operation_id == op_id).order_by(Step.idx))).scalars().all()
                todo = [(row.id, steps[row.idx]) for row in rows if row.status != "done"]
                ctx = Ctx(cluster_id=cluster_id, definition=ClusterDefinition.stored(cluster.definition),
                          nodeport=cluster.kafka_nodeport, zones=list(cluster.zones or []), emit=lambda line: None,
                          kube=self.kube, terraform=self.terraform, settings=self.settings,
                          write_retry_s=self.write_retry_s, operation_id=op_id, params=dict(op.params or {}),
                          cloud=self.cloud)
            for step_id, step in todo:
                error = await self._run_step(step_id, step, ctx)
                if error is not None:
                    await self._finish(op_id, cluster_id, "failed", failed_state, f"{step.name}: {error}")
                    return
            await self._finish(op_id, cluster_id, "done", done_state, None)
        except Exception as e:   # a bug here must not leave the cluster looking busy for ever
            logger.exception("operation %s crashed", op_id)
            await self._finish(op_id, cluster_id, "failed", failed_state, f"internal error: {e}")

    async def _run_step(self, step_id, step, ctx):
        buffer, stop = [], asyncio.Event()
        ctx.emit = buffer.append

        async def flush():
            if not buffer:
                return
            count = len(buffer)                      # lines leave the buffer only once they are saved
            text = "".join(f"{line}\n" for line in buffer[:count])

            async def append(db):
                (await db.get(Step, step_id)).output += text
            await write(append, retry_s=self.write_retry_s)
            del buffer[:count]

        async def flusher():
            # Stopped by the event, never cancelled: a cancel landing mid-write would drop the lines in hand.
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), self.flush_s)
                except asyncio.TimeoutError:
                    pass
                try:
                    await flush()
                except OperationalError:
                    logger.warning("step output could not be saved yet; it is kept and tried again")

        async def set_status(status):
            async def save(db):
                (await db.get(Step, step_id)).status = status
            await write(save, retry_s=self.write_retry_s)

        await set_status("running")
        ticker = asyncio.create_task(flusher())
        error = None
        try:
            await step.run(ctx)
        except Exception as e:
            error = str(e) or e.__class__.__name__
            buffer.append(f"FAILED: {error}")
        finally:
            stop.set()
            await asyncio.gather(ticker, return_exceptions=True)
        await flush()
        await set_status("failed" if error else "done")
        return error

    async def _finish(self, op_id, cluster_id, status, cluster_state, error):
        async def finish(db):
            op = await db.get(Operation, op_id)
            op.status, op.error, op.finished_at = status, error, now()
            cluster = await db.get(Cluster, cluster_id)
            if status == "done" and cluster_state is None:
                ids = (await db.execute(select(Operation.id).where(Operation.cluster_id == cluster_id))).scalars().all()
                await db.execute(delete(Step).where(Step.operation_id.in_(ids)))
                await db.execute(delete(Operation).where(Operation.cluster_id == cluster_id))
                await db.delete(cluster)
            else:
                cluster.state = cluster_state
        await write(finish, retry_s=self.write_retry_s)
