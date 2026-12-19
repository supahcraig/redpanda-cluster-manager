"""Adding and removing brokers on a running cluster, against the stand-ins the local run uses."""
import pytest
from sqlalchemy import select

import database
from config import Settings
from fakes import FakeCloud, FakeKube, FakeTerraform
from models import Cluster, Operation, Step
from operations import build_engine
from tests.conftest import DEFN
from tests.test_operations import FAST

NS = "cm-t1"


class Rig:
    def __init__(self, **settings):
        self.tf, self.kube = FakeTerraform(), FakeKube(auto=True)
        self.kube.terraform, self.tf.kube = self.tf, self.kube
        self.cloud = FakeCloud(self.kube)
        self.engine = build_engine(self.kube, self.tf, Settings(**{**FAST, "drain_stall_s": 0.2, **settings}),
                                   flush_s=0.01, cloud=self.cloud)

    async def up(self, **defn):
        async with database.SessionLocal() as db:
            c = Cluster(name="t1", definition={**DEFN, **defn}, kafka_nodeport=31100)
            db.add(c)
            await db.commit()
            self.cid = c.id
        op = await self.run("bring up")
        assert op.status == "done", op.error
        self.kube.calls.clear()
        return self

    async def run(self, kind, params=None):
        op = await self.engine.start(self.cid, kind, params)
        return await self.finish(op)

    async def retry(self):
        return await self.finish(await self.engine.retry(self.cid))

    async def finish(self, op):
        await self.engine.wait(op.id)
        async with database.SessionLocal() as db:
            op = await db.get(Operation, op.id)
            op.steps = (await db.execute(select(Step).where(Step.operation_id == op.id).order_by(Step.idx))).scalars().all()
            return op

    async def cluster(self):
        async with database.SessionLocal() as db:
            return await db.get(Cluster, self.cid)

    def replicas(self):
        return self.kube.resources[NS]["spec"]["clusterSpec"]["statefulset"]["replicas"]

    async def pods(self):
        return [b.pod for b in (await self.kube.status(NS, "t1", 0)).brokers]

    def member_ids(self):
        return sorted(m["node_id"] for m in self.kube._members(NS).values())

    def did(self, what):
        """Position of the first recorded call that starts with `what`, or None."""
        return next((i for i, call in enumerate(self.kube.calls) if call[:len(what)] == what), None)


@pytest.fixture
async def rig(sessions):
    return await Rig().up()


# --- adding ---

async def test_adding_brokers_grows_the_machines_then_the_cluster(rig):
    op = await rig.run("add brokers", {"brokers": 5})
    c = await rig.cluster()
    assert op.status == "done", op.error
    assert [s.name for s in op.steps] == ["Reserve capacity and add nodes", "Wait for nodes",
                                          "Apply Redpanda resource", "Wait for brokers"]
    assert c.state == "running" and c.definition["brokers"] == 5 and rig.replicas() == 5
    kind, _, variables = rig.tf.calls[-1]
    assert kind == "apply" and variables["broker_count"] == 5 and variables["zones"] == c.zones
    assert len(await rig.pods()) == 5


async def test_adding_brokers_with_no_capacity_changes_nothing_and_the_cluster_keeps_running(rig):
    rig.tf.stockout_zones.add("us-central1-c")
    op = await rig.run("add brokers", {"brokers": 5})
    c = await rig.cluster()
    assert op.status == "failed" and "no capacity" in op.error and "us-central1-c" in op.error
    assert c.state == "running" and c.definition["brokers"] == 3 and rig.replicas() == 3
    assert c.zones == ["us-central1-c"]                   # the zone the cluster runs in is never given up


async def test_a_failed_add_can_be_retried(rig):
    rig.tf.stockout_zones.add("us-central1-c")
    await rig.run("add brokers", {"brokers": 4})
    rig.tf.stockout_zones.clear()
    op = await rig.retry()
    assert op.status == "done" and (await rig.cluster()).definition["brokers"] == 4 and rig.replicas() == 4


# --- removing, the default: drain first ---

async def test_removing_a_broker_drains_it_before_it_is_stopped(rig):
    node = (await rig.kube.status(NS, "t1", 3)).brokers[2].node
    removed_id = rig.kube.member_of(NS, "redpanda-2")
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": False})
    c = await rig.cluster()
    assert op.status == "done", op.error
    assert [s.name for s in op.steps] == ["Find the broker", "Drain the broker", "Stop the broker", "Discard its data",
                                          "Delete its volume", "Delete its machine", "Shrink the reservation"]
    assert c.state == "running" and c.definition["brokers"] == 2 and rig.replicas() == 2
    assert await rig.pods() == ["redpanda-0", "redpanda-1"]
    assert removed_id not in rig.member_ids() and len(rig.member_ids()) == 2
    drained, stopped = rig.did(("admin", "PUT", f"/v1/brokers/{removed_id}/decommission")), rig.did(("apply_redpanda",))
    assert drained is not None and drained < stopped       # the highest-numbered broker, by its real ID, before the stop
    assert rig.did(("rpk",)) is None                       # nothing is forced on the default path
    assert ("delete_claim", NS, "redpanda-2") in rig.kube.calls
    assert rig.cloud.deleted == [node] and node not in await rig.kube.nodes("t1")
    assert rig.tf.calls[-1][2]["broker_count"] == 2


