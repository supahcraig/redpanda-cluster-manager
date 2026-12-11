"""The list of EC2 families brokers may run on: kept in the database, changed from the UI."""
import httpx
import pytest

import families
from clouds import set_cloud
from clouds.aws import Aws, CatalogueError, FixtureEc2

AWS_DEFN = dict(name="t1", machine_type="i4i.2xlarge", brokers=3, zones=["us-east-2a"],
                redpanda_version="v26.3.1", client_cidrs=["10.0.0.0/16"])


@pytest.fixture
async def aws_client(sessions, monkeypatch):
    monkeypatch.setenv("CM_CLOUD", "aws")
    monkeypatch.setenv("CM_REGION", "us-east-2")
    monkeypatch.setenv("CM_ZONES", "us-east-2a,us-east-2b,us-east-2c")
    cloud = Aws(FixtureEc2(), [])
    set_cloud(cloud)
    await families.seed()
    from main import create_app
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        c.app, c.cloud = app, cloud
        yield c
    set_cloud(None)


async def test_the_list_starts_with_the_installs_families(aws_client):
    listed = (await aws_client.get("/api/families")).json()
    assert [f["name"] for f in listed] == ["m7gd", "i4i"]
    assert listed[1]["sizes"][0] == {"type": "i4i.large", "vcpus": 2, "memory_gib": 16, "arch": "x86_64", "disks": 1, "disk_gb": 468}


async def test_adding_a_family_shows_its_sizes_and_puts_it_in_meta(aws_client):
    r = await aws_client.post("/api/families", json={"name": "i3en"})
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "i3en" and r.json()["sizes"][0]["type"] == "i3en.large"
    meta = (await aws_client.get("/api/meta")).json()
    assert meta["cloud"] == "aws" and [f["name"] for f in meta["families"]] == ["m7gd", "i4i", "i3en"]


async def test_what_cannot_be_added(aws_client):
    post = lambda name: aws_client.post("/api/families", json={"name": name})   # noqa: E731
    r = await post("I4I!")
    assert r.status_code == 422
    r = await post("i9x")
    assert r.status_code == 404 and "i9x.*" in r.json()["detail"]
    r = await post("i4i")
    assert r.status_code == 409 and "already" in r.json()["detail"]


async def test_a_family_with_no_local_nvme_is_refused(aws_client):
    class NoDisks(FixtureEc2):
        def types(self, family):
            return [t.__class__(**{**t.__dict__, "disks": 0, "disk_gb": 0, "nvme": False}) for t in super().types("i4i")]
    aws_client.cloud.ec2 = NoDisks()
    r = await aws_client.post("/api/families", json={"name": "c7g"})
    assert r.status_code == 422 and "local NVMe" in r.json()["detail"]


async def test_an_unreadable_catalogue_is_a_502_with_the_reason(aws_client):
    class Broken(FixtureEc2):
        def types(self, family):
            raise CatalogueError("AccessDenied: ec2:DescribeInstanceTypes")
    aws_client.cloud.ec2 = Broken()
    r = await aws_client.post("/api/families", json={"name": "i7ie"})
    assert r.status_code == 502 and "AccessDenied" in r.json()["detail"]


async def test_removing_a_family(aws_client):
    assert (await aws_client.delete("/api/families/m7gd")).status_code == 204
    assert [f["name"] for f in (await aws_client.get("/api/families")).json()] == ["i4i"]
    assert (await aws_client.delete("/api/families/m7gd")).status_code == 404


async def test_removing_every_family_does_not_bring_the_defaults_back(aws_client):
    for name in ("m7gd", "i4i"):
        await aws_client.delete(f"/api/families/{name}")
    await families.seed()        # the app starting again
    assert (await aws_client.get("/api/families")).json() == []


async def test_families_survive_a_restart(aws_client):
    await aws_client.post("/api/families", json={"name": "im4gn"})
    fresh = Aws(FixtureEc2(), [])
    set_cloud(fresh)
    await families.seed()
    assert fresh.families == ["m7gd", "i4i", "im4gn"]


