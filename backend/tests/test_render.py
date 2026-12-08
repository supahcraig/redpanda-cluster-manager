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
