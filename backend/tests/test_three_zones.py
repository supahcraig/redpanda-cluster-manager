"""Three-zone clusters: every zone or nothing, brokers three at a time, and failing a broker on purpose."""
import pytest

import operations
from fakes import FakeTerraform
from kube import ClusterStatus
from tests.conftest import DEFN
from tests.test_operations import Rig as OpRig
from tests.test_scaling import NS, Rig as ScaleRig

THREE = ["us-central1-a", "us-central1-b", "us-central1-c"]


def applies(tf):
    return [v for kind, _, v in tf.calls if kind == "apply"]


# --- securing capacity ---

async def test_three_zones_granted_records_all_three_and_reserves_evenly(sessions):
    rig = await OpRig(zones=THREE, brokers=6).create()
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert op.status == "done", op.error
    assert c.zones == THREE and applies(rig.tf)[0]["zones"] == THREE and applies(rig.tf)[0]["broker_count"] == 6
    assert rig.tf.reserved_in("t1") == {z: 2 for z in THREE}
    assert "2 x n2d-standard-16 in each zone" in op.steps[0].output


async def test_one_zone_refusing_releases_the_others_and_records_nothing(sessions):
    rig = await OpRig(tf=FakeTerraform(stockout_zones={"us-central1-b"}), zones=THREE, brokers=3).create()
    applied = []
    apply = rig.tf.apply

    async def spy(cluster, variables, emit):
        try:
            return await apply(cluster, variables, emit)
        finally:
            applied.append(rig.tf.reserved_in(cluster))    # what the refused apply left behind
    rig.tf.apply = spy
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert applied == [{"us-central1-a": 1, "us-central1-c": 1}]         # the other two zones were given theirs
    assert op.status == "failed" and c.state == "failed"
    assert "no capacity in us-central1-b" in op.error and "all released" in op.error and "nothing is left" in op.error
    assert [k for k, _, _ in rig.tf.calls] == ["apply", "destroy", "leftovers"]   # never another zone, or fewer
    assert all(v["zones"] == THREE for _, _, v in rig.tf.calls)
    assert c.zones == [] and rig.tf.reserved_in("t1") == {} and rig.tf.held == {}


async def test_a_retry_after_an_interruption_returns_to_the_same_three_zones(sessions):
    rig = await OpRig(zones=THREE, brokers=3).create()
    apply = rig.tf.apply

    async def cut_off(cluster, variables, emit):
        rig.tf.stopping = True
        raise RuntimeError("the control plane is shutting down")
    rig.tf.apply = cut_off
    op = await rig.run("bring up")
    assert op.status == "failed" and (await rig.cluster()).zones == THREE
    rig.tf.stopping, rig.tf.apply = False, apply
    op = await rig.engine.retry(rig.cid)
    await rig.engine.wait(op.id)
    assert (await rig.cluster()).state == "running" and (await rig.cluster()).zones == THREE
    assert [v["zones"] for v in applies(rig.tf)] == [THREE]


async def test_a_failed_release_says_what_may_still_be_billing_and_a_retry_finishes_it(sessions):
    tf = FakeTerraform(stockout_zones={"us-central1-c"}, destroy_fail="Error 503: backend unavailable")
    rig = await OpRig(tf=tf, zones=THREE, brokers=3).create()
    op = await rig.run("bring up")
    c = await rig.cluster()
    assert op.status == "failed" and "us-central1-c" in op.error and "release failed" in op.error
    assert "cm-t1-brokers" in op.error and "billing" in op.error and "Retry finishes the release" in op.error
    assert c.zones == THREE                          # kept, so a retry or bring down finds them
    assert rig.tf.reserved_in("t1") == {"us-central1-a": 1, "us-central1-b": 1}
    tf.destroy_fail, tf.stockout_zones = None, set()
    op = await rig.engine.retry(rig.cid)
    await rig.engine.wait(op.id)
    assert (await rig.cluster()).state == "running"
    # The first attempt's release failed at destroy; the retry finished it, confirmed it, then asked afresh.
    assert [k for k, _, _ in rig.tf.calls] == ["apply", "destroy", "destroy", "leftovers", "apply"]


async def test_something_left_after_a_release_is_reported_and_the_zones_kept(sessions):
    tf = FakeTerraform(stockout_zones={"us-central1-a"}, leave_behind=["google_compute_firewall.clients[0]"])
    rig = await OpRig(tf=tf, zones=THREE, brokers=3).create()
    op = await rig.run("bring up")
    assert "still holds google_compute_firewall.clients[0]" in op.error and "billing" in op.error
    assert (await rig.cluster()).zones == THREE


