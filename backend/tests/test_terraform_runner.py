import json
import os

import pytest

from fakes import FakeTerraform
from terraform_runner import Stockout, TerraformError, TerraformRunner

STUBS = os.path.join(os.path.dirname(__file__), "stubs")
VARS = {"cluster_name": "t1", "zones": ["us-central1-c"], "broker_count": 3}
STOCKOUT = ("Error waiting for creating Reservation: The zone 'projects/p/zones/us-central1-c' does not have "
            "enough resources available to fulfill the request. (ZONE_RESOURCE_POOL_EXHAUSTED_WITH_DETAILS)")


def event(message, **kw):
    return json.dumps({"@level": "info", "@message": message, **kw}) + "\n"


def error(summary, detail=""):
    return json.dumps({"@level": "error", "@message": f"Error: {summary}", "type": "diagnostic",
                       "diagnostic": {"severity": "error", "summary": summary, "detail": detail}}) + "\n"


class Stub:
    def __init__(self, tmp_path, monkeypatch):
        self.dir = tmp_path / "stub"
        self.dir.mkdir()
        monkeypatch.setenv("STUB", str(self.dir))
        module = tmp_path / "module"
        module.mkdir()
        (module / "main.tf").write_text("# module\n")
        self.work = tmp_path / "work"
        self.runner = TerraformRunner(str(module), str(self.work), "bucket-1", binary=os.path.join(STUBS, "terraform"))
        self.lines = []

    def play(self, command, out="", rc=0):
        (self.dir / f"{command}.out").write_text(out)
        (self.dir / f"{command}.rc").write_text(str(rc))

    @property
    def calls(self):
        path = self.dir / "calls"
        return [line.split("\t") for line in path.read_text().splitlines()] if path.exists() else []

    @property
    def args(self):
        return [c[1].split(" ") for c in self.calls]


@pytest.fixture
def stub(tmp_path, monkeypatch):
    return Stub(tmp_path, monkeypatch)


async def test_apply_runs_init_then_apply_with_json_and_state_prefix(stub):
    stub.play("output", json.dumps({"zone": {"value": "us-central1-c"}}))
    out = await stub.runner.apply("t1", VARS, stub.lines.append)
    init, apply, output = stub.args
    assert init[0] == "init" and "-backend-config=prefix=clusters/t1" in init and "-backend-config=bucket=bucket-1" in init
    assert apply[0] == "apply" and {"-json", "-auto-approve", "-input=false"} <= set(apply)
    assert output[:2] == ["output", "-json"] and out == {"zone": "us-central1-c"}


async def test_emits_messages_not_raw_json(stub):
    stub.play("apply", event("google_compute_reservation.brokers: Creating...") + "plain text line\n"
              + event("Apply complete! Resources: 4 added, 0 changed, 0 destroyed."))
    await stub.runner.apply("t1", VARS, stub.lines.append)
    assert stub.lines == ["google_compute_reservation.brokers: Creating...", "plain text line",
                          "Apply complete! Resources: 4 added, 0 changed, 0 destroyed."]


async def test_stockout_is_classified(stub):
    stub.play("apply", event("google_compute_reservation.brokers: Creating...") + error("Error creating Reservation", STOCKOUT), rc=1)
    with pytest.raises(Stockout, match="us-central1-c"):
        await stub.runner.apply("t1", VARS, stub.lines.append)


async def test_other_errors_carry_the_diagnostic_summary_and_detail(stub):
    stub.play("apply", error("Error creating NodePool", "googleapi: Error 403: Required permission missing"), rc=1)
    with pytest.raises(TerraformError) as e:
        await stub.runner.apply("t1", VARS, stub.lines.append)
    assert not isinstance(e.value, Stockout)
    assert "Error creating NodePool" in str(e.value) and "Error 403" in str(e.value)


async def test_a_failure_with_no_diagnostic_reports_the_last_output(stub):
    stub.play("init", "Error: Failed to get existing workspaces\n", rc=1)
    with pytest.raises(TerraformError, match="Failed to get existing workspaces"):
        await stub.runner.apply("t1", VARS, stub.lines.append)


async def test_each_cluster_has_its_own_working_directory(stub):
    await stub.runner.apply("t1", VARS, stub.lines.append)
    await stub.runner.apply("t2", {**VARS, "cluster_name": "t2"}, stub.lines.append)
    dirs = {c[0] for c in stub.calls}
    assert {os.path.basename(d) for d in dirs} == {"t1", "t2"}
    assert os.path.exists(stub.work / "t1" / "main.tf") and os.path.exists(stub.work / "t2" / "main.tf")