async def test_aws_definition_fills_disks(aws_client):
    r = await aws_client.post("/api/clusters", json=AWS_DEFN)
    assert r.status_code == 201, r.text
    assert r.json()["definition"]["disks"] == 1
    assert r.json()["derived"]["disk_gb"] == 1875 and r.json()["derived"]["arch"] == "x86_64"
    r = await aws_client.post("/api/clusters", json={**AWS_DEFN, "name": "t2", "disks": 4})
    assert r.status_code == 422 and "comes with 1" in r.text


async def test_removed_family_keeps_existing_clusters(aws_client):
    cid = (await aws_client.post("/api/clusters", json=AWS_DEFN)).json()["id"]
    assert (await aws_client.delete("/api/families/i4i")).status_code == 204
    got = await aws_client.get(f"/api/clusters/{cid}")
    assert got.status_code == 200 and got.json()["derived"]["vcpus"] == 8
    r = await aws_client.post(f"/api/clusters/{cid}/up")
    assert r.status_code == 202, r.text
    await aws_client.app.state.engine.wait(r.json()["id"])
    assert (await aws_client.get(f"/api/clusters/{cid}")).json()["state"] == "running"


async def test_families_are_fixed_on_gcp(client):
    assert (await client.get("/api/families")).json() == []
    r = await client.post("/api/families", json={"name": "i4i"})
    assert r.status_code == 409 and "gcp" in r.json()["detail"]


async def test_gcp_still_requires_a_disk_count(client):
    from tests.conftest import DEFN
    body = {k: v for k, v in DEFN.items() if k != "disks"}
    r = await client.post("/api/clusters", json=body)
    assert r.status_code == 422 and "disks" in r.text


# --- an EC2 API that cannot be read must not take existing clusters down with it ---

class Unreachable(FixtureEc2):
    def types(self, family):
        raise CatalogueError("could not connect to the endpoint URL")

    def offered_zones(self, machine_type):
        raise CatalogueError("could not connect to the endpoint URL")


async def test_existing_clusters_load_and_come_up_while_ec2_cannot_be_read(aws_client):
    cid = (await aws_client.post("/api/clusters", json=AWS_DEFN)).json()["id"]
    aws_client.cloud.ec2 = Unreachable()
    aws_client.cloud._cache.clear()
    listed = await aws_client.get("/api/clusters")
    assert listed.status_code == 200 and listed.json()[0]["derived"]["disk_gb"] == 1875
    got = await aws_client.get(f"/api/clusters/{cid}")
    assert got.status_code == 200 and got.json()["derived"] == {
        "vcpus": 8, "cores": 6, "memory_gi": 48, "raw_gb": 1875, "pvc_gi": 1711, "disks": 1, "disk_gb": 1875, "arch": "x86_64"}
    r = await aws_client.post(f"/api/clusters/{cid}/up")
    await aws_client.app.state.engine.wait(r.json()["id"])
    assert (await aws_client.get(f"/api/clusters/{cid}")).json()["state"] == "running"
    assert (await aws_client.get(f"/api/clusters/{cid}/resource")).status_code == 200


async def test_a_new_definition_is_refused_with_the_reason_while_ec2_cannot_be_read(aws_client):
    aws_client.cloud.ec2 = Unreachable()
    aws_client.cloud._cache.clear()
    r = await aws_client.post("/api/clusters", json=AWS_DEFN)
    assert r.status_code == 422 and "could not be read" in r.text and "could not connect" in r.text


async def test_what_a_machine_has_is_recorded_by_the_server_not_taken_from_the_request(aws_client):
    forged = {"name": "i4i.2xlarge", "family": "i4i", "vcpus": 512, "memory_mib": 9999999, "arch": "x86_64",
              "disks": 1, "disk_gb": 99999, "nvme": True, "metal": False}
    body = (await aws_client.post("/api/clusters", json={**AWS_DEFN, "machine": forged})).json()
    assert body["derived"]["vcpus"] == 8 and body["definition"]["machine"]["vcpus"] == 8