async def test_bring_down_after_a_failed_release_removes_what_is_left(sessions):
    tf = FakeTerraform(stockout_zones={"us-central1-c"}, destroy_fail="Error 503")
    rig = await OpRig(tf=tf, zones=THREE, brokers=3).create()
    await rig.run("bring up")
    tf.destroy_fail = None
    op = await rig.run("bring down")
    assert op.status == "done" and (await rig.cluster()).zones == [] and rig.tf.reserved_in("t1") == {}
    assert rig.tf.calls[-1][2]["zones"] == THREE


# --- adding, three at a time ---

@pytest.fixture
async def three(sessions):
    return await ScaleRig().up(zones=THREE, brokers=3)


async def test_adding_three_brokers_puts_one_in_each_zone(three):
    op = await three.run("add brokers", {"brokers": 6})
    assert op.status == "done", op.error
    assert three.tf.reserved_in("t1") == {z: 2 for z in THREE} and three.replicas() == 6
    zones = [b.zone for b in (await three.kube.status(NS, "t1", 6)).brokers]
    assert sorted(zones) == sorted(THREE * 2)


async def test_one_zone_refusing_an_add_puts_the_others_back(three):
    three.tf.stockout_zones.add("us-central1-b")
    op = await three.run("add brokers", {"brokers": 6})
    c = await three.cluster()
    assert op.status == "failed" and "no capacity in us-central1-b" in op.error and "put back" in op.error
    assert three.tf.reserved_in("t1") == {z: 1 for z in THREE}       # a and c grew, then were put back
    assert [v["broker_count"] for v in applies(three.tf)][-2:] == [6, 3]
    assert c.state == "running" and c.definition["brokers"] == 3 and three.replicas() == 3


async def test_a_failed_put_back_is_reported_and_finished_by_a_retry(three):
    three.tf.stockout_zones.add("us-central1-b")
    apply, seen = three.tf.apply, []

    async def flaky(cluster, variables, emit):
        seen.append(variables["broker_count"])
        if len(seen) == 2:                           # the put-back
            raise RuntimeError("Error 503")
        return await apply(cluster, variables, emit)
    three.tf.apply = flaky
    op = await three.run("add brokers", {"brokers": 6})
    assert "putting the reservations back failed" in op.error and "bill for the difference" in op.error
    three.tf.stockout_zones.clear()
    op = await three.retry()
    assert op.status == "done", op.error
    assert seen[2:] == [3, 6]                        # the put-back finished, then the add asked again


async def test_an_error_on_the_machines_is_not_put_back(sessions):
    """Shrinking the machines back would let the cloud choose which goes: possibly a running broker's."""
    rig = await ScaleRig().up(zones=THREE, brokers=3)
    rig.tf.fail, rig.tf.fail_address = "Error 400: node pool update", "google_container_node_pool.brokers"
    op = await rig.run("add brokers", {"brokers": 6})
    assert "nothing is put back" in op.error and "Retry finishes the add" in op.error
    assert [v["broker_count"] for v in applies(rig.tf)][-1] == 6


async def test_a_quota_error_on_a_reservation_is_put_back(sessions):
    rig = await ScaleRig().up(zones=THREE, brokers=3)
    rig.tf.fail, rig.tf.fail_address = "Error 403: quota", 'google_compute_reservation.brokers["us-central1-a"]'
    apply = rig.tf.apply

    async def once(cluster, variables, emit):        # the quota limits growing, not shrinking back
        try:
            return await apply(cluster, variables, emit)
        finally:
            rig.tf.fail = None
    rig.tf.apply = once
    op = await rig.run("add brokers", {"brokers": 6})
    assert "quota" in op.error and "put back" in op.error
    assert [v["broker_count"] for v in applies(rig.tf)][-2:] == [6, 3]


# --- removing, three at a time ---

