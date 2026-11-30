import json
import os

import pytest

from fakes import FakeTerraform
from terraform_runner import Stockout, TerraformError, TerraformRunner

STUBS = os.path.join(os.path.dirname(__file__), "stubs")
VARS = {"cluster_name": "t1", "zone": "us-central1-c", "broker_count": 3}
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
    await stub.runner.destroy("t1", VARS, stub.lines.append)
    assert [a[0] for a in stub.args] == ["init", "destroy"] and "-auto-approve" in stub.args[1]


async def test_forget_removes_the_working_directory(stub):
    await stub.runner.apply("t1", VARS, stub.lines.append)
    await stub.runner.forget("t1")
    await stub.runner.forget("t1")   # twice is fine
    assert not os.path.exists(stub.work / "t1")


async def test_fake_holds_and_releases():
    tf, lines = FakeTerraform(stockout_zones={"us-central1-a"}), []
    with pytest.raises(Stockout, match="us-central1-a"):
        await tf.apply("t1", {**VARS, "zone": "us-central1-a"}, lines.append)
    assert tf.held == {}
    assert (await tf.apply("t1", VARS, lines.append))["zone"] == "us-central1-c"
    assert tf.held == {"t1": {"reservation", "node_pool", "firewall"}}
    await tf.destroy("t1", VARS, lines.append)
    await tf.destroy("t1", VARS, lines.append)
    assert tf.held == {} and [c[0] for c in tf.calls] == ["apply", "apply", "destroy", "destroy"]
