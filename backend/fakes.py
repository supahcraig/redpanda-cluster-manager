"""Stand-ins for Terraform and Kubernetes: used by the tests, and by CM_FAKE=1 for local runs."""
from terraform_runner import Stockout, TerraformError


class FakeTerraform:
    def __init__(self, stockout_zones=(), fail=None):
        self.stockout_zones, self.fail = set(stockout_zones), fail
        self.calls, self.held = [], {}

    async def apply(self, cluster, variables, emit):
        self.calls.append(("apply", cluster, dict(variables)))
        zone = variables["zone"]
        emit(f"google_compute_reservation.brokers: Creating... [{zone}]")
        if zone in self.stockout_zones:
            raise Stockout(f"The zone '{zone}' does not have enough resources available to fulfill the request. "
                           "(ZONE_RESOURCE_POOL_EXHAUSTED)")
        if self.fail:
            self.held[cluster] = {"reservation"}
            raise TerraformError(self.fail)
        self.held[cluster] = {"reservation", "node_pool", "firewall"}
        emit("Apply complete! Resources: 4 added, 0 changed, 0 destroyed.")
        return {"zone": zone, "node_pool": f"cm-{cluster}", "reservation": f"cm-{cluster}-brokers"}

    async def destroy(self, cluster, variables, emit):
        self.calls.append(("destroy", cluster, dict(variables)))
        self.held.pop(cluster, None)
        emit("Destroy complete!")

    async def forget(self, cluster):
        self.calls.append(("forget", cluster, {}))