async def test_removing_takes_three_brokers_one_from_each_zone(sessions):
    rig = await ScaleRig().up(zones=THREE, brokers=6)
    going = {b.pod: (b.node, b.zone) for b in (await rig.kube.status(NS, "t1", 6)).brokers[3:]}
    op = await rig.run("remove broker", {"brokers": 3, "skip_drain": False})
    c = await rig.cluster()
    assert op.status == "done", op.error
    assert [s.name for s in op.steps][0] == "Find the brokers"
    assert c.definition["brokers"] == 3 and rig.replicas() == 3
    assert await rig.pods() == ["redpanda-0", "redpanda-1", "redpanda-2"]
    assert sorted(rig.cloud.deleted) == sorted(n for n, _ in going.values())
    assert sorted(rig.cloud.zones) == THREE                   # each machine in its own zone
    assert rig.tf.calls[-1][2]["broker_count"] == 3 and rig.tf.reserved_in("t1") == {z: 1 for z in THREE}
    decommissioned = [c for c in rig.kube.calls if c[:2] == ("admin", "PUT")]
    assert len(decommissioned) == 3 and len(rig.member_ids()) == 3


async def test_removal_is_refused_when_the_brokers_that_would_go_are_not_one_per_zone(sessions):
    rig = await ScaleRig().up(zones=THREE, brokers=6)
    status = rig.kube.statuses[NS]
    status.brokers[3].zone, status.brokers[4].zone = "us-central1-a", "us-central1-a"
    op = await rig.run("remove broker", {"brokers": 3, "skip_drain": False})
    assert op.status == "failed" and "not one in each zone" in op.error and "Nothing was changed" in op.error
    assert "redpanda-3 in us-central1-a" in op.error
    assert rig.replicas() == 6 and rig.cloud.deleted == [] and not [c for c in rig.kube.calls if c[:2] == ("admin", "PUT")]


async def test_a_machine_with_no_known_zone_is_not_deleted_on_a_three_zone_cluster():
    from types import SimpleNamespace

    class Kube:
        async def nodes(self, cluster):
            return ["n5"]

        async def status(self, ns, cluster, total):
            return ClusterStatus(0, 0, 0, 0, [])
    deleted = []

    class Cloud:
        async def delete_node(self, *a, **kw):
            deleted.append(a)
    from schemas import ClusterDefinition
    ctx = SimpleNamespace(definition=ClusterDefinition.stored({**DEFN, "zones": THREE}), kube=Kube(), cloud=Cloud(),
                          settings=None, zones=THREE, emit=lambda line: None,
                          params={"leaving": [{"pod": "redpanda-5", "node": "n5", "zone": None}]})
    with pytest.raises(RuntimeError, match="zone of n5 was not recorded"):
        await operations.delete_machine(ctx)
    assert deleted == []


# --- failing a broker on purpose ---

async def test_failing_a_broker_keeps_it_down_until_restored(sessions):
    rig = await ScaleRig().up(zones=THREE, brokers=3)
    node = (await rig.kube.status(NS, "t1", 3)).brokers[1].node
    op = await rig.run("fail broker", {"pod": "redpanda-1"})
    status = await rig.kube.status(NS, "t1", 3)
    assert op.status == "done", op.error
    assert [s.name for s in op.steps] == ["Hold its machine", "Stop the broker"]
    assert status.held_down == [node] and status.brokers_ready == 2
    assert not next(b for b in status.brokers if b.pod == "redpanda-1").ready
    assert ("cordon", "t1", node, True) in rig.kube.calls and ("delete_pod", NS, "redpanda-1") in rig.kube.calls
    c = await rig.cluster()
    assert c.state == "running" and c.definition["brokers"] == 3 and rig.tf.reserved_in("t1") == {z: 1 for z in THREE}
    op = await rig.run("restore brokers")
    status = await rig.kube.status(NS, "t1", 3)
    assert op.status == "done", op.error
    assert status.held_down == [] and status.brokers_ready == 3
    assert ("cordon", "t1", node, False) in rig.kube.calls


# --- the API ---

THREE_DEFN = {**DEFN, "zones": THREE, "brokers": 3}


async def up(client, defn):
    cid = (await client.post("/api/clusters", json=defn)).json()["id"]
    r = await client.post(f"/api/clusters/{cid}/up")
    await client.app.state.engine.wait(r.json()["id"])
    return cid


async def test_three_zones_on_an_install_with_three_are_accepted(client):
    r = await client.post("/api/clusters", json=THREE_DEFN)
    assert r.status_code == 201, r.text


async def test_three_zones_on_an_install_with_two_are_refused_with_the_reason(client, monkeypatch):
    monkeypatch.setenv("CM_ZONES", "us-central1-a,us-central1-b")
    r = await client.post("/api/clusters", json={**THREE_DEFN, "zones": ["us-central1-a", "us-central1-b", "us-central1-c"]})
    assert r.status_code == 422 and "us-central1-c is not one of this install's zones" in r.json()["detail"]
    meta = (await client.get("/api/meta")).json()["three_zones"]
    assert "this install has 2 zones" in meta["reason"]


