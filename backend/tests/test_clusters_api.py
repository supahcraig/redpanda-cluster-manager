from sqlalchemy import update

import database
from models import Cluster
from tests.conftest import DEFN


async def force_state(cid, state):
    async with database.SessionLocal() as db:
        await db.execute(update(Cluster).where(Cluster.id == cid).values(state=state))
        await db.commit()


async def test_create_returns_definition_derived_values_and_port(client):
    r = await client.post("/api/clusters", json=DEFN)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["state"] == "defined" and body["kafka_nodeport"] == 31100 and body["zone"] is None
    assert body["derived"] == {"vcpus": 16, "cores": 14, "memory_gi": 48, "raw_gb": 1500, "pvc_gi": 1470}
    assert body["definition"]["name"] == "t1" and body["definition"]["zones"] == ["us-central1-c"]


async def test_list_and_get(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    assert [c["name"] for c in (await client.get("/api/clusters")).json()] == ["t1"]
    assert (await client.get(f"/api/clusters/{cid}")).json()["name"] == "t1"
    assert (await client.get("/api/clusters/999")).status_code == 404


async def test_duplicate_name_is_409(client):
    await client.post("/api/clusters", json=DEFN)
    r = await client.post("/api/clusters", json=DEFN)
    assert r.status_code == 409 and "t1" in r.json()["detail"]


async def test_invalid_shape_is_422_with_the_reason(client):
    r = await client.post("/api/clusters", json={**DEFN, "disks": 6})
    assert r.status_code == 422 and "1, 2, 4, 8, 16, 24" in r.text


async def test_second_cluster_gets_the_next_port(client):
    await client.post("/api/clusters", json=DEFN)
    r = await client.post("/api/clusters", json={**DEFN, "name": "t2"})
    assert r.json()["kafka_nodeport"] == 31101


async def test_port_is_free_again_after_delete(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    assert (await client.delete(f"/api/clusters/{cid}")).status_code == 204
    r = await client.post("/api/clusters", json={**DEFN, "name": "t2"})
    assert r.json()["kafka_nodeport"] == 31100


async def test_put_changes_a_defined_cluster(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    r = await client.put(f"/api/clusters/{cid}", json={**DEFN, "brokers": 5, "disks": 2})
    assert r.status_code == 200 and r.json()["definition"]["brokers"] == 5
    assert r.json()["derived"]["pvc_gi"] == 735 and r.json()["kafka_nodeport"] == 31100


async def test_put_cannot_rename(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    r = await client.put(f"/api/clusters/{cid}", json={**DEFN, "name": "other"})
    assert r.status_code == 422 and "renamed" in r.json()["detail"]


async def test_delete_of_a_defined_cluster_with_history_removes_it(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/down")
    await client.app.state.engine.wait(r.json()["id"])
    assert (await client.delete(f"/api/clusters/{cid}")).status_code == 204
    r = await client.post("/api/clusters", json=DEFN)            # the name and the port are free again
    assert r.status_code == 201 and r.json()["kafka_nodeport"] == 31100


async def test_put_refused_unless_defined(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    await force_state(cid, "running")
    r = await client.put(f"/api/clusters/{cid}", json={**DEFN, "brokers": 5})
    assert r.status_code == 409 and "running" in r.json()["detail"]


async def test_meta_lists_allowed_disks_per_size(client):
    m = (await client.get("/api/meta")).json()
    assert m["allowed_disks"]["16"] == [1, 2, 4, 8, 16, 24] and m["allowed_disks"]["32"] == [2, 4, 8, 16, 24]
    assert m["machine_sizes"][:4] == [2, 4, 8, 16]
    assert m["region"] == "us-central1" and m["zones"] == ["us-central1-a", "us-central1-b"]
    assert m["redpanda_versions"] == ["v26.3.1"] and m["disk_gb"] == 375


# ---- operations through the API (CM_FAKE=1: stand-ins that come up at once) ----

async def up(client, defn=DEFN):
    cid = (await client.post("/api/clusters", json=defn)).json()["id"]
    r = await client.post(f"/api/clusters/{cid}/up")
    assert r.status_code == 202, r.text
    await client.app.state.engine.wait(r.json()["id"])
    return cid, r.json()["id"]


async def test_up_runs_the_operation_and_records_its_steps(client):
    cid, op_id = await up(client)
    c = (await client.get(f"/api/clusters/{cid}")).json()
    assert c["state"] == "running" and c["zone"] == "us-central1-c"
    op = (await client.get(f"/api/operations/{op_id}")).json()
    assert op["kind"] == "bring up" and op["status"] == "done" and len(op["steps"]) == 5
    assert "capacity secured" in op["steps"][0]["output"] and op["steps"][0]["status"] == "done"
    ops = (await client.get(f"/api/clusters/{cid}/operations")).json()
    assert [o["id"] for o in ops] == [op_id] and "steps" not in ops[0]


async def test_up_while_busy_is_409_naming_the_operation(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    await force_state(cid, "building")
    r = await client.post(f"/api/clusters/{cid}/down")
    assert r.status_code == 409 and "building" in r.json()["detail"]


async def test_up_is_only_for_a_cluster_that_is_down(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/up")
    assert r.status_code == 409 and "running" in r.json()["detail"]


async def test_retry_with_nothing_failed_is_409(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    assert (await client.post(f"/api/clusters/{cid}/retry")).status_code == 409


async def test_connection_details_for_a_running_cluster(client):
    cid, _ = await up(client)
    conn = (await client.get(f"/api/clusters/{cid}/connection")).json()
    assert conn["seed_brokers"] == "10.2.0.10:31100,10.2.0.11:31100,10.2.0.12:31100"
    assert conn["scrape_targets"] == "10.72.0.5:9644,10.72.1.5:9644,10.72.2.5:9644"
    assert conn["grafana_path"] == "http://localhost:3000" and conn["namespace"] == "cm-t1"


async def test_connection_details_are_empty_for_a_cluster_that_is_down(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    conn = (await client.get(f"/api/clusters/{cid}/connection")).json()
    assert conn["seed_brokers"] == "" and conn["scrape_targets"] == ""


async def test_status_lists_brokers_with_their_zone(client):
    cid, _ = await up(client)
    st = (await client.get(f"/api/clusters/{cid}/status")).json()
    assert st["brokers_ready"] == 3 and st["brokers_total"] == 3 and st["held"] is None
    assert st["brokers"][0]["zone"] == "us-central1-c" and st["brokers"][0]["pod"] == "redpanda-0"


async def test_status_reports_held_machines_for_a_failed_cluster(client):
    from kube import ClusterStatus
    cid, _ = await up(client)
    client.app.state.engine.kube.set_status("cm-t1", ClusterStatus(3, 1, 3, 0, []))
    await force_state(cid, "failed")
    st = (await client.get(f"/api/clusters/{cid}/status")).json()
    assert st["held"]["machines"] == 3 and st["held"]["since"]


async def test_resource_endpoint_returns_applied_yaml_and_versions(client):
    over = {**DEFN, "overrides": {"tls": {"enabled": True}}}
    cid, _ = await up(client, over)
    r = (await client.get(f"/api/clusters/{cid}/resource")).json()
    assert r["applied"] is True and "kind: Redpanda" in r["yaml"] and "namespace: cm-t1" in r["yaml"]
    assert r["ignored_overrides"] == ["tls.enabled"] and r["chart_version"] == "26.3.1"
    assert r["kubernetes_version"] and r["operator_image"] and r["storage_class"] == "csi-driver-lvm-striped-xfs"


async def test_resource_endpoint_previews_a_cluster_that_is_down(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    r = (await client.get(f"/api/clusters/{cid}/resource")).json()
    assert r["applied"] is False and "replicas: 3" in r["yaml"]


async def test_down_then_delete(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/down")
    await client.app.state.engine.wait(r.json()["id"])
    assert (await client.get(f"/api/clusters/{cid}")).json()["state"] == "defined"
    assert (await client.delete(f"/api/clusters/{cid}")).status_code == 204
    assert (await client.get(f"/api/clusters/{cid}")).status_code == 404


async def test_delete_of_a_running_cluster_tears_it_down_first(client):
    cid, _ = await up(client)
    r = await client.delete(f"/api/clusters/{cid}")
    assert r.status_code == 202
    await client.app.state.engine.wait(r.json()["id"])
    assert (await client.get(f"/api/clusters/{cid}")).status_code == 404
    assert client.app.state.engine.terraform.held == {}


async def test_delete_while_busy_is_409(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    await force_state(cid, "building")
    assert (await client.delete(f"/api/clusters/{cid}")).status_code == 409
