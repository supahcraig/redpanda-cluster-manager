"""The seam between the control plane and a cloud: GCP behind it behaves exactly as before."""
import re
import types

import pytest

import shapes
from clouds import get_cloud, set_cloud
from clouds.base import Cloud, Derived
from schemas import ClusterDefinition

DEFN = dict(name="t1", machine_type="n2d-standard-8", brokers=3, disks=2, zones=["us-central1-a"],
            redpanda_version="v26.3.1", client_cidrs=["10.1.0.0/16"])
SETTINGS = types.SimpleNamespace(project_id="p", region="us-central1", vpc_id="projects/p/global/networks/v",
                                 host_cluster="cm-host", host_cluster_location="us-central1-a",
                                 node_service_account="nodes@p.iam", zone_list=["us-central1-a", "us-central1-c"],
                                 state_bucket="b")


def test_default_cloud_is_gcp():
    assert get_cloud().name == "gcp"
    assert isinstance(get_cloud(), Cloud)


def test_gcp_derive_matches_shapes():
    d = get_cloud().derive("n2d-standard-16", 4)
    assert d == shapes.derive("n2d-standard-16", 4)
    assert (d.disks, d.disk_gb, d.arch) == (4, 375, "x86_64")
    assert get_cloud().fixed_disks("n2d-standard-16") is None


def test_gcp_tf_variables_unchanged():
    d = ClusterDefinition(**DEFN)
    assert get_cloud().tf_variables(SETTINGS, d, ["us-central1-c"], 31100) == {
        "project_id": "p", "region": "us-central1", "zones": ["us-central1-c"], "vpc_id": "projects/p/global/networks/v",
        "host_cluster": "cm-host", "host_cluster_location": "us-central1-a", "node_service_account": "nodes@p.iam",
        "cluster_name": "t1", "machine_type": "n2d-standard-8", "broker_count": 3, "local_ssd_count": 2,
        "kafka_nodeport": 31100, "client_cidrs": ["10.1.0.0/16"],
    }


def test_gcp_backend_config():
    assert get_cloud().backend_config("b", "t1") == ["-backend-config=bucket=b", "-backend-config=prefix=clusters/t1"]


def test_gcp_stockout_markers_and_import_ids():
    cloud = get_cloud()
    assert cloud.stockout_markers == ("ZONE_RESOURCE_POOL_EXHAUSTED", "GCE_STOCKOUT", "does not have enough resources")
    assert cloud.reservation_address == "google_compute_reservation.brokers"
    variables = cloud.tf_variables(SETTINGS, ClusterDefinition(**DEFN), ["us-central1-c"], 31100)
    assert cloud.import_ids(variables) == {
        'google_compute_reservation.brokers["us-central1-c"]': "projects/p/zones/us-central1-c/reservations/cm-t1-brokers",
        "google_container_node_pool.brokers": "p/us-central1-a/cm-host/cm-t1",
        "google_compute_firewall.clients[0]": "projects/p/global/firewalls/cm-t1-clients",
    }
    assert "google_compute_firewall.clients[0]" not in cloud.import_ids({**variables, "client_cidrs": []})
    # Three zones: a reservation of the one name in each, and still one node pool.
    three = cloud.import_ids({**variables, "zones": ["us-central1-a", "us-central1-b", "us-central1-c"]})
    assert [a for a in three if a.startswith("google_compute_reservation")] == [
        f'google_compute_reservation.brokers["us-central1-{z}"]' for z in "abc"]
    assert three['google_compute_reservation.brokers["us-central1-b"]'] == "projects/p/zones/us-central1-b/reservations/cm-t1-brokers"
    assert "google_container_node_pool.brokers" in three


def test_gcp_candidate_zones_are_the_installs():
    assert get_cloud().candidate_zones(SETTINGS, "n2d-standard-8") == ["us-central1-a", "us-central1-c"]


def test_zone_names_follow_the_cloud_gcp():
    ClusterDefinition(**DEFN)
    with pytest.raises(ValueError, match="not a zone name"):
        ClusterDefinition(**{**DEFN, "zones": ["us-east-2a"]})


def test_gcp_definition_round_trips():
    """A definition as stored before the seam still loads and derives the same five values."""
    stored = {**DEFN, "storage_type": "local-nvme", "cluster_properties": {}, "overrides": {}, "cores": None, "memory_gi": None}
    derived = ClusterDefinition(**stored).derived().as_dict()
    assert {k: derived[k] for k in ("vcpus", "cores", "memory_gi", "raw_gb", "pvc_gi")} == {
        "vcpus": 8, "cores": 6, "memory_gi": 24, "raw_gb": 750, "pvc_gi": 735}


def test_the_cloud_can_be_swapped_for_a_test():
    class Other(Cloud):
        name = "other"
        zone_re = re.compile(r"^z[0-9]$")

        def derive(self, machine_type, disks, recorded=None):
            return Derived(vcpus=4, cores=2, memory_gi=12, raw_gb=100, pvc_gi=98, disks=1, disk_gb=100)
    set_cloud(Other())
    try:
        assert ClusterDefinition(**{**DEFN, "zones": ["z1"], "machine_type": "anything"}).derived().vcpus == 4
    finally:
        set_cloud(None)
    assert get_cloud().name == "gcp"


def test_each_cloud_says_how_a_load_balancer_is_made_internal():
    """Checked against the GKE and Kubernetes AWS cloud provider documentation, 2026-12-17. The AWS one is the
    built-in integration's; aws-load-balancer-scheme is only honoured by the AWS Load Balancer Controller,
    which this install does not have."""
    from clouds.aws import Aws
    from clouds.gcp import Gcp
    assert Gcp.internal_lb_annotations == {"networking.gke.io/load-balancer-type": "Internal"}
    assert Aws.internal_lb_annotations == {"service.beta.kubernetes.io/aws-load-balancer-internal": "true"}