async def test_meta_says_three_zones_can_be_made(client):
    meta = (await client.get("/api/meta")).json()
    assert meta["three_zones"] == {"reason": None} and meta["zone_problems"] == {}


async def test_three_zones_may_be_any_three_of_an_install_with_more(client, monkeypatch):
    monkeypatch.setenv("CM_ZONES", "us-central1-a,us-central1-b,us-central1-c,us-central1-f")
    r = await client.post("/api/clusters", json={**THREE_DEFN, "zones": ["us-central1-f", "us-central1-b", "us-central1-c"]})
    assert r.status_code == 201, r.text
    r = await client.post("/api/clusters", json={**THREE_DEFN, "name": "t2", "zones": ["us-central1-a", "us-central1-b", "us-central1-d"]})
    assert r.status_code == 422 and "us-central1-d is not one of this install's zones" in r.json()["detail"]


async def test_two_zones_are_refused_by_the_api(client):
    r = await client.post("/api/clusters", json={**DEFN, "zones": THREE[:2]})
    assert r.status_code == 422 and "exactly one zone, or exactly three" in r.text


async def test_zones_and_zone_for_a_one_zone_cluster(client):
    cid = await up(client, DEFN)
    listed = next(c for c in (await client.get("/api/clusters")).json() if c["id"] == cid)
    assert listed["zones"] == ["us-central1-c"] and listed["zone"] == "us-central1-c"
    assert (await client.get(f"/api/clusters/{cid}/connection")).json()["zones"] == ["us-central1-c"]


async def test_zones_and_zone_for_a_three_zone_cluster(client):
    r = await client.post("/api/clusters", json=THREE_DEFN)
    assert r.json()["zones"] == [] and r.json()["zone"] is None        # holds nothing yet
    cid = r.json()["id"]
    r = await client.post(f"/api/clusters/{cid}/up")
    await client.app.state.engine.wait(r.json()["id"])
    listed = (await client.get("/api/clusters")).json()[0]
    assert listed["zones"] == THREE and listed["zone"] is None
    assert (await client.get(f"/api/clusters/{cid}/connection")).json()["zones"] == THREE


async def test_a_three_zone_cluster_adds_and_removes_in_threes(client):
    cid = await up(client, THREE_DEFN)
    r = await client.post(f"/api/clusters/{cid}/brokers/add", json={"count": 1})
    assert r.status_code == 422 and "3 at a time" in r.json()["detail"]
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert r.status_code == 409 and "one broker in each of its 3 zones" in r.json()["detail"]
    r = await client.post(f"/api/clusters/{cid}/brokers/add", json={"count": 3})
    assert r.status_code == 202, r.text
    await client.app.state.engine.wait(r.json()["id"])
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={"skip_drain": True})
    assert r.status_code == 409 and "drain cannot be skipped" in r.json()["detail"]
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert r.status_code == 202, r.text
    op = r.json()
    await client.app.state.engine.wait(op["id"])
    assert (await client.get(f"/api/clusters/{cid}")).json()["definition"]["brokers"] == 3


async def test_fail_and_restore_through_the_api(client):
    cid = await up(client, THREE_DEFN)
    r = await client.post(f"/api/clusters/{cid}/brokers/fail", json={"pod": "redpanda-2"})
    assert r.status_code == 202, r.text
    await client.app.state.engine.wait(r.json()["id"])
    st = (await client.get(f"/api/clusters/{cid}/status")).json()
    assert len(st["held_down"]) == 1 and st["brokers_ready"] == 2
    r = await client.post(f"/api/clusters/{cid}/brokers/add", json={"count": 3})
    assert r.status_code == 409 and "Restore brokers first" in r.json()["detail"]
    r = await client.post(f"/api/clusters/{cid}/brokers/fail", json={"pod": "redpanda-2"})
    assert r.status_code == 409 and "not a running broker" in r.json()["detail"]
    r = await client.post(f"/api/clusters/{cid}/brokers/restore")
    assert r.status_code == 202, r.text
    await client.app.state.engine.wait(r.json()["id"])
    st = (await client.get(f"/api/clusters/{cid}/status")).json()
    assert st["held_down"] == [] and st["brokers_ready"] == 3
