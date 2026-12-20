import asyncio

import pytest
from sqlalchemy import select

import callers
import database
from config import Settings
from engine import Busy, Engine, NothingToRetry, StepDef
from fakes import FakeKube, FakeTerraform
from models import Cluster, Operation, Step
from tests.conftest import DEFN


@pytest.fixture
async def cid(sessions):
    async with sessions() as db:
        c = Cluster(name="t1", definition=DEFN, kafka_nodeport=31100)
        db.add(c)
        await db.commit()
        return c.id


def make_engine():
    return Engine(FakeKube(), FakeTerraform(), Settings(), flush_s=0.01)


async def rows(op_id):
    async with database.SessionLocal() as db:
        op = await db.get(Operation, op_id)
        steps = (await db.execute(select(Step).where(Step.operation_id == op_id).order_by(Step.idx))).scalars().all()
        cluster = await db.get(Cluster, op.cluster_id)
        return op, steps, cluster


def recorder(log, name, fail=False):
    async def run(ctx):
        log.append(name)
        ctx.emit(f"{name} says hello")
        if fail and fail():
            raise RuntimeError(f"{name} broke")
    return StepDef(name, run)


async def test_steps_run_in_order_and_state_follows(cid):
    engine, log = make_engine(), []
    engine.register("bring up", lambda c: [recorder(log, "one"), recorder(log, "two")], "building", "running")
    op = await engine.start(cid, "bring up")
    await engine.wait(op.id)
    op, steps, cluster = await rows(op.id)
    assert log == ["one", "two"] and [s.status for s in steps] == ["done", "done"]
    assert [s.name for s in steps] == ["one", "two"] and steps[0].output == "one says hello\n"
    assert op.status == "done" and op.finished_at is not None and cluster.state == "running"


async def test_state_is_the_running_state_while_the_operation_runs(cid):
    engine, gate = make_engine(), asyncio.Event()

    async def blocked(ctx):
        ctx.emit("waiting")
        await gate.wait()
    engine.register("bring up", lambda c: [StepDef("blocked", blocked)], "building", "running")
    op = await engine.start(cid, "bring up")
    await asyncio.sleep(0.05)
    op_row, steps, cluster = await rows(op.id)
    assert cluster.state == "building" and steps[0].status == "running"
    assert steps[0].output == "waiting\n"          # recorded while the step is still running
    gate.set()
    await engine.wait(op.id)


async def test_failure_stops_the_operation(cid):
    engine, log = make_engine(), []
    engine.register("bring up", lambda c: [recorder(log, "one"), recorder(log, "two", fail=lambda: True),
                                           recorder(log, "three")], "building", "running")
    op = await engine.start(cid, "bring up")
    await engine.wait(op.id)
    op, steps, cluster = await rows(op.id)
    assert [s.status for s in steps] == ["done", "failed", "pending"] and log == ["one", "two"]
    assert op.status == "failed" and op.error == "two: two broke" and cluster.state == "failed"
    assert "two broke" in steps[1].output


async def test_second_operation_is_refused_while_one_runs(cid):
    engine, gate = make_engine(), asyncio.Event()
    engine.register("bring up", lambda c: [StepDef("blocked", lambda ctx: gate.wait())], "building", "running")
    engine.register("bring down", lambda c: [], "stopping", "defined")
    op = await engine.start(cid, "bring up")
    with pytest.raises(Busy, match="bring up"):
        await engine.start(cid, "bring down")
    gate.set()
    await engine.wait(op.id)


async def test_retry_resumes_from_the_first_incomplete_step(cid):
    engine, log, broken = make_engine(), [], [True]
    engine.register("bring up", lambda c: [recorder(log, "one"), recorder(log, "two", fail=lambda: broken[0]),
                                           recorder(log, "three")], "building", "running")
    op = await engine.start(cid, "bring up")
    await engine.wait(op.id)
    broken[0] = False
    again = await engine.retry(cid)
    await engine.wait(again.id)
    op2, steps, cluster = await rows(again.id)
    assert again.id == op.id and log == ["one", "two", "two", "three"]
    assert [s.status for s in steps] == ["done", "done", "done"]
    assert op2.status == "done" and op2.error is None and cluster.state == "running"
    assert "retry" in steps[1].output


async def test_retry_with_nothing_failed_is_refused(cid):
    with pytest.raises(NothingToRetry):
        await make_engine().retry(cid)


async def test_recover_fails_operations_left_running(cid):
    async with database.SessionLocal() as db:
        op = Operation(cluster_id=cid, kind="bring up", status="running", done_state="running")
        db.add(op)
        await db.flush()
        db.add_all([Step(operation_id=op.id, idx=0, name="one", status="done"),
                    Step(operation_id=op.id, idx=1, name="two", status="running")])
        (await db.get(Cluster, cid)).state = "building"
        await db.commit()
        op_id = op.id
    engine, log = make_engine(), []
    engine.register("bring up", lambda c: [recorder(log, "one"), recorder(log, "two")], "building", "running")
    await engine.recover()
    op, steps, cluster = await rows(op_id)
    assert op.status == "failed" and op.error == "control plane restarted" and cluster.state == "failed"
    assert [s.status for s in steps] == ["done", "failed"]
    # and retry picks it up from the interrupted step
    await engine.wait((await engine.retry(cid)).id)
    op, steps, cluster = await rows(op_id)
    assert log == ["two"] and cluster.state == "running"


