import pytest
from sqlalchemy import select

import database
from config import Settings
from fakes import FakeKube, FakeTerraform
from kube import ClusterStatus
from models import Cluster, Operation, Step
from operations import build_engine
from tests.conftest import DEFN

FAST = dict(poll_s=0, broker_timeout_s=0.2, pending_grace_s=0, node_timeout_s=0.2, volume_timeout_s=0.1,
            zones="us-central1-a,us-central1-b,us-central1-c", project_id="p", region="us-central1",
            vpc_id="vpc", host_cluster="host", host_cluster_location="us-central1-a", node_service_account="nodes@p")


class Rig:
    def __init__(self, tf=None, auto_ready=True, **defn):
        self.kube, self.tf = FakeKube(), tf or FakeTerraform()
        self.engine = build_engine(self.kube, self.tf, Settings(**FAST), flush_s=0.01)
        self.defn = {**DEFN, **defn}
        if auto_ready:   # nodes join once Terraform has made them; brokers come up once the resource is applied
            tf_apply, kube_apply = self.tf.apply, self.kube.apply_redpanda
            name, brokers = self.defn["name"], self.defn["brokers"]

            async def apply_and_join(cluster, variables, emit):
                out = await tf_apply(cluster, variables, emit)
                self.kube.set_status(f"cm-{name}", ClusterStatus(brokers, 0, brokers, 0, []))
                return out

            async def apply_and_ready(ns, body):
                await kube_apply(ns, body)
                self.kube.ready(ns, name, brokers)
            self.tf.apply, self.kube.apply_redpanda = apply_and_join, apply_and_ready

    async def create(self):
        async with database.SessionLocal() as db:
            c = Cluster(name=self.defn["name"], definition=self.defn, kafka_nodeport=31100)
            db.add(c)
            await db.commit()
            self.cid = c.id
        return self

    async def run(self, kind):
        op = await self.engine.start(self.cid, kind)
        await self.engine.wait(op.id)
        return await self.op(op.id)

    async def op(self, op_id):
        async with database.SessionLocal() as db:
            op = await db.get(Operation, op_id)
            if op is not None:
                op.steps = (await db.execute(select(Step).where(Step.operation_id == op_id).order_by(Step.idx))).scalars().all()
            return op

    async def cluster(self):
        async with database.SessionLocal() as db:
            return await db.get(Cluster, self.cid)


@pytest.fixture
def sessions_ready(sessions):
    return sessions


async def test_bring_up_happy_path(sessions_ready):
    rig = await Rig().create()
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert op.status == "done", op.error
    assert [s.name for s in op.steps] == ["Reserve capacity and create nodes", "Wait for nodes", "Create namespace",
                                          "Apply Redpanda resource", "Wait for brokers", "Start Console"]
    assert c.state == "running" and c.zones == ["us-central1-c"]
    assert rig.tf.held == {"t1": {"reservation", "node_pool", "firewall"}}
    applied = rig.kube.resources["cm-t1"]
    assert applied["spec"]["clusterSpec"]["statefulset"]["replicas"] == 3 and "cm-t1" in rig.kube.namespaces


async def test_terraform_gets_the_definition(sessions_ready):
    rig = await Rig().create()
    await rig.run("bring up")
    _, cluster, variables = rig.tf.calls[0]
    assert cluster == "t1" and variables == {
        "project_id": "p", "region": "us-central1", "zones": ["us-central1-c"], "vpc_id": "vpc", "host_cluster": "host",
        "host_cluster_location": "us-central1-a", "node_service_account": "nodes@p", "cluster_name": "t1", "machine_type": "n2d-standard-16",
        "broker_count": 3, "local_ssd_count": 4, "kafka_nodeport": 31100, "client_cidrs": ["10.1.0.0/16"]}


async def test_named_zone_stockout_fails_fast_and_holds_nothing(sessions_ready):
    rig = await Rig(tf=FakeTerraform(stockout_zones={"us-central1-c"})).create()
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert c.state == "failed" and "us-central1-c" in op.error and "no capacity" in op.error
    assert rig.tf.held == {} and len(rig.tf.calls) == 1 and c.zones == []
    assert [s.status for s in op.steps] == ["failed", "pending", "pending", "pending", "pending", "pending"]


async def test_any_zone_uses_the_first_with_capacity(sessions_ready):
    rig = await Rig(tf=FakeTerraform(stockout_zones={"us-central1-a", "us-central1-b"}), zones=["any"]).create()
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert op.status == "done" and c.zones == ["us-central1-c"]
    # "Any zone" still tries one zone at a time, each as a one-zone list.
    assert [v["zones"] for _, _, v in rig.tf.calls] == [["us-central1-a"], ["us-central1-b"], ["us-central1-c"]]
    out = op.steps[0].output
    assert "us-central1-a: no capacity" in out and "us-central1-b: no capacity" in out and "us-central1-c: capacity secured" in out


