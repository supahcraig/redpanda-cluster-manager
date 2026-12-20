"""API callers: private ranges allowed to call this API, and the internal load balancer the app keeps for them."""
import pytest

from conftest import DEFN

OMB_NODES, OMB_PODS = "10.1.0.0/16", "10.68.0.0/14"


def kube(client):
    return client.app.state.engine.kube


async def add(client, name="omb nodes", cidr=OMB_NODES, *more):
    return await client.post("/api/callers", json={"name": name, "ranges": [cidr, *more]})


def listed(view):
    return [(c["name"], c["ranges"]) for c in view["callers"]]


def admitted(client):
    return kube(client).api_service_body["spec"]["loadBalancerSourceRanges"]


# --- the list ---

async def test_no_callers_to_begin_with(client):
    v = (await client.get("/api/callers")).json()
    assert v["callers"] == [] and v["address"] is None and v["state"] == "none" and v["applied"] is True
    assert kube(client).api_service_body is None


async def test_a_caller_is_added_and_listed(client):
    r = await add(client)
    assert r.status_code == 201
    v = (await client.get("/api/callers")).json()
    assert listed(v) == [("omb nodes", [OMB_NODES])]
    assert v["callers"][0]["added_at"]


async def test_a_caller_is_removed(client):
    await add(client)
    r = await client.delete("/api/callers/omb nodes")
    assert r.status_code == 200 and r.json()["callers"] == []
    assert (await client.get("/api/callers")).json()["callers"] == []


async def test_removing_an_unknown_caller_is_not_found(client):
    assert (await client.delete("/api/callers/nobody")).status_code == 404


async def test_one_caller_calls_from_two_ranges_and_the_load_balancer_admits_both(client):
    r = await add(client, "OMB benchmark tool", OMB_NODES, OMB_PODS)
    assert r.status_code == 201
    assert listed(r.json()) == [("OMB benchmark tool", [OMB_NODES, OMB_PODS])]
    assert admitted(client) == [OMB_NODES, OMB_PODS]
    assert r.json()["applied"] is True


async def test_a_caller_needs_at_least_one_range(client):
    r = await client.post("/api/callers", json={"name": "omb", "ranges": []})
    assert r.status_code == 422 and "at least one range" in r.text
    assert (await client.get("/api/callers")).json()["callers"] == []


async def test_a_range_given_twice_in_one_request_counts_once(client):
    r = await add(client, "omb", OMB_NODES, f" {OMB_NODES} ")
    assert r.status_code == 201 and listed(r.json()) == [("omb", [OMB_NODES])]


async def test_one_bad_range_refuses_the_whole_caller(client):
    r = await add(client, "omb", OMB_NODES, "0.0.0.0/0")
    assert r.status_code == 422 and "every address" in r.text
    assert (await client.get("/api/callers")).json()["callers"] == []
    assert kube(client).api_service_body is None


async def test_a_range_held_by_another_caller_is_refused_naming_it(client):
    await add(client, "omb", OMB_NODES, OMB_PODS)
    r = await add(client, "bastion", "10.9.0.0/24", OMB_PODS)
    assert r.status_code == 409 and f"{OMB_PODS} is already allowed, as omb" in r.text
    assert [c["name"] for c in (await client.get("/api/callers")).json()["callers"]] == ["omb"]
    r = await client.post("/api/callers/bastion/ranges", json={"range": "10.9.0.0/24"})
    assert r.status_code == 404
    await add(client, "bastion", "10.9.0.0/24")
    r = await client.post("/api/callers/bastion/ranges", json={"range": OMB_NODES})
    assert r.status_code == 409 and "as omb" in r.text


async def test_a_range_is_added_to_a_caller_and_the_load_balancer_admits_it(client):
    await add(client, "omb", OMB_NODES)
    r = await client.post("/api/callers/omb/ranges", json={"range": OMB_PODS})
    assert r.status_code == 201
    assert listed(r.json()) == [("omb", [OMB_NODES, OMB_PODS])]
    assert admitted(client) == [OMB_NODES, OMB_PODS]
    again = await client.post("/api/callers/omb/ranges", json={"range": OMB_PODS})
    assert again.status_code == 409 and "already" in again.text


