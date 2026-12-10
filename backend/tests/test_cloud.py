import httpx
import pytest

import kube
from cloud import Cloud, manager_of

ZONE_URL = "https://compute.googleapis.com/compute/v1/projects/p/zones/us-central1-c"
NODE = "gke-cm-host-cm-t1-1a2b3c4d-x7k2"
GROUP = "projects/123/zones/us-central1-c/instanceGroupManagers/gke-cm-host-cm-t1-1a2b3c4d-grp"


class Reply:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        return self._body


class Session:
    def __init__(self, get=None, post=None):
        self.calls, self._get, self._post = [], get or Reply(body={}), post or Reply(body={"name": "operation-1"})

    def get(self, url, **kw):
        self.calls.append(("GET", url))
        return self._get

    def post(self, url, json=None, **kw):
        self.calls.append(("POST", url, json))
        return self._post


def instance(created_by=GROUP):
    return {"name": NODE, "metadata": {"items": [{"key": "created-by", "value": created_by}] if created_by else []}}


def test_the_instance_group_is_read_from_the_instance():
    assert manager_of(instance(), "p", "us-central1-c", NODE) == GROUP


def test_without_that_the_group_follows_gkes_naming():
    assert manager_of(instance(None), "p", "us-central1-c", NODE) == \
        "projects/p/zones/us-central1-c/instanceGroupManagers/gke-cm-host-cm-t1-1a2b3c4d-grp"


async def test_deleting_a_node_names_that_one_machine_to_its_instance_group():
    session, lines = Session(get=Reply(body=instance())), []
    await Cloud(session).delete_node("p", "us-central1-c", NODE, lines.append)
    assert session.calls == [
        ("GET", f"{ZONE_URL}/instances/{NODE}"),
        ("POST", f"https://compute.googleapis.com/compute/v1/{GROUP}/deleteInstances",
         {"instances": [f"https://www.googleapis.com/compute/v1/projects/p/zones/us-central1-c/instances/{NODE}"]}),
    ]
    assert NODE in lines[-1]


async def test_a_machine_that_is_already_gone_is_not_an_error():
    session = Session(get=Reply(status=404, text="not found"))
    await Cloud(session).delete_node("p", "us-central1-c", NODE, lambda line: None)
    assert [c[0] for c in session.calls] == ["GET"]


async def test_a_refused_delete_says_why():
    refused = Reply(status=403, body={"error": {"message": "Required 'compute.instanceGroupManagers.update' permission"}})
    with pytest.raises(RuntimeError, match="403.*compute.instanceGroupManagers.update"):
        await Cloud(Session(get=Reply(body=instance()), post=refused)).delete_node("p", "us-central1-c", NODE, lambda line: None)


# --- Redpanda's admin API, called on a broker's pod address ---

def transport(handler):
    return httpx.MockTransport(handler)


async def test_admin_call_reads_json_from_the_brokers_admin_port():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url)))
        return httpx.Response(200, json=[{"node_id": 0}])
    assert await kube.admin_call("10.72.1.5", "GET", "/v1/brokers", transport(handler)) == [{"node_id": 0}]
    assert seen == [("GET", "http://10.72.1.5:9644/v1/brokers")]


async def test_admin_call_accepts_an_empty_reply():
    assert await kube.admin_call("10.72.1.5", "PUT", "/v1/brokers/3/decommission",
                                 transport(lambda request: httpx.Response(200))) is None


async def test_admin_call_reports_a_refusal_with_its_message():
    with pytest.raises(RuntimeError, match="400.*not a member"):
        await kube.admin_call("10.72.1.5", "PUT", "/v1/brokers/9/decommission",
                              transport(lambda request: httpx.Response(400, json={"message": "broker 9 is not a member"})))


def test_a_pods_claims_are_found_by_name_without_matching_other_pods():
    names = ["datadir-redpanda-1", "datadir-redpanda-2", "datadir-redpanda-12", "datadir-redpanda-21"]
    assert kube.claims_of(names, "redpanda-2") == ["datadir-redpanda-2"]
