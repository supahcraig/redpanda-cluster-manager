import pytest

from fakes import FakeKube
from kube import ClusterStatus, scrape_targets, seed_brokers, summarise


def pod(name, node, ready=(True, True), pod_ip="10.72.1.5"):
    return {"metadata": {"name": name}, "spec": {"nodeName": node},
            "status": {"podIP": pod_ip, "containerStatuses": [{"ready": r} for r in ready]}}


def node(name, ip, zone="us-central1-c", cluster="t1", ready=True):
    return {"metadata": {"name": name, "labels": {"cluster-manager/cluster": cluster, "topology.kubernetes.io/zone": zone}},
            "status": {"addresses": [{"type": "Hostname", "address": name}, {"type": "InternalIP", "address": ip}],
                       "conditions": [{"type": "Ready", "status": "True" if ready else "False"}]}}


def pvc(phase):
    return {"status": {"phase": phase}}


NODES = [node("n1", "10.2.0.8"), node("n2", "10.2.0.9")]
PODS = [pod("redpanda-0", "n1", pod_ip="10.72.1.5"), pod("redpanda-1", "n2", pod_ip="10.72.2.5")]
STATUS = summarise(PODS, [pvc("Bound"), pvc("Bound")], NODES, "t1", 2)


def test_summarise_counts():
    assert (STATUS.nodes_ready, STATUS.brokers_ready, STATUS.brokers_total, STATUS.pvcs_pending) == (2, 2, 2, 0)
    assert [b.pod for b in STATUS.brokers] == ["redpanda-0", "redpanda-1"]


def test_summarise_counts_only_fully_ready_pods():
    s = summarise([pod("redpanda-0", "n1"), pod("redpanda-1", "n2", ready=(True, False))], [], NODES, "t1", 2)
    assert s.brokers_ready == 1 and [b.ready for b in s.brokers] == [True, False]


def test_a_pod_with_no_container_statuses_is_not_ready():
    s = summarise([{"metadata": {"name": "redpanda-0"}, "spec": {}, "status": {}}], [], NODES, "t1", 2)
    assert s.brokers_ready == 0 and s.brokers[0].node is None and s.brokers[0].zone is None


def test_summarise_counts_pending_claims():
    assert summarise([], [pvc("Pending"), pvc("Bound"), pvc("Pending")], NODES, "t1", 3).pvcs_pending == 2


def test_summarise_ignores_other_clusters_nodes_and_unready_nodes():
    nodes = NODES + [node("x1", "10.2.0.50", cluster="t2"), node("n3", "10.2.0.10", ready=False)]
    assert summarise([], [], nodes, "t1", 3).nodes_ready == 2


def test_each_broker_carries_its_nodes_zone():
    nodes = [node("n1", "10.2.0.8", zone="us-central1-a"), node("n2", "10.2.0.9", zone="us-central1-f")]
    s = summarise(PODS, [], nodes, "t1", 2)
    assert [(b.node, b.node_ip, b.zone) for b in s.brokers] == [("n1", "10.2.0.8", "us-central1-a"), ("n2", "10.2.0.9", "us-central1-f")]


def test_brokers_are_ordered_by_ordinal():
    pods = [pod(f"redpanda-{i}", "n1") for i in (10, 2, 0)]
    assert [b.pod for b in summarise(pods, [], NODES, "t1", 11).brokers] == ["redpanda-0", "redpanda-2", "redpanda-10"]


def test_seed_brokers_uses_node_ips_and_the_cluster_port():
    assert seed_brokers(STATUS, 31100) == "10.2.0.8:31100,10.2.0.9:31100"


def test_scrape_targets_use_pod_ips_on_9644():
    assert scrape_targets(STATUS) == "10.72.1.5:9644,10.72.2.5:9644"


def test_seed_brokers_empty_when_no_broker_is_scheduled():
    s = summarise([{"metadata": {"name": "redpanda-0"}, "spec": {}, "status": {}}], [], NODES, "t1", 1)
    assert seed_brokers(s, 31100) == "" and scrape_targets(s) == ""


def test_status_is_json_ready():
    d = STATUS.as_dict()
    assert d["brokers"][0] == {"pod": "redpanda-0", "ready": True, "node": "n1", "node_ip": "10.2.0.8",
                               "pod_ip": "10.72.1.5", "zone": "us-central1-c"}


async def test_fake_delete_of_missing_things_succeeds():
    k = FakeKube()
    await k.delete_redpanda("cm-t1")
    await k.delete_pvcs("cm-t1")
    await k.delete_namespace("cm-t1")
    assert await k.get_redpanda("cm-t1") is None


async def test_fake_holds_resources_and_reports_set_status():
    k = FakeKube()
    await k.ensure_namespace("cm-t1")
    await k.apply_redpanda("cm-t1", {"spec": 1})
    assert await k.get_redpanda("cm-t1") == {"spec": 1} and "cm-t1" in k.namespaces
    assert (await k.status("cm-t1", "t1", 3)) == ClusterStatus(0, 0, 3, 0, [])
    k.ready("cm-t1", "t1", 3)
    s = await k.status("cm-t1", "t1", 3)
    assert s.brokers_ready == 3 and s.nodes_ready == 3 and len(s.brokers) == 3
    assert (await k.versions())["kubernetes_version"]


# ---- found in the final review ----

def test_a_namespace_the_tool_made_is_ours():
    from kube import NotOurs, check_namespace
    check_namespace({"metadata": {"name": "cm-t1", "labels": {"app.kubernetes.io/managed-by": "cluster-manager"}}})
    for labels in ({}, {"app.kubernetes.io/managed-by": "helm"}):
        with pytest.raises(NotOurs, match="cm-t1"):
            check_namespace({"metadata": {"name": "cm-t1", "labels": labels}})


def test_a_namespace_that_is_still_being_deleted_is_reported():
    from kube import check_namespace
    with pytest.raises(RuntimeError, match="still being deleted"):
        check_namespace({"metadata": {"name": "cm-t1", "deletionTimestamp": "2026-11-30T10:00:00Z",
                                      "labels": {"app.kubernetes.io/managed-by": "cluster-manager"}}})


def test_exit_code_is_read_from_the_exec_status():
    from kube import exit_code
    assert exit_code({"metadata": {}, "status": "Success"}) == 0
    assert exit_code({"status": "Failure", "reason": "NonZeroExitCode",
                      "details": {"causes": [{"reason": "ExitCode", "message": "1"}]}}) == 1
    assert exit_code({"status": "Failure", "message": "container not found"}) is None


def test_a_load_balancers_address_is_its_ip_or_on_aws_its_dns_name():
    """GCP gives a load balancer an IP; AWS gives it a DNS name and no IP."""
    from types import SimpleNamespace as N
    from kube import ingress_address
    service = lambda *ingress: N(status=N(load_balancer=N(ingress=list(ingress) or None)))   # noqa: E731
    assert ingress_address(service(N(ip="198.51.100.9", hostname=None))) == "198.51.100.9"
    assert ingress_address(service(N(ip=None, hostname="a1b2.us-east-2.elb.amazonaws.com"))) == "a1b2.us-east-2.elb.amazonaws.com"
    assert ingress_address(service()) is None                      # not assigned yet
    assert ingress_address(None) is None                           # no service at all
    assert ingress_address(N(status=N(load_balancer=None))) is None
