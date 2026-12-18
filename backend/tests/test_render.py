import copy

from render import POOL_LABEL, namespace, redpanda_resource
from schemas import ClusterDefinition
from shapes import derive
from tests.conftest import DEFN

D = derive("n2d-standard-16", 4)


def defn(**kw):
    return ClusterDefinition(**{**DEFN, **kw})


def spec(cr):
    return cr["spec"]["clusterSpec"]


def test_matches_definition():
    cr, ignored = redpanda_resource(defn(), D, 31100)
    s = spec(cr)
    assert cr["apiVersion"] == "cluster.redpanda.com/v1alpha2" and cr["kind"] == "Redpanda"
    assert cr["metadata"] == {"name": "redpanda", "namespace": "cm-t1"} and namespace("t1") == "cm-t1"
    assert s["statefulset"]["replicas"] == 3
    assert s["resources"]["cpu"]["cores"] == 14 and s["resources"]["memory"]["container"]["max"] == "48Gi"
    assert s["storage"]["persistentVolume"]["size"] == "1470Gi"
    assert s["storage"]["persistentVolume"]["storageClass"] == "csi-driver-lvm-striped-xfs"
    assert s["listeners"]["kafka"]["external"]["default"]["advertisedPorts"] == [31100]
    assert s["statefulset"]["podTemplate"]["spec"]["nodeSelector"] == {"cluster-manager/cluster": "t1"}
    assert s["tls"]["enabled"] is False and s["auth"]["sasl"]["enabled"] is False
    assert s["image"]["tag"] == "v26.3.1" and ignored == []
    assert POOL_LABEL == "cluster-manager/cluster"


def test_tolerates_only_its_own_pool():
    cr, _ = redpanda_resource(defn(), D, 31100)
    assert spec(cr)["statefulset"]["podTemplate"]["spec"]["tolerations"] == [
        {"key": "cluster-manager/cluster", "operator": "Equal", "value": "t1", "effect": "NoSchedule"}]


def test_only_the_kafka_listener_is_external():
    s = spec(redpanda_resource(defn(), D, 31100)[0])
    for name in ("admin", "http", "schemaRegistry"):
        assert s["listeners"][name]["external"]["default"]["enabled"] is False
    assert s["external"] == {"enabled": True, "type": "NodePort", "addresses": ["$HOST_IP_ADDRESS"]}


def test_cluster_properties_are_passed_through():
    cr, _ = redpanda_resource(defn(cluster_properties={"default_topic_replications": 1}), D, 31100)
    cluster = spec(cr)["config"]["cluster"]
    assert cluster["default_topic_replications"] == 1 and cluster["admin_api_require_auth"] is False


def test_cores_and_memory_overrides_replace_derived_values():
    cr, _ = redpanda_resource(defn(cores=8, memory_gi=32), D, 31100)
    assert spec(cr)["resources"]["cpu"]["cores"] == 8
    assert spec(cr)["resources"]["memory"]["container"]["max"] == "32Gi"


def test_overrides_merge_deeply():
    cr, ignored = redpanda_resource(defn(overrides={"config": {"node": {"x": 1}}, "logging": {"logLevel": "debug"}}), D, 31100)
    assert spec(cr)["config"]["node"] == {"x": 1} and "admin_api_require_auth" in spec(cr)["config"]["cluster"]
    assert spec(cr)["logging"] == {"logLevel": "debug"} and ignored == []


def test_managed_fields_win_over_overrides():
    over = {"statefulset": {"replicas": 9, "podTemplate": {"spec": {"nodeSelector": {"x": "y"}}}},
            "tls": {"enabled": True}, "auth": {"sasl": {"enabled": True}},
            "storage": {"persistentVolume": {"storageClass": "standard"}},
            "listeners": {"kafka": {"external": {"default": {"advertisedPorts": [31092]}}}}}
    cr, ignored = redpanda_resource(defn(overrides=over), D, 31100)
    s = spec(cr)
    assert s["statefulset"]["replicas"] == 3 and s["tls"]["enabled"] is False
    assert s["statefulset"]["podTemplate"]["spec"]["nodeSelector"] == {"cluster-manager/cluster": "t1"}
    assert s["storage"]["persistentVolume"]["storageClass"] == "csi-driver-lvm-striped-xfs"
    assert s["listeners"]["kafka"]["external"]["default"]["advertisedPorts"] == [31100]
    assert ignored == ["auth.sasl.enabled", "listeners.kafka.external.default.advertisedPorts",
                       "statefulset.podTemplate.spec.nodeSelector", "statefulset.replicas",
                       "storage.persistentVolume.storageClass", "tls.enabled"]


def test_rack_awareness_is_on_and_the_rack_is_the_nodes_zone():
    cr, ignored = redpanda_resource(defn(), D, 31100)
    assert spec(cr)["rackAwareness"] == {"enabled": True, "nodeAnnotation": "topology.kubernetes.io/zone"}
    assert ignored == []