async def test_a_bad_range_is_not_added_to_a_caller(client):
    await add(client, "omb", OMB_NODES)
    r = await client.post("/api/callers/omb/ranges", json={"range": "10.1.0.5/16"})
    assert r.status_code == 422 and "did you mean 10.1.0.0/16" in r.text


async def test_one_range_is_removed_and_the_caller_keeps_the_rest(client):
    await add(client, "omb", OMB_NODES, OMB_PODS)
    r = await client.delete(f"/api/callers/omb/ranges/{OMB_NODES}")
    assert r.status_code == 200 and listed(r.json()) == [("omb", [OMB_PODS])]
    assert admitted(client) == [OMB_PODS]
    assert (await client.delete(f"/api/callers/omb/ranges/{OMB_NODES}")).status_code == 404
    assert (await client.delete(f"/api/callers/nobody/ranges/{OMB_PODS}")).status_code == 404


async def test_removing_the_last_range_removes_the_caller(client):
    await add(client, "omb", OMB_NODES)
    r = await client.delete("/api/callers/omb/ranges/10.1.0.0%2F16")       # an encoded slash works too
    assert r.status_code == 200 and r.json()["callers"] == []
    assert kube(client).api_service_body is None
    assert (await add(client, "omb", OMB_NODES)).status_code == 201       # the name and range are free again


async def test_removing_a_caller_removes_all_its_ranges(client):
    await add(client, "omb", OMB_NODES, OMB_PODS)
    await add(client, "bastion", "10.9.0.0/24")
    r = await client.delete("/api/callers/omb")
    assert listed(r.json()) == [("bastion", ["10.9.0.0/24"])]
    assert admitted(client) == ["10.9.0.0/24"]
    assert (await add(client, "other", OMB_PODS)).status_code == 201      # nothing of omb's is left holding a range


# --- validation ---

@pytest.mark.parametrize("cidr,says", [
    ("0.0.0.0/0", "every address"), ("10.0.0.0/0", "every address"),
    ("not a range", "not a valid"), ("10.1.0.0", "prefix"), ("10.1.0.0/33", "not a valid"), ("", "not a valid"),
    ("10.1.0.5/16", "10.1.0.0/16"),            # host bits set: the message offers the range it probably meant
    ("fd00::/8", "IPv4"),
])
async def test_a_bad_range_is_refused(client, cidr, says):
    r = await add(client, cidr=cidr)
    assert r.status_code == 422 and says in r.text, r.text
    assert (await client.get("/api/callers")).json()["callers"] == []
    assert kube(client).api_service_body is None


@pytest.mark.parametrize("name", ["", "   ", "x" * 41])
async def test_a_bad_name_is_refused(client, name):
    assert (await add(client, name=name)).status_code == 422


async def test_a_name_is_trimmed_and_a_single_address_is_a_range(client):
    r = await add(client, name="  bastion ", cidr=" 10.1.2.3/32 ")
    assert r.status_code == 201
    assert listed(r.json()) == [("bastion", ["10.1.2.3/32"])]


async def test_the_same_name_or_range_twice_is_refused(client):
    await add(client)
    again = await add(client, cidr=OMB_PODS)
    assert again.status_code == 409 and "omb nodes" in again.text
    same_range = await add(client, name="other")
    assert same_range.status_code == 409 and "omb nodes" in same_range.text


# --- the private address ---

async def test_the_first_caller_creates_the_service_and_the_last_removes_it(client):
    k = kube(client)
    await add(client)
    assert k.api_service_body["spec"]["loadBalancerSourceRanges"] == [OMB_NODES]
    await add(client, "omb pods", OMB_PODS)
    assert k.api_service_body["spec"]["loadBalancerSourceRanges"] == [OMB_NODES, OMB_PODS]
    await client.delete("/api/callers/omb nodes")
    assert k.api_service_body["spec"]["loadBalancerSourceRanges"] == [OMB_PODS]
    await client.delete("/api/callers/omb pods")
    assert k.api_service_body is None                      # never left with an empty list, which means everyone