async def test_any_zone_all_stocked_out_reports_each_zone_and_holds_nothing(sessions_ready):
    zones = {"us-central1-a", "us-central1-b", "us-central1-c"}
    rig = await Rig(tf=FakeTerraform(stockout_zones=zones), zones=["any"]).create()
    op = await rig.run("bring up")
    assert (await rig.cluster()).state == "failed" and rig.tf.held == {}
    assert all(z in op.error for z in zones) and "no zone" in op.error


async def test_a_retry_of_any_zone_stays_in_the_zone_already_secured(sessions_ready):
    rig = await Rig(auto_ready=False, zones=["any"]).create()
    await rig.run("bring up")                       # nodes never become ready -> failed, zone a secured
    assert (await rig.cluster()).zones == ["us-central1-a"]
    rig.kube.ready("cm-t1", "t1", 3)
    op = await rig.engine.retry(rig.cid)
    await rig.engine.wait(op.id)
    assert (await rig.cluster()).state == "running"
    assert all(v["zones"] == ["us-central1-a"] for _, _, v in rig.tf.calls)


async def test_other_terraform_errors_are_not_treated_as_stockouts_but_are_released(sessions_ready):
    """Any zone does not go on to the next zone after an error that is not a refusal. What the attempt made is
    released, and confirmed gone, so the failure leaves nothing billing."""
    rig = await Rig(tf=FakeTerraform(fail="Error 403: permission denied"), zones=["any"]).create()
    op = await rig.run("bring up")
    assert "permission denied" in op.error and "released" in op.error and "nothing is left" in op.error
    assert [k for k, _, _ in rig.tf.calls] == ["apply", "destroy", "leftovers"]
    assert all(v["zones"] == ["us-central1-a"] for _, _, v in rig.tf.calls)
    assert (await rig.cluster()).zones == [] and rig.tf.held == {}


async def test_failure_after_nodes_exist_keeps_the_reservation(sessions_ready):
    rig = await Rig(auto_ready=False).create()
    rig.kube.set_status("cm-t1", ClusterStatus(3, 0, 3, 0, []))    # nodes up, brokers never ready
    op = await rig.run("bring up")
    assert (await rig.cluster()).state == "failed" and "0 of 3 brokers ready" in op.error
    assert "reservation" in rig.tf.held["t1"]
    assert [x.status for x in op.steps if x.name == "Wait for brokers"] == ["failed"]


async def test_pending_claim_fails_within_the_grace_period_with_the_cause(sessions_ready):
    rig = await Rig(auto_ready=False).create()
    rig.kube.set_status("cm-t1", ClusterStatus(3, 0, 3, 3, []))
    op = await rig.run("bring up")
    assert "volume claim" in op.error and "Pending" in op.error


async def test_bring_down_waits_for_volumes_and_forces_what_is_left(sessions_ready):
    rig = await Rig().create()
    await rig.run("bring up")
    rig.kube.volumes = 2                            # the storage driver never removes them
    op = await rig.run("bring down")
    assert op.status == "done" and ("delete_volumes", "cm-t1") in rig.kube.calls
    assert "2 volumes" in op.steps[1].output


async def test_nodes_that_never_join_fail_the_wait_for_nodes_step(sessions_ready):
    rig = await Rig(auto_ready=False).create()
    op = await rig.run("bring up")
    assert op.steps[1].status == "failed" and "0 of 3 nodes ready" in op.error


async def test_bring_down_from_running_returns_to_defined_and_keeps_the_definition(sessions_ready):
    rig = await Rig().create()
    await rig.run("bring up")
    op = await rig.run("bring down")
    c = await rig.cluster()
    assert [s.name for s in op.steps] == ["Delete Redpanda resource", "Delete volume claims", "Destroy nodes and reservation"]
    assert op.status == "done" and c.state == "defined" and c.definition["name"] == "t1" and c.zones == []
    assert rig.tf.held == {} and "cm-t1" not in rig.kube.resources


async def test_bring_down_on_a_half_built_cluster_succeeds(sessions_ready):
    rig = await Rig().create()                      # never brought up: no namespace, no state
    op = await rig.run("bring down")
    assert op.status == "done" and (await rig.cluster()).state == "defined"


