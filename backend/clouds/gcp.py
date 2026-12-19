"""GCP: N2D standard machines with 375 GB local SSDs, GKE node pools, GCS state."""
import re

import shapes
from clouds.base import Cloud

RESERVATION = "google_compute_reservation.brokers"
NODE_POOL = "google_container_node_pool.brokers"
FIREWALL = "google_compute_firewall.clients[0]"


class Gcp(Cloud):
    internal_lb_annotations = {"networking.gke.io/load-balancer-type": "Internal"}   # an internal passthrough Network Load Balancer
    name = "gcp"
    zone_re = re.compile(r"^[a-z]+-[a-z]+[0-9]+-[a-z]$")
    stockout_markers = ("ZONE_RESOURCE_POOL_EXHAUSTED", "GCE_STOCKOUT", "does not have enough resources")
    reservation_address = RESERVATION

    def __init__(self, deleter=None):
        self._deleter = deleter

    def derive(self, machine_type, disks, recorded=None):
        return shapes.derive(machine_type, disks)

    def meta(self):
        return {
            "machine_sizes": shapes.machine_sizes(),
            "allowed_disks": {str(size): list(shapes.allowed_disks(size)) for size in shapes.machine_sizes()},
            "disk_gb": shapes.GB_PER_DISK,
        }

    def tf_variables(self, settings, definition, zones, nodeport):
        s, d = settings, definition
        return {
            "project_id": s.project_id, "region": s.region, "zones": list(zones), "vpc_id": s.vpc_id,
            "host_cluster": s.host_cluster, "host_cluster_location": s.host_cluster_location,
            "node_service_account": s.node_service_account,
            "cluster_name": d.name, "machine_type": d.machine_type, "broker_count": d.brokers,
            "local_ssd_count": d.disks, "kafka_nodeport": nodeport, "client_cidrs": d.client_cidrs,
        }

    def backend_config(self, bucket, cluster, region=""):
        return [f"-backend-config=bucket={bucket}", f"-backend-config=prefix=clusters/{cluster}"]

    def import_ids(self, variables):
        name, project = variables["cluster_name"], variables["project_id"]
        # One reservation per zone, all of one name; one node pool over every zone.
        ids = {f'{RESERVATION}["{zone}"]': f"projects/{project}/zones/{zone}/reservations/cm-{name}-brokers"
               for zone in variables["zones"]}
        ids[NODE_POOL] = f"{project}/{variables['host_cluster_location']}/{variables['host_cluster']}/cm-{name}"
        if variables.get("client_cidrs"):
            ids[FIREWALL] = f"projects/{project}/global/firewalls/cm-{name}-clients"
        return ids

    def held_description(self, name, zones):
        return (f"the reservation cm-{name}-brokers in {', '.join(zones)}, and any machines of node pool cm-{name}"
                f" (gcloud compute reservations list --filter=name=cm-{name}-brokers)")

    async def delete_node(self, settings, zone, node, emit, provider_id=None):
        if self._deleter is None:
            from cloud import Cloud as InstanceGroups
            self._deleter = InstanceGroups()
        await self._deleter.delete_node(settings.project_id, zone, node, emit)