async def test_the_service_is_internal_for_the_installs_cloud(client):
    from clouds import get_cloud
    await add(client)
    assert kube(client).api_service_body["metadata"]["annotations"] == get_cloud().internal_lb_annotations
    assert get_cloud().internal_lb_annotations                      # and there is one


async def test_the_address_is_shown_once_assigned(client):
    k = kube(client)
    k.api_address = None
    v = (await add(client)).json()
    assert v["state"] == "assigning" and v["address"] is None
    k.api_address = "10.3.0.50"
    v = (await client.get("/api/callers")).json()
    assert v["state"] == "ready" and v["address"] == "http://10.3.0.50" and v["applied"] is True
    k.api_address = "internal-a1b2-123.us-east-1.elb.amazonaws.com"        # AWS gives a name, not an IP
    assert (await client.get("/api/callers")).json()["address"] == "http://internal-a1b2-123.us-east-1.elb.amazonaws.com"


# --- when Kubernetes refuses ---

async def test_an_add_that_cannot_be_applied_is_kept_and_reported(client):
    k = kube(client)
    k.api_fail = "the API server said no"
    r = await add(client)
    assert r.status_code == 201
    v = r.json()
    assert [c["name"] for c in v["callers"]] == ["omb nodes"]
    assert v["applied"] is False and "said no" in v["error"]
    k.api_fail = None
    again = (await add(client, "omb pods", OMB_PODS)).json()               # the next change brings both in
    assert again["applied"] is True and again["error"] is None
    assert k.api_service_body["spec"]["loadBalancerSourceRanges"] == [OMB_NODES, OMB_PODS]


async def test_a_remove_that_cannot_be_applied_says_the_address_is_still_open(client):
    k = kube(client)
    await add(client)
    k.api_fail = "the API server said no"
    v = (await client.delete("/api/callers/omb nodes")).json()
    assert v["callers"] == [] and v["applied"] is False
    assert v["live_ranges"] == [OMB_NODES]                 # what the address still admits
    assert v["address"] is not None                        # and it is still there
    v = (await client.get("/api/callers")).json()          # and it keeps saying so
    assert v["applied"] is False and v["live_ranges"] == [OMB_NODES]


async def test_the_list_is_readable_when_kubernetes_is_not(client):
    await add(client)
    kube(client).api_read_fail = "connection refused"
    r = await client.get("/api/callers")
    assert r.status_code == 200
    v = r.json()
    assert [c["name"] for c in v["callers"]] == ["omb nodes"]
    assert v["state"] == "unknown" and v["applied"] is False and "connection refused" in v["error"]


# --- startup ---

async def test_startup_brings_the_service_back_in_line(client):
    from main import ensure_api_service
    k = kube(client)
    await add(client)
    await add(client, "omb pods", OMB_PODS)
    k.api_service_body = None                                              # someone deleted it
    await ensure_api_service(client.app.state.engine)
    assert k.api_service_body["spec"]["loadBalancerSourceRanges"] == [OMB_NODES, OMB_PODS]
    k.api_service_body["spec"]["loadBalancerSourceRanges"] = ["192.0.2.0/24"]     # or changed it
    await ensure_api_service(client.app.state.engine)
    assert k.api_service_body["spec"]["loadBalancerSourceRanges"] == [OMB_NODES, OMB_PODS]


async def test_startup_removes_a_service_left_with_no_callers(client):
    from main import ensure_api_service
    k = kube(client)
    await add(client)
    k.api_fail = "no"
    await client.delete("/api/callers/omb nodes")
    k.api_fail = None
    await ensure_api_service(client.app.state.engine)
    assert k.api_service_body is None


async def test_startup_survives_kubernetes_refusing(client):
    from main import ensure_api_service
    await add(client)
    kube(client).api_fail = "no"
    await ensure_api_service(client.app.state.engine)      # logged, not raised: the app still starts


# --- nothing else changes ---

async def test_callers_do_not_touch_clusters_or_consoles(client):
    await client.post("/api/clusters", json=DEFN)
    before = list(kube(client).consoles)
    await add(client)
    assert list(kube(client).consoles) == before
    assert not [c for c in kube(client).calls if c[0] == "apply_console"]