async def test_done_state_none_removes_the_cluster_and_its_history(cid):
    engine = make_engine()
    engine.register("delete", lambda c: [], "deleting", None)
    op = await engine.start(cid, "delete")
    await engine.wait(op.id)
    async with database.SessionLocal() as db:
        assert await db.get(Cluster, cid) is None and await db.get(Operation, op.id) is None
        assert (await db.execute(select(Step))).scalars().all() == []


async def test_context_carries_the_definition_and_can_save_the_zones(cid):
    engine, seen = make_engine(), {}

    async def step(ctx):
        seen.update(name=ctx.definition.name, port=ctx.nodeport, kube=ctx.kube, tf=ctx.terraform)
        await ctx.save_zones(["us-central1-f"])
    engine.register("bring up", lambda c: [StepDef("s", step)], "building", "running")
    await engine.wait((await engine.start(cid, "bring up")).id)
    assert seen["name"] == "t1" and seen["port"] == 31100 and seen["kube"] is engine.kube and seen["tf"] is engine.terraform
    async with database.SessionLocal() as db:
        assert (await db.get(Cluster, cid)).zones == ["us-central1-f"]


# --- the database being briefly unavailable (first seen on a real install: "database is locked") ---

class FlakyMaker:
    """Stands in for database.SessionLocal: the next `failures` commits raise as SQLite does when it is locked."""

    def __init__(self, real, failures=0, slow_s=0.0):
        self.real, self.failures, self.slow_s, self.in_commit = real, failures, slow_s, asyncio.Event()

    def __call__(self):
        import sqlite3
        from sqlalchemy.exc import OperationalError
        session, maker = self.real(), self
        commit = session.commit

        async def flaky_commit():
            if maker.failures > 0:
                maker.failures -= 1
                await session.rollback()
                raise OperationalError("COMMIT", {}, sqlite3.OperationalError("database is locked"))
            if maker.slow_s:
                maker.in_commit.set()
                await asyncio.sleep(maker.slow_s)
            await commit()

        session.commit = flaky_commit
        return session


async def test_a_locked_database_does_not_strand_the_operation(cid, sessions):
    engine = Engine(FakeKube(), FakeTerraform(), Settings(), flush_s=0.01, write_retry_s=0.001)

    async def fails(ctx):
        ctx.emit("tried every zone")
        database.SessionLocal.failures = 4          # the database locks as the step ends
        raise RuntimeError("no capacity")

    engine.register("bring up", lambda c: [StepDef("reserve", fails)], "building", "running")
    op = await engine.start(cid, "bring up")
    database.SessionLocal = FlakyMaker(sessions)
    await engine.wait(op.id)
    database.SessionLocal = sessions
    op, steps, cluster = await rows(op.id)
    assert (op.status, cluster.state, steps[0].status) == ("failed", "failed", "failed")
    assert "tried every zone" in steps[0].output and "FAILED: no capacity" in steps[0].output


async def test_output_being_written_as_the_step_ends_is_not_lost(cid, sessions):
    engine = make_engine()
    flaky = FlakyMaker(sessions, slow_s=0.05)

    async def step(ctx):
        database.SessionLocal = flaky
        ctx.emit("line written while the step ends")
        await flaky.in_commit.wait()                # a flush is now mid-commit; the step returns under it

    engine.register("bring up", lambda c: [StepDef("reserve", step)], "building", "running")
    op = await engine.start(cid, "bring up")
    await engine.wait(op.id)
    database.SessionLocal = sessions
    op, steps, _ = await rows(op.id)
    assert op.status == "done"
    assert "line written while the step ends" in steps[0].output


async def test_the_database_file_allows_reads_during_writes(tmp_path, monkeypatch):
    import config
    monkeypatch.setenv("CM_DB_PATH", str(tmp_path / "t.db"))
    config.get_settings.cache_clear() if hasattr(config.get_settings, "cache_clear") else None
    monkeypatch.setattr(database, "SessionLocal", None)
    monkeypatch.setattr(database, "_engine", None)
    await database.init_db()
    try:
        async with database._engine.connect() as conn:
            mode = (await conn.exec_driver_sql("PRAGMA journal_mode")).scalar()
            busy = (await conn.exec_driver_sql("PRAGMA busy_timeout")).scalar()
        assert mode == "wal"
        assert busy >= 30000
    finally:
        await database._engine.dispose()
        config.get_settings.cache_clear() if hasattr(config.get_settings, "cache_clear") else None


async def test_an_operation_carries_parameters_to_its_steps_and_keeps_them_for_a_retry(cid):
    engine, seen, fail = make_engine(), [], [True]

    async def step(ctx):
        seen.append(dict(ctx.params))
        if fail[0]:
            raise RuntimeError("not yet")
    engine.register("add brokers", lambda c: [StepDef("one", step)], "changing", "running")
    op = await engine.start(cid, "add brokers", {"brokers": 5})
    await engine.wait(op.id)
    fail[0] = False
    op = await engine.retry(cid)
    await engine.wait(op.id)
    assert seen == [{"brokers": 5}, {"brokers": 5}]