async def test_the_machine_is_deleted_in_the_zone_of_its_own_node(rig):
    """With brokers over several zones the cluster has no single zone; the machine's is read from its node."""
    status = rig.kube.statuses[NS]
    status.brokers[2].zone = "us-central1-b"           # as the node's topology label would say
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": False})
    assert op.status == "done", op.error
    assert rig.cloud.zones == ["us-central1-b"]
    assert (await rig.cluster()).zones == ["us-central1-c"]


async def test_removing_works_with_one_broker_left_and_replication_factor_one(sessions):
    rig = await Rig().up(brokers=2, cluster_properties={"default_topic_replications": 1})
    op = await rig.run("remove broker", {"brokers": 1, "skip_drain": False})
    assert op.status == "done", op.error
    assert await rig.pods() == ["redpanda-0"] and (await rig.cluster()).definition["brokers"] == 1


async def test_a_drain_that_makes_no_progress_fails_and_leaves_the_broker_running(rig):
    rig.kube.drain_stuck = True
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": False})
    c = await rig.cluster()
    assert op.status == "failed" and "no progress" in op.error and "Remove without draining" in op.error
    assert c.state == "running" and c.definition["brokers"] == 3 and rig.replicas() == 3
    assert len(await rig.pods()) == 3 and rig.cloud.deleted == [] and rig.did(("delete_claim",)) is None


async def test_a_retry_after_a_late_failure_does_not_drain_again(rig):
    rig.cloud.fail = "Error 403: compute.instanceGroupManagers.update"
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": False})
    c = await rig.cluster()
    assert op.status == "failed" and "403" in op.error
    assert c.state == "running" and c.definition["brokers"] == 2           # the broker is gone; only clean-up is left
    rig.cloud.fail, before = None, len(rig.kube.calls)
    op = await rig.retry()
    assert op.status == "done", op.error
    assert not [call for call in rig.kube.calls[before:] if call[:2] == ("admin", "PUT")]
    assert len(rig.cloud.deleted) == 2 and rig.tf.calls[-1][2]["broker_count"] == 2


async def test_the_machine_of_a_live_broker_is_never_deleted(rig):
    live = (await rig.kube.status(NS, "t1", 3)).brokers[0].node
    (await rig.kube.status(NS, "t1", 3)).brokers[2].node = live      # as if redpanda-2 were on redpanda-0's machine
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": False})
    assert op.status == "failed" and "still runs a broker" in op.error and rig.cloud.deleted == []


# --- removing without draining ---

async def test_removing_without_draining_stops_the_broker_first_then_discards_its_data(rig):
    removed_id = rig.kube.member_of(NS, "redpanda-2")
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": True})
    c = await rig.cluster()
    assert op.status == "done", op.error
    stopped = rig.did(("apply_redpanda",))
    asked = rig.did(("admin", "PUT", f"/v1/brokers/{removed_id}/decommission"))
    assert stopped < asked                                 # no drain: the broker is stopped before anything else
    recover = [call for call in rig.kube.calls if call[0] == "rpk"]
    assert len(recover) == 1 and recover[0][2] != "redpanda-2"
    assert recover[0][3] == ["cluster", "partitions", "unsafe-recover", "--from-nodes", str(removed_id), "--no-confirm"]
    assert removed_id not in rig.member_ids() and c.definition["brokers"] == 2 and c.state == "running"
    assert len(rig.cloud.deleted) == 1 and rig.tf.calls[-1][2]["broker_count"] == 2
    skipped = next(s for s in op.steps if s.name == "Drain the broker")
    assert skipped.status == "done" and "Skipped" in skipped.output


async def test_a_stuck_drain_can_be_finished_by_removing_without_draining(rig):
    rig.kube.drain_stuck = True
    assert (await rig.run("remove broker", {"brokers": 2, "skip_drain": False})).status == "failed"
    op = await rig.run("remove broker", {"brokers": 2, "skip_drain": True})
    assert op.status == "done", op.error
    assert await rig.pods() == ["redpanda-0", "redpanda-1"] and len(rig.member_ids()) == 2


async def test_brokers_can_be_added_again_after_a_removal(rig):
    assert (await rig.run("remove broker", {"brokers": 2, "skip_drain": False})).status == "done"
    op = await rig.run("add brokers", {"brokers": 4})
    assert op.status == "done", op.error
    assert len(await rig.pods()) == 4 and len(set(await rig.kube.nodes("t1"))) == 4 and len(rig.member_ids()) == 4


async def test_the_pool_is_never_shrunk_while_it_has_more_machines_than_brokers(rig):
    """Terraform lowering the node count lets GKE pick the machine to delete, which could be a live broker's."""
    import operations
    from types import SimpleNamespace
    from schemas import ClusterDefinition

    class Nodes:
        async def nodes(self, cluster):
            return ["n0", "n1", "n2"]
    ctx = SimpleNamespace(definition=ClusterDefinition(**{**DEFN, "brokers": 2}), kube=Nodes(), terraform=rig.tf,
                          settings=rig.engine.settings, zones=["us-central1-c"], nodeport=31100, emit=lambda line: None, params={})
    before = len(rig.tf.calls)
    with pytest.raises(RuntimeError, match="3 machines.*2 brokers"):
        await operations.shrink_reservation(ctx)
    assert len(rig.tf.calls) == before


async def test_a_removal_that_never_learned_its_machine_deletes_nothing(rig):
    import operations
    from types import SimpleNamespace
    ctx = SimpleNamespace(definition=None, params={"leaving": [{"pod": "redpanda-2", "node": None}]}, cloud=rig.cloud,
                          emit=lambda line: None)
    with pytest.raises(RuntimeError, match="machine"):
        await operations.delete_machine(ctx)
    assert rig.cloud.deleted == []