async def test_bring_down_destroys_in_the_zone_that_was_secured(sessions_ready):
    rig = await Rig(tf=FakeTerraform(stockout_zones={"us-central1-a"}), zones=["any"]).create()
    await rig.run("bring up")
    await rig.run("bring down")
    assert rig.tf.calls[-1][0] == "destroy" and rig.tf.calls[-1][2]["zones"] == ["us-central1-b"]


async def test_delete_removes_everything(sessions_ready):
    rig = await Rig().create()
    await rig.run("bring up")
    await rig.run("delete")
    assert await rig.cluster() is None and rig.tf.held == {} and "cm-t1" not in rig.kube.namespaces
    assert rig.tf.calls[-1][0] == "forget"


# ---- found in the final review ----

async def test_the_zone_is_recorded_before_terraform_runs(sessions_ready):
    """A restart in the middle of apply must not let a retry move zone: the reservation may already exist."""
    rig = await Rig(tf=FakeTerraform(stockout_zones={"us-central1-a"}), zones=["any"]).create()
    seen = []
    apply = rig.tf.apply

    async def spy(cluster, variables, emit):
        seen.append((variables["zones"], (await rig.cluster()).zones))
        return await apply(cluster, variables, emit)
    rig.tf.apply = spy
    await rig.run("bring up")
    assert seen == [(["us-central1-a"], ["us-central1-a"]), (["us-central1-b"], ["us-central1-b"])]
    assert (await rig.cluster()).zones == ["us-central1-b"]


async def test_a_stockout_clears_the_recorded_zone(sessions_ready):
    rig = await Rig(tf=FakeTerraform(stockout_zones={"us-central1-c"})).create()
    await rig.run("bring up")
    assert (await rig.cluster()).zones == []


async def test_an_unexpected_error_in_apply_is_released_too(sessions_ready):
    rig = await Rig(zones=["any"]).create()

    async def boom(cluster, variables, emit):
        raise ValueError("not a terraform error")
    rig.tf.apply = boom
    op = await rig.run("bring up")
    assert "not a terraform error" in op.error and "released" in op.error
    assert (await rig.cluster()).zones == []


async def test_a_control_plane_shutdown_mid_apply_keeps_the_zone_for_a_retry(sessions_ready):
    """Cut off, not refused: nothing is released, and a retry returns to the same zone."""
    rig = await Rig(zones=["any"]).create()
    apply = rig.tf.apply

    async def cut_off(cluster, variables, emit):
        rig.tf.stopping = True
        raise RuntimeError("the control plane is shutting down")
    rig.tf.apply = cut_off
    op = await rig.run("bring up")
    assert op.status == "failed" and (await rig.cluster()).zones == ["us-central1-a"]
    assert not any(k == "destroy" for k, _, _ in rig.tf.calls)
    rig.tf.stopping, rig.tf.apply = False, apply
    op = await rig.engine.retry(rig.cid)
    await rig.engine.wait(op.id)
    assert (await rig.cluster()).state == "running"
    assert [v["zones"] for k, _, v in rig.tf.calls if k == "apply"] == [["us-central1-a"]]


# --- Console ---

async def test_bring_up_starts_a_console_last(sessions_ready):
    rig = await Rig().create()
    op = await rig.run("bring up")
    assert op.status == "done", op.error
    assert op.steps[-1].name == "Start Console" and op.steps[-1].status == "done"
    assert "cm-t1" in rig.kube.consoles
    assert rig.kube.consoles["cm-t1"]["service"] is None      # no allowed ranges configured: nothing public


async def test_console_is_public_only_to_the_installs_allowed_ranges(sessions_ready):
    rig = Rig()
    rig.engine.settings.ui_address, rig.engine.settings.ui_allowed_cidrs = "198.51.100.9", "203.0.113.7/32, 203.0.113.8/32"
    await rig.create()
    await rig.run("bring up")
    spec = rig.kube.consoles["cm-t1"]["service"]["spec"]
    assert spec["loadBalancerSourceRanges"] == ["203.0.113.7/32", "203.0.113.8/32"] and spec["ports"][0]["port"] == 9000


async def test_a_console_that_cannot_start_does_not_fail_a_working_cluster(sessions_ready):
    rig = await Rig().create()

    async def broken(ns, console, service):
        raise RuntimeError("consoles.cluster.redpanda.com is forbidden")
    rig.kube.apply_console = broken
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert op.status == "done" and c.state == "running"
    assert "Console could not be started" in op.steps[-1].output and "forbidden" in op.steps[-1].output


async def test_bring_down_removes_the_console(sessions_ready):
    rig = await Rig().create()
    await rig.run("bring up")
    await rig.run("bring down")
    assert "cm-t1" not in rig.kube.consoles