async def test_variables_are_written_as_json_tfvars(stub):
    await stub.runner.apply("t1", VARS, stub.lines.append)
    assert json.loads((stub.work / "t1" / "cluster.auto.tfvars.json").read_text()) == VARS


async def test_destroy_runs_destroy(stub):
    stub.play("state", "terraform_data.preflight\ngoogle_compute_reservation.brokers[\"us-central1-c\"]\ngoogle_container_node_pool.brokers\ngoogle_compute_firewall.clients[0]\n")
    await stub.runner.destroy("t1", FULL_VARS, stub.lines.append)
    assert [a[0] for a in stub.args] == ["init", "state", "destroy"] and "-auto-approve" in stub.args[2]


async def test_destroy_first_adopts_what_a_cut_off_run_left(stub):
    stub.play("state", "terraform_data.preflight\ngoogle_compute_reservation.brokers[\"us-central1-c\"]\n")
    await stub.runner.destroy("t1", FULL_VARS, stub.lines.append)
    assert [a[0] for a in stub.args] == ["init", "state", "import", "import", "destroy"]


async def test_forget_removes_the_working_directory(stub):
    await stub.runner.apply("t1", VARS, stub.lines.append)
    await stub.runner.forget("t1")
    await stub.runner.forget("t1")   # twice is fine
    assert not os.path.exists(stub.work / "t1")


async def test_fake_holds_and_releases():
    tf, lines = FakeTerraform(stockout_zones={"us-central1-a"}), []
    with pytest.raises(Stockout, match="us-central1-a"):
        await tf.apply("t1", {**VARS, "zones": ["us-central1-a"]}, lines.append)
    assert tf.held == {}
    assert (await tf.apply("t1", VARS, lines.append))["zones"] == ["us-central1-c"]
    assert tf.held == {"t1": {"reservation", "node_pool", "firewall"}}
    await tf.destroy("t1", VARS, lines.append)
    await tf.destroy("t1", VARS, lines.append)
    assert tf.held == {} and [c[0] for c in tf.calls] == ["apply", "apply", "destroy", "destroy"]


# ---- found in the final review ----

LOCKED = ("Error: Error acquiring the state lock\n\nError message: writing \"gs://b/clusters/t1/default.tflock\" failed\n"
          "Lock Info:\n  ID:        1764500000000000\n  Path:      gs://b/clusters/t1/default.tflock\n  Operation: OperationTypeApply\n")
FULL_VARS = {**VARS, "project_id": "p", "host_cluster": "host", "host_cluster_location": "us-central1-a",
             "client_cidrs": ["10.1.0.0/16"]}


def play_nth(stub, command, n, out="", rc=0):
    (stub.dir / f"{command}.out.{n}").write_text(out)
    (stub.dir / f"{command}.rc.{n}").write_text(str(rc))


async def test_a_stale_state_lock_is_cleared_and_the_run_repeated(stub):
    play_nth(stub, "apply", 1, error("Error acquiring the state lock", LOCKED), rc=1)
    await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    cmds = [a[0] for a in stub.args]
    assert cmds == ["init", "apply", "force-unlock", "apply", "output"]
    assert stub.args[2] == ["force-unlock", "-force", "1764500000000000"]
    assert any("stale state lock" in line for line in stub.lines)


async def test_a_lock_that_cannot_be_cleared_fails_once(stub):
    stub.play("apply", error("Error acquiring the state lock", LOCKED), rc=1)
    with pytest.raises(TerraformError, match="state lock"):
        await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    assert [a[0] for a in stub.args].count("apply") == 2


async def test_apply_and_destroy_wait_briefly_for_the_lock(stub):
    await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    await stub.runner.destroy("t1", FULL_VARS, stub.lines.append)
    for command in ("apply", "destroy"):
        assert any(x.startswith("-lock-timeout=") for a in stub.args if a[0] == command for x in a)


async def test_a_resource_left_by_an_interrupted_run_is_adopted(stub):
    play_nth(stub, "apply", 1, error("Error creating NodePool", "googleapi: Error 409: Already exists: projects/p/zones/us-central1-a/clusters/host/nodePools/cm-t1"), rc=1)
    stub.play("state", "terraform_data.preflight\ngoogle_compute_reservation.brokers[\"us-central1-c\"]\n")
    await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    imports = [a for a in stub.args if a[0] == "import"]
    assert [a[-2:] for a in imports] == [
        ["google_container_node_pool.brokers", "p/us-central1-a/host/cm-t1"],
        ["google_compute_firewall.clients[0]", "projects/p/global/firewalls/cm-t1-clients"]]
    assert [a[0] for a in stub.args].count("apply") == 2
    assert any("adopting" in line for line in stub.lines)


