"""Stand-ins for Terraform and Kubernetes: used by the tests, and by CM_FAKE=1 for local runs."""
import asyncio

from terraform_runner import Stockout, TerraformError


class FakeTerraform:
    def __init__(self, stockout_zones=(), fail=None, delay_s=0):
        self.stockout_zones, self.fail, self.delay_s = set(stockout_zones), fail, delay_s
        self.calls, self.held, self.zones = [], {}, {}

    async def apply(self, cluster, variables, emit):
        self.calls.append(("apply", cluster, dict(variables)))
        zone = variables["zone"]
        emit(f"google_compute_reservation.brokers: Creating... [{zone}]")
        await asyncio.sleep(self.delay_s)
        if zone in self.stockout_zones:
            raise Stockout(f"The zone '{zone}' does not have enough resources available to fulfill the request. "
                           "(ZONE_RESOURCE_POOL_EXHAUSTED)")
        if self.fail:
            self.held[cluster] = {"reservation"}
            raise TerraformError(self.fail)
        self.held[cluster] = {"reservation", "node_pool", "firewall"}
        self.zones[cluster] = zone
        emit("Apply complete! Resources: 4 added, 0 changed, 0 destroyed.")
        return {"zone": zone, "node_pool": f"cm-{cluster}", "reservation": f"cm-{cluster}-brokers"}

    async def destroy(self, cluster, variables, emit):
        self.calls.append(("destroy", cluster, dict(variables)))
        self.held.pop(cluster, None)
        emit("Destroy complete!")

    async def forget(self, cluster):
        self.calls.append(("forget", cluster, {}))


class FakeKube:
    def __init__(self, auto=False):
        """auto: nodes are always ready and brokers are ready once a resource is applied (local runs)."""
        self.namespaces, self.resources, self.statuses, self.calls = set(), {}, {}, []
        self.auto, self.volumes = auto, 0

    async def ensure_namespace(self, ns):
        self.calls.append(("ensure_namespace", ns))
        self.namespaces.add(ns)

    async def get_redpanda(self, ns):
        return self.resources.get(ns)

    async def apply_redpanda(self, ns, body):
        self.calls.append(("apply_redpanda", ns))
        self.resources[ns] = body

    async def delete_redpanda(self, ns):
        self.calls.append(("delete_redpanda", ns))
        self.resources.pop(ns, None)
        if self.auto:
            self.statuses.pop(ns, None)

    async def delete_pvcs(self, ns):
        self.calls.append(("delete_pvcs", ns))

    async def volumes_left(self, ns):
        return self.volumes

    async def delete_volumes(self, ns):
        self.calls.append(("delete_volumes", ns))
        self.volumes = 0

    async def delete_namespace(self, ns):
        self.calls.append(("delete_namespace", ns))
        self.namespaces.discard(ns)
        self.statuses.pop(ns, None)

    def set_status(self, ns, status):
        self.statuses[ns] = status

    def ready(self, ns, cluster, brokers, zone="us-central1-c"):
        """Every node and broker of the cluster is up."""
        from kube import BrokerInfo, ClusterStatus
        self.statuses[ns] = ClusterStatus(brokers, brokers, brokers, 0, [
            BrokerInfo(f"redpanda-{i}", True, f"gke-cm-{cluster}-{i}", f"10.2.0.{10 + i}", f"10.72.{i}.5", zone)
            for i in range(brokers)])

    async def status(self, ns, cluster, brokers_total):
        from kube import ClusterStatus
        if self.auto and ns not in self.statuses:
            if ns in self.resources:
                self.ready(ns, cluster, brokers_total, zone=self.terraform.zones.get(cluster, "us-central1-c"))
            else:
                return ClusterStatus(brokers_total if self.held(cluster) else 0, 0, brokers_total, 0, [])
        return self.statuses.get(ns) or ClusterStatus(0, 0, brokers_total, 0, [])

    def held(self, cluster):
        return bool(self.terraform and self.terraform.held.get(cluster))

    terraform = None   # set for auto mode, so nodes exist only while Terraform holds them

    async def versions(self):
        return {"kubernetes_version": "v1.35.8-gke.fake", "operator_image": "redpanda-operator:v26.3.1"}