def test_an_override_cannot_turn_rack_awareness_off_or_move_the_rack():
    over = {"rackAwareness": {"enabled": False, "nodeAnnotation": "example.com/rack"}}
    cr, ignored = redpanda_resource(defn(overrides=over), D, 31100)
    assert spec(cr)["rackAwareness"] == {"enabled": True, "nodeAnnotation": "topology.kubernetes.io/zone"}
    assert ignored == ["rackAwareness.enabled", "rackAwareness.nodeAnnotation"]


def test_an_override_equal_to_the_managed_value_is_not_reported():
    _, ignored = redpanda_resource(defn(overrides={"tls": {"enabled": False}}), D, 31100)
    assert ignored == []


def test_overrides_are_not_mutated():
    over = {"statefulset": {"replicas": 9}}
    before = copy.deepcopy(over)
    redpanda_resource(defn(overrides=over), D, 31100)
    assert over == before


def test_no_license_reference_by_default():
    assert "enterprise" not in spec(redpanda_resource(defn(), D, 31100)[0])


def test_metrics_are_scraped_by_the_host_prometheus():
    assert spec(redpanda_resource(defn(), D, 31100)[0])["monitoring"]["enabled"] is True


# --- Console ---

def test_each_cluster_gets_its_own_console_port():
    from render import console_port
    assert console_port(31100) == 9000 and console_port(31101) == 9001 and console_port(31999) == 9899


def test_the_console_resource_points_at_the_clusters_redpanda():
    from render import CONSOLE_LABEL, console_resource
    r = console_resource("t1")
    assert (r["apiVersion"], r["kind"], r["metadata"]["name"]) == ("cluster.redpanda.com/v1alpha2", "Console", "console")
    assert r["spec"]["cluster"]["clusterRef"]["name"] == "redpanda"
    assert r["spec"]["podLabels"] == {CONSOLE_LABEL: "t1"}
    assert r["spec"]["service"]["targetPort"] == 8080


def test_no_public_console_service_without_allowed_ranges():
    from render import console_service
    assert console_service("t1", 31100, "198.51.100.9", []) is None


def test_the_public_console_service_is_limited_to_the_allowed_ranges():
    from render import CONSOLE_LABEL, console_service
    s = console_service("t1", 31101, "198.51.100.9", ["203.0.113.7/32"])
    assert s["spec"]["type"] == "LoadBalancer" and s["spec"]["loadBalancerIP"] == "198.51.100.9"
    assert s["spec"]["loadBalancerSourceRanges"] == ["203.0.113.7/32"]
    assert s["spec"]["ports"] == [{"name": "http", "port": 9001, "targetPort": 8080}]
    assert s["spec"]["selector"] == {CONSOLE_LABEL: "t1"}


# --- the private address for API callers ---

INTERNAL = {"networking.gke.io/load-balancer-type": "Internal"}


def test_no_api_service_without_callers():
    from render import api_service
    assert api_service([], INTERNAL) is None            # an empty source list would admit everyone


def test_the_api_service_is_internal_and_limited_to_the_callers():
    from render import API_SERVICE, api_service
    s = api_service(["10.68.0.0/14", "10.1.0.0/16", "10.1.0.0/16"], INTERNAL)
    assert s["kind"] == "Service" and s["metadata"]["name"] == API_SERVICE
    assert s["metadata"]["annotations"] == INTERNAL
    assert s["metadata"]["labels"]["app.kubernetes.io/managed-by"] == "cluster-manager"
    assert s["spec"]["type"] == "LoadBalancer"
    assert s["spec"]["loadBalancerSourceRanges"] == ["10.1.0.0/16", "10.68.0.0/14"]     # each once, in a steady order
    assert "loadBalancerIP" not in s["spec"]


def test_the_api_service_refuses_to_be_public():
    from render import api_service
    import pytest
    with pytest.raises(ValueError):
        api_service(["10.1.0.0/16"], {})                # no annotation would make it an internet-facing load balancer
    with pytest.raises(ValueError):
        api_service(["0.0.0.0/0"], INTERNAL)


def test_the_api_service_points_at_the_app_as_the_chart_runs_it():
    """The selector and port are the chart's: if the chart changes, this must change with it."""
    import os
    import re
    from render import api_service
    chart = open(os.path.join(os.path.dirname(__file__), "..", "..", "charts", "cluster-manager", "templates", "app.yaml")).read()
    public = chart[chart.index("kind: Service"):]
    s = api_service(["10.1.0.0/16"], INTERNAL)
    assert s["spec"]["selector"] == {"app": re.search(r"selector:\n\s+app: (\S+)", public).group(1)}
    assert s["spec"]["ports"] == [{"name": "http", "port": int(re.search(r"- port: (\d+)", public).group(1)),
                                   "targetPort": int(re.search(r"targetPort: (\d+)", public).group(1))}]