async def test_a_step_can_remember_a_value_for_later_steps_and_for_a_retry(cid):
    engine, seen, fail = make_engine(), [], [True]

    async def find(ctx):
        await ctx.remember(broker_id=7)

    async def use(ctx):
        seen.append(ctx.params.get("broker_id"))
        if fail[0]:
            raise RuntimeError("not yet")
    engine.register("remove broker", lambda c: [StepDef("find", find), StepDef("use", use)], "changing", "running")
    op = await engine.start(cid, "remove broker", {"skip_drain": False})
    await engine.wait(op.id)
    fail[0] = False
    op = await engine.retry(cid)          # "find" is done and does not run again; what it remembered is still there
    await engine.wait(op.id)
    assert seen == [7, 7]
    op, _, _ = await rows(op.id)
    assert op.params == {"skip_drain": False, "broker_id": 7}


async def test_a_step_can_save_a_changed_definition(cid):
    engine = make_engine()

    async def grow(ctx):
        await ctx.save_definition(ctx.definition.model_copy(update={"brokers": 5}))
        assert ctx.definition.brokers == 5
    engine.register("add brokers", lambda c: [StepDef("grow", grow)], "changing", "running")
    op = await engine.start(cid, "add brokers")
    await engine.wait(op.id)
    _, _, cluster = await rows(op.id)
    assert cluster.definition["brokers"] == 5


async def test_a_kind_can_leave_the_cluster_running_when_it_fails(cid):
    engine = make_engine()

    async def boom(ctx):
        raise RuntimeError("no capacity")
    engine.register("add brokers", lambda c: [StepDef("grow", boom)], "changing", "running", failed_state="running")
    op = await engine.start(cid, "add brokers")
    await engine.wait(op.id)
    op, _, cluster = await rows(op.id)
    assert op.status == "failed" and cluster.state == "running"
    op = await engine.retry(cid)                       # still retryable from "running"
    await engine.wait(op.id)
    assert (await rows(op.id))[2].state == "running"


async def test_recover_uses_the_kinds_failed_state(cid):
    engine, gate = make_engine(), asyncio.Event()

    async def blocked(ctx):
        await gate.wait()
    engine.register("add brokers", lambda c: [StepDef("grow", blocked)], "changing", "running", failed_state="running")
    op = await engine.start(cid, "add brokers")
    await asyncio.sleep(0.05)
    task = engine._tasks[op.id]              # a restart: the task is gone, its rows still say "running"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await engine.recover()
    o, _, cluster = await rows(op.id)
    assert o.status == "failed" and cluster.state == "running"


async def test_an_old_database_gains_the_parameters_column(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE operations (id INTEGER PRIMARY KEY, cluster_id INTEGER, kind VARCHAR(32), status VARCHAR(16), "
                "error TEXT, done_state VARCHAR(16), started_at DATETIME, finished_at DATETIME)")
    con.execute("INSERT INTO operations (id, cluster_id, kind, status, done_state) VALUES (1, 1, 'bring up', 'done', 'running')")
    con.commit(); con.close()
    monkeypatch.setenv("CM_DB_PATH", str(path))
    monkeypatch.setattr(database, "SessionLocal", None)
    await database.init_db()
    try:
        async with database.SessionLocal() as db:
            op = await db.get(Operation, 1)
            assert op.kind == "bring up" and (op.params or {}) == {}
    finally:
        await database._engine.dispose()


async def test_an_old_database_keeps_its_callers_each_with_its_one_range(tmp_path, monkeypatch):
    import sqlite3
    from models import ApiCaller
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE api_callers (name VARCHAR(40) NOT NULL, cidr VARCHAR(18) NOT NULL, added_at DATETIME, "
                "PRIMARY KEY (name), UNIQUE (cidr))")
    con.execute("INSERT INTO api_callers VALUES ('omb nodes', '10.1.0.0/16', '2026-12-01 10:00:00.000000')")
    con.execute("INSERT INTO api_callers VALUES ('omb pods', '10.68.0.0/14', '2026-12-02 10:00:00.000000')")
    con.commit(); con.close()
    monkeypatch.setenv("CM_DB_PATH", str(path))
    monkeypatch.setattr(database, "SessionLocal", None)
    for _ in range(2):                                     # and starting again changes nothing
        await database.init_db()
        try:
            async with database.SessionLocal() as db:
                got = {c.name: ([r.cidr for r in c.ranges], c.added_at.day) for c in await callers.listed(db)}
            assert got == {"omb nodes": (["10.1.0.0/16"], 1), "omb pods": (["10.68.0.0/14"], 2)}
            async with database._engine.connect() as conn:
                cols = {row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(api_callers)")).fetchall()}
            assert "cidr" not in cols
        finally:
            await database._engine.dispose()
            monkeypatch.setattr(database, "SessionLocal", None)
