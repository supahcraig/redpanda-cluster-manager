"""Stand-ins for Terraform and Kubernetes: used by the tests, and by CM_FAKE=1 for local runs."""
import asyncio

from terraform_runner import Stockout, TerraformError


class FakeTerraform:
    def __init__(self, stockout_zones=(), fail=None, delay_s=0):
        self.stockout_zones, self.fail, self.delay_s = set(stockout_zones), fail, delay_s
        self.calls, self.held, self.zones, self.counts = [], {}, {}, {}
        self.kube = None    # set with FakeKube.terraform for local runs, so resized pools show up as nodes

    async def apply(self, cluster, variables, emit):
        self.calls.append(("apply", cluster, dict(variables)))
        zones = list(variables["zones"])
        for zone in zones:
            emit(f'google_compute_reservation.brokers["{zone}"]: Creating...')
        await asyncio.sleep(self.delay_s)
        for zone in zones:
            if zone in self.stockout_zones:
                raise Stockout(f"The zone '{zone}' does not have enough resources available to fulfill the request. "
                               "(ZONE_RESOURCE_POOL_EXHAUSTED)")
        if self.fail:
            self.held[cluster] = {"reservation"}
            raise TerraformError(self.fail)
        self.held[cluster] = {"reservation", "node_pool", "firewall"}
        self.zones[cluster] = zones
        self.counts[cluster] = variables["broker_count"]
        if self.kube is not None:
            self.kube.nodes_made(cluster, variables["broker_count"])
        emit(f"Apply complete! Resources: {3 + len(zones)} added, 0 changed, 0 destroyed.")
        return {"zones": zones, "node_pool": f"cm-{cluster}", "brokers_per_zone": variables["broker_count"] // len(zones),
                "reservations": {zone: f"cm-{cluster}-brokers" for zone in zones}}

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
        self.consoles, self.console_address, self.rpk_result = {}, "198.51.100.9", None
        # The internal load balancer for API callers: its Service as last applied, the address it is given, and
        # ways for a test to make Kubernetes refuse.
        self.api_service_body, self.api_address, self.api_fail, self.api_read_fail = None, "10.3.0.50", None, None
        # Brokers as Redpanda sees them: pod -> {node_id, membership_status, left}. A broker whose pod is gone
        # stays a member until it is decommissioned.
        self.members, self.spare_nodes, self._seq, self.departed = {}, {}, {}, {}
        self.drain_polls, self.drain_stuck = 2, False

    async def apply_api_service(self, ns, service):
        self.calls.append(("apply_api_service", ns))
        if self.api_fail:
            raise RuntimeError(self.api_fail)
        self.api_service_body = service

    async def api_service(self, ns):
        if self.api_read_fail:
            raise RuntimeError(self.api_read_fail)
        body = self.api_service_body
        if body is None:
            return {"exists": False, "address": None, "ranges": []}
        return {"exists": True, "address": self.api_address, "ranges": list(body["spec"]["loadBalancerSourceRanges"])}

    async def apply_console(self, ns, console, service):
        self.calls.append(("apply_console", ns))
        self.consoles[ns] = {"console": console, "service": service}

    async def delete_console(self, ns):
        self.calls.append(("delete_console", ns))
        self.consoles.pop(ns, None)

    async def console(self, ns):
        found = self.consoles.get(ns)
        if found is None:
            return {"exists": False, "address": None}
        return {"exists": True, "address": self.console_address if found["service"] else None}

    async def rpk(self, ns, pod, args, timeout_s):
        self.calls.append(("rpk", ns, pod, list(args)))
        if self.rpk_result is not None:
            return self.rpk_result
        if list(args[:3]) == ["cluster", "partitions", "unsafe-recover"]:
            ids = {int(i) for i in args[args.index("--from-nodes") + 1].split(",")}
            for m in self._members(ns).values():
                if m["node_id"] in ids:
                    m["recovered"] = True
            return 0, "Successfully queued the recovery plan.\n"
        return 0, f"(stand-in) rpk {' '.join(args)}\nNo real cluster is behind this local run.\n"

    async def ensure_namespace(self, ns):
        self.calls.append(("ensure_namespace", ns))
        self.namespaces.add(ns)

    async def get_redpanda(self, ns):
        return self.resources.get(ns)

    async def apply_redpanda(self, ns, body):
        self.calls.append(("apply_redpanda", ns))
        self.resources[ns] = body
        if self.auto and ns in self.statuses:      # a change to a cluster that is up: the operator scales it
            self._scale(ns, body["spec"]["clusterSpec"]["statefulset"]["replicas"])

    def _scale(self, ns, replicas):
        from kube import BrokerInfo
        cluster, status = ns[3:], self.statuses[ns]
        for gone in status.brokers[replicas:]:
            self.spare_nodes.setdefault(cluster, set()).add(gone.node)
            self.departed.get(ns, set()).discard(gone.pod)     # a later pod of this name is a new broker
        del status.brokers[replicas:]
        zone = status.brokers[0].zone if status.brokers else "us-central1-c"
        for i in range(len(status.brokers), replicas):
            n = self._seq[cluster] = self._seq.get(cluster, 100) + 1
            status.brokers.append(BrokerInfo(f"redpanda-{i}", True, f"gke-cm-{cluster}-{n}", f"10.2.0.{n}", f"10.72.{n}.5", zone))
        status.nodes_ready = status.brokers_ready = status.brokers_total = len(status.brokers)

    def _members(self, ns):
        """Bring the member list in line with the pods: a new pod joins as a new broker with a new ID."""
        members, status = self.members.setdefault(ns, {}), self.statuses.get(ns)
        for b in (status.brokers if status else []):
            if b.pod not in members and b.pod not in self.departed.get(ns, ()):
                self._seq[ns] = self._seq.get(ns, 0) + 1
                members[b.pod] = {"node_id": self._seq[ns], "membership_status": "active", "left": 0}
        return members

    def member_of(self, ns, pod):
        return self._members(ns)[pod]["node_id"]

    async def admin(self, ns, ip, method, path):
        """The parts of Redpanda's admin API the operations use."""
        self.calls.append(("admin", method, path))
        members, status = self._members(ns), self.statuses.get(ns)
        alive = {b.pod for b in status.brokers} if status else set()
        if (method, path) == ("GET", "/v1/brokers"):
            return [{"node_id": m["node_id"], "membership_status": m["membership_status"], "is_alive": pod in alive,
                     "internal_rpc_address": f"{pod}.redpanda.{ns}.svc.cluster.local."} for pod, m in members.items()]
        node_id = int(path.split("/")[3])
        pod = next((p for p, m in members.items() if m["node_id"] == node_id), None)
        if pod is None:
            raise RuntimeError(f"admin API: 404 broker {node_id} not found")
        m = members[pod]
        if method == "PUT":
            if m["membership_status"] != "draining":
                m["membership_status"], m["left"] = "draining", self.drain_polls
            return None
        # GET .../decommission. A live broker's replicas move off it; a dead broker's only once they are recovered.
        if (pod in alive and not self.drain_stuck) or m.get("recovered"):
            m["left"] -= 1
        if m["left"] <= 0 and m["membership_status"] == "draining":
            del members[pod]
            if pod in alive:
                self.departed.setdefault(ns, set()).add(pod)   # still running, but no longer part of the cluster
            return {"finished": True, "replicas_left": 0, "partitions": []}
        return {"finished": False, "replicas_left": m["left"] * 10, "partitions": []}

    async def nodes(self, cluster):
        status = self.statuses.get(f"cm-{cluster}")
        return [b.node for b in (status.brokers if status else [])] + sorted(self.spare_nodes.get(cluster, ()))

    async def delete_claim(self, ns, pod):
        self.calls.append(("delete_claim", ns, pod))

    async def claim_volumes_left(self, ns, pod):
        return 0

    async def delete_claim_volumes(self, ns, pod):
        self.calls.append(("delete_claim_volumes", ns, pod))

    async def delete_redpanda(self, ns):
        self.calls.append(("delete_redpanda", ns))
        self.resources.pop(ns, None)
        self.members.pop(ns, None)
        self.departed.pop(ns, None)
        self.spare_nodes.pop(ns[3:], None)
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
        self.consoles.pop(ns, None)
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
                self.ready(ns, cluster, brokers_total, zone=self.terraform.zones.get(cluster, ["us-central1-c"])[0])
            else:
                return ClusterStatus(brokers_total if self.held(cluster) else 0, 0, brokers_total, 0, [])
        return self.statuses.get(ns) or ClusterStatus(0, 0, brokers_total, 0, [])

    def nodes_made(self, cluster, count):
        """Terraform resized the pool of a cluster that is up: its nodes join, with or without a broker yet."""
        status = self.statuses.get(f"cm-{cluster}")
        if self.auto and status is not None and status.brokers:
            status.nodes_ready = count

    def held(self, cluster):
        return bool(self.terraform and self.terraform.held.get(cluster))

    terraform = None   # set for auto mode, so nodes exist only while Terraform holds them

    async def versions(self):
        return {"kubernetes_version": "v1.35.8-gke.fake", "operator_image": "redpanda-operator:v26.3.1"}


class FakeCloud:
    """Stands in for deleting one machine of a node pool."""

    def __init__(self, kube=None):
        self.kube, self.deleted, self.fail = kube, [], None
        self.zones = []     # the zone each deletion was asked for in

    async def delete_node(self, settings, zone, node, emit, provider_id=None):
        self.deleted.append(node)
        self.zones.append(zone)
        if self.fail:
            raise RuntimeError(self.fail)
        emit(f"{node}: deleted from its instance group")
        if self.kube is not None:
            for spare in self.kube.spare_nodes.values():
                spare.discard(node)
