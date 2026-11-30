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
