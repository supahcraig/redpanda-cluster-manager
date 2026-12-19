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
    assert body["derived"] == {"vcpus": 16, "cores": 14, "memory_gi": 48, "raw_gb": 1500, "pvc_gi": 1470,
                               "disks": 4, "disk_gb": 375, "arch": "x86_64"}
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
    r = await client.delete(f"/api/clusters/{cid}")
    assert r.status_code == 202                      # an operation, so a failure is seen, not hidden behind a 204
    await client.app.state.engine.wait(r.json()["id"])
    assert (await client.get(f"/api/clusters/{cid}")).status_code == 404
    r = await client.post("/api/clusters", json=DEFN)            # the name and the port are free again
    assert r.status_code == 201 and r.json()["kafka_nodeport"] == 31100


async def test_put_refused_unless_defined(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    await force_state(cid, "running")
    r = await client.put(f"/api/clusters/{cid}", json={**DEFN, "brokers": 5})
    assert r.status_code == 409 and "running" in r.json()["detail"]


async def test_meta_says_which_build_is_running(client, monkeypatch):
    assert (await client.get("/api/meta")).json()["build"] == {"version": "dev", "commit": "", "built": ""}
    monkeypatch.setenv("CM_BUILD_VERSION", "0.1.10")
    monkeypatch.setenv("CM_BUILD_COMMIT", "689fbf7e17f2a93ff2afbaebb580129be7e43bb2")
    monkeypatch.setenv("CM_BUILD_TIME", "2026-12-18T23:10:00Z")
    assert (await client.get("/api/meta")).json()["build"] == {
        "version": "0.1.10", "commit": "689fbf7e17f2a93ff2afbaebb580129be7e43bb2", "built": "2026-12-18T23:10:00Z"}


async def test_meta_lists_allowed_disks_per_size(client):
    m = (await client.get("/api/meta")).json()
    assert m["allowed_disks"]["16"] == [1, 2, 4, 8, 16, 24] and m["allowed_disks"]["32"] == [2, 4, 8, 16, 24]
    assert m["machine_sizes"][:4] == [2, 4, 8, 16]
    assert m["region"] == "us-central1" and m["zones"] == ["us-central1-a", "us-central1-b", "us-central1-c"]
    assert m["redpanda_versions"] == ["v26.3.1"] and m["disk_gb"] == 375
    assert m["default_client_cidrs"] == ["10.1.0.0/16", "10.68.0.0/14"]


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
    assert op["kind"] == "bring up" and op["status"] == "done" and len(op["steps"]) == 6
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
    # Grafana opens on the Redpanda dashboard with this cluster selected.
    assert conn["grafana_path"] == "http://localhost:3000/d/FejE4c6nz/redpanda-ops-dashboard?var-self_managed_cluster=t1"
    assert conn["namespace"] == "cm-t1"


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
    assert st["held"]["machines"] == 3 and st["held"]["since"] and st["held"]["zones"] == ["us-central1-c"]


async def test_a_reservation_with_no_nodes_yet_is_still_reported_as_held(client):
    """The reservation bills from creation, even if the node pool then failed to create."""
    from kube import ClusterStatus
    cid, _ = await up(client)
    client.app.state.engine.kube.set_status("cm-t1", ClusterStatus(0, 0, 3, 0, []))
    await force_state(cid, "failed")
    st = (await client.get(f"/api/clusters/{cid}/status")).json()
    assert st["held"]["machines"] == 3 and st["nodes_ready"] == 0


async def test_a_failed_cluster_that_secured_nothing_holds_nothing(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    await force_state(cid, "failed")
    assert (await client.get(f"/api/clusters/{cid}/status")).json()["held"] is None


async def test_a_zone_outside_the_install_is_refused_at_definition_time(client):
    r = await client.post("/api/clusters", json={**DEFN, "zones": ["us-central1-f"]})
    assert r.status_code == 422 and "us-central1-f" in r.json()["detail"] and "us-central1-a" in r.json()["detail"]
    assert (await client.post("/api/clusters", json={**DEFN, "zones": ["any"]})).status_code == 201


async def test_retry_restarts_the_clock(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    engine = client.app.state.engine
    engine.terraform.fail = "Error 403"
    r = await client.post(f"/api/clusters/{cid}/up")
    await engine.wait(r.json()["id"])
    first = (await client.get(f"/api/operations/{r.json()['id']}")).json()["started_at"]
    engine.terraform.fail = None
    r2 = await client.post(f"/api/clusters/{cid}/retry")
    await engine.wait(r2.json()["id"])
    assert (await client.get(f"/api/operations/{r.json()['id']}")).json()["started_at"] > first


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
    r = await client.delete(f"/api/clusters/{cid}")
    await client.app.state.engine.wait(r.json()["id"])
    assert (await client.get(f"/api/clusters/{cid}")).status_code == 404


async def test_the_immediate_delete_cannot_race_a_bring_up(client):
    """Deleting a never-built cluster takes the engine's lock, so an operation cannot start on a row that is going."""
    import asyncio
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    engine = client.app.state.engine
    async with engine.lock:
        pending = asyncio.create_task(client.delete(f"/api/clusters/{cid}"))
        await asyncio.sleep(0.05)
        assert not pending.done()                    # waiting for the lock
    assert (await pending).status_code == 204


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


# --- rpk from the UI ---

async def test_rpk_runs_in_the_first_ready_broker(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/rpk", json={"command": "topic list"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["command"] == "rpk topic list" and body["exit_code"] == 0 and body["broker"] == "redpanda-0"
    assert client.app.state.engine.kube.calls[-1] == ("rpk", "cm-t1", "redpanda-0", ["topic", "list"])


async def test_rpk_accepts_the_word_rpk_and_quoted_arguments(client):
    cid, _ = await up(client)
    await client.post(f"/api/clusters/{cid}/rpk", json={"command": "rpk topic create 'my topic' -p 3"})
    assert client.app.state.engine.kube.calls[-1][3] == ["topic", "create", "my topic", "-p", "3"]


async def test_rpk_reports_a_failing_command(client):
    cid, _ = await up(client)
    client.app.state.engine.kube.rpk_result = (1, "unknown command")
    body = (await client.post(f"/api/clusters/{cid}/rpk", json={"command": "nonsense"})).json()
    assert body["exit_code"] == 1 and body["output"] == "unknown command"


async def test_rpk_needs_a_running_cluster(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    r = await client.post(f"/api/clusters/{cid}/rpk", json={"command": "cluster info"})
    assert r.status_code == 409 and "running" in r.json()["detail"]


async def test_rpk_refuses_an_empty_or_badly_quoted_command(client):
    cid, _ = await up(client)
    assert (await client.post(f"/api/clusters/{cid}/rpk", json={"command": "  "})).status_code == 422
    assert (await client.post(f"/api/clusters/{cid}/rpk", json={"command": "rpk"})).status_code == 422
    assert (await client.post(f"/api/clusters/{cid}/rpk", json={"command": "topic create 'x"})).status_code == 422


# --- Console in the connection details ---

async def test_connection_gives_a_port_forward_for_console_when_nothing_is_public(client):
    cid, _ = await up(client)
    console = (await client.get(f"/api/clusters/{cid}/connection")).json()["console"]
    assert console["url"] is None and console["state"] == "internal"
    assert "port-forward" in console["port_forward"] and "cm-t1" in console["port_forward"]


async def test_connection_gives_the_console_url_once_its_address_is_assigned(client):
    s = client.app.state.engine.settings
    s.ui_address, s.ui_allowed_cidrs = "198.51.100.9", "203.0.113.7/32"
    try:
        cid, _ = await up(client)
        kube = client.app.state.engine.kube
        kube.console_address = None
        console = (await client.get(f"/api/clusters/{cid}/connection")).json()["console"]
        assert console["url"] is None and console["state"] == "starting"
        kube.console_address = "198.51.100.9"
        console = (await client.get(f"/api/clusters/{cid}/connection")).json()["console"]
        assert console["url"] == "http://198.51.100.9:9000" and console["state"] == "ready"
    finally:
        s.ui_address, s.ui_allowed_cidrs = "", ""


async def test_running_clusters_get_a_console_when_the_control_plane_starts(client):
    from main import ensure_consoles
    cid, _ = await up(client)
    kube = client.app.state.engine.kube
    kube.consoles.clear()                       # as for a cluster brought up before Console existed
    await ensure_consoles(client.app.state.engine)
    assert "cm-t1" in kube.consoles


# --- adding and removing brokers ---

async def settle(client, op):
    await client.app.state.engine.wait(op["id"])
    return (await client.get(f"/api/operations/{op['id']}")).json()


async def test_brokers_can_be_added_to_a_running_cluster(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/brokers/add", json={"count": 2})
    assert r.status_code == 202 and r.json()["kind"] == "add brokers"
    assert (await client.get(f"/api/clusters/{cid}")).json()["state"] == "changing"
    assert (await settle(client, r.json()))["status"] == "done"
    c = (await client.get(f"/api/clusters/{cid}")).json()
    assert c["state"] == "running" and c["definition"]["brokers"] == 5
    assert (await client.get(f"/api/clusters/{cid}/status")).json()["brokers_ready"] == 5


async def test_a_broker_can_be_removed_and_draining_is_the_default(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert r.status_code == 202 and r.json()["kind"] == "remove broker"
    done = await settle(client, r.json())
    assert done["status"] == "done", done["error"]
    drain = next(s for s in done["steps"] if s["name"] == "Drain the broker")
    assert "Skipped" not in drain["output"] and "left the cluster" in drain["output"]
    assert (await client.get(f"/api/clusters/{cid}")).json()["definition"]["brokers"] == 2


async def test_a_broker_can_be_removed_without_draining(client):
    cid, _ = await up(client)
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={"skip_drain": True})
    done = await settle(client, r.json())
    assert done["status"] == "done", done["error"]
    assert "Skipped" in next(s for s in done["steps"] if s["name"] == "Drain the broker")["output"]


async def test_brokers_change_only_on_a_running_cluster(client):
    cid = (await client.post("/api/clusters", json=DEFN)).json()["id"]
    for path, body in (("add", {"count": 1}), ("remove", {})):
        r = await client.post(f"/api/clusters/{cid}/brokers/{path}", json=body)
        assert r.status_code == 409 and "running" in r.json()["detail"]


async def test_adding_needs_a_count_of_at_least_one(client):
    cid, _ = await up(client)
    assert (await client.post(f"/api/clusters/{cid}/brokers/add", json={"count": 0})).status_code == 422


async def test_the_last_broker_cannot_be_removed(client):
    cid, _ = await up(client, {**DEFN, "brokers": 1})
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert r.status_code == 409 and "Bring down" in r.json()["detail"]


async def test_two_brokers_cannot_skip_the_drain(client):
    """Stopping one of two brokers first leaves the cluster without a controller majority, so it could never
    finish removing it. The default removal works."""
    cid, _ = await up(client, {**DEFN, "brokers": 2})
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={"skip_drain": True})
    assert r.status_code == 409 and "two brokers" in r.json()["detail"]
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert (await settle(client, r.json()))["status"] == "done"


async def test_a_half_finished_change_must_be_retried_before_another(client):
    cid, _ = await up(client)
    engine = client.app.state.engine
    engine.cloud.fail = "Error 403"
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert (await settle(client, r.json()))["status"] == "failed"           # the broker is gone; its machine is not
    for path, body in (("add", {"count": 1}), ("remove", {})):
        again = await client.post(f"/api/clusters/{cid}/brokers/{path}", json=body)
        assert again.status_code == 409 and "Retry" in again.json()["detail"]
    engine.cloud.fail = None
    r = await client.post(f"/api/clusters/{cid}/retry")
    assert (await settle(client, r.json()))["status"] == "done"
    assert (await client.post(f"/api/clusters/{cid}/brokers/add", json={"count": 1})).status_code == 202


async def test_a_change_that_changed_nothing_does_not_block_the_next(client):
    cid, _ = await up(client)
    engine = client.app.state.engine
    engine.kube.drain_stuck = True
    engine.settings.drain_stall_s = 0.2
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={})
    assert (await settle(client, r.json()))["status"] == "failed"           # still three brokers, one draining
    r = await client.post(f"/api/clusters/{cid}/brokers/remove", json={"skip_drain": True})
    assert r.status_code == 202 and (await settle(client, r.json()))["status"] == "done"


def test_the_grafana_link_matches_the_dashboard_the_install_ships():
    """The link names a dashboard by uid and a variable by name; both come from the file Terraform installs."""
    import json
    import pathlib
    import render
    shipped = json.loads((pathlib.Path(__file__).parents[2] / "terraform/platform/dashboards/redpanda-ops.json").read_text())
    assert shipped["uid"] == render.GRAFANA_DASHBOARD_UID
    variables = {v["name"]: v for v in shipped["templating"]["list"]}
    assert render.GRAFANA_CLUSTER_VARIABLE in variables
    # The variable lists the `cluster` label, which the install's Prometheus sets to the cluster's name.
    assert variables[render.GRAFANA_CLUSTER_VARIABLE]["query"]["query"] == "label_values(up, cluster)"