async def test_an_import_that_fails_does_not_stop_the_second_apply(stub):
    play_nth(stub, "apply", 1, error("Error creating NodePool", "Error 409: Already exists"), rc=1)
    stub.play("import", "Error: Cannot import non-existent remote object\n", rc=1)
    await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    assert [a[0] for a in stub.args].count("apply") == 2


async def test_a_stockout_marker_on_another_resource_is_not_a_stockout(stub):
    line = json.dumps({"@level": "error", "@message": "Error", "type": "diagnostic", "diagnostic": {
        "severity": "error", "summary": "Error creating NodePool", "detail": "GCE_STOCKOUT in us-central1-c",
        "address": "google_container_node_pool.brokers"}}) + "\n"
    stub.play("apply", line, rc=1)
    with pytest.raises(TerraformError) as e:
        await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    assert not isinstance(e.value, Stockout)


async def test_a_stockout_on_the_reservation_is_a_stockout(stub):
    line = json.dumps({"@level": "error", "@message": "Error", "type": "diagnostic", "diagnostic": {
        "severity": "error", "summary": "Error creating Reservation", "detail": STOCKOUT,
        "address": "google_compute_reservation.brokers"}}) + "\n"
    stub.play("apply", line, rc=1)
    with pytest.raises(Stockout):
        await stub.runner.apply("t1", FULL_VARS, stub.lines.append)


async def test_unreadable_outputs_are_a_terraform_error(stub):
    stub.play("output", "Warning: something\nnot json")
    with pytest.raises(TerraformError, match="outputs"):
        await stub.runner.apply("t1", FULL_VARS, stub.lines.append)


async def test_shutdown_interrupts_terraform_and_waits_for_it(stub):
    import asyncio
    (stub.dir / "apply.sleep").write_text("")
    task = asyncio.create_task(stub.runner.apply("t1", FULL_VARS, stub.lines.append))
    for _ in range(100):
        if any(a[0] == "apply" for a in stub.args):
            break
        await asyncio.sleep(0.02)
    await stub.runner.shutdown(grace_s=5)
    # Terraform finished its resource and exited cleanly; the run then stops, to be retried after the restart.
    with pytest.raises(TerraformError, match="shutting down"):
        await asyncio.wait_for(task, 5)
    assert "interrupted" in (stub.dir / "calls").read_text()
    assert any("Interrupt received" in line for line in stub.lines)


def reservation_error(zone, detail=STOCKOUT):
    return json.dumps({"@level": "error", "@message": "Error", "type": "diagnostic", "diagnostic": {
        "severity": "error", "summary": "Error creating Reservation", "detail": detail,
        "address": f'google_compute_reservation.brokers["{zone}"]'}}) + "\n"


async def test_a_stockout_names_the_zones_that_refused(stub):
    stub.play("apply", reservation_error("us-central1-b") + reservation_error("us-central1-c"), rc=1)
    with pytest.raises(Stockout) as e:
        await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    assert e.value.zones == ["us-central1-b", "us-central1-c"]


async def test_an_error_only_on_reservations_says_no_machine_was_touched(stub):
    stub.play("apply", reservation_error("us-central1-a", "Error 403: Quota 'N2D_CPUS' exceeded"), rc=1)
    with pytest.raises(TerraformError) as e:
        await stub.runner.apply("t1", FULL_VARS, stub.lines.append)
    assert not isinstance(e.value, Stockout)
    assert e.value.only_reservations("google_compute_reservation.brokers")
    assert not TerraformError("x", ["google_container_node_pool.brokers"]).only_reservations("google_compute_reservation.brokers")
    assert not TerraformError("x", [None]).only_reservations("google_compute_reservation.brokers")


async def test_leftovers_lists_what_the_state_holds_after_adopting_less_checks_and_data(stub):
    stub.play("state", "data.google_project.p\nterraform_data.preflight\ngoogle_compute_reservation.brokers[\"us-central1-a\"]\n")
    stub.play("import", "Error: Cannot import non-existent remote object\n", rc=1)
    left = await stub.runner.leftovers("t1", FULL_VARS, stub.lines.append)
    assert left == ['google_compute_reservation.brokers["us-central1-a"]']
    assert [a[0] for a in stub.args][0] == "init"
