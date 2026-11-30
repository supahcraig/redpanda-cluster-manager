"""Kubernetes: the namespace and Redpanda resource of each cluster, and what is running."""
import asyncio
import functools
import re
from dataclasses import asdict, dataclass, field

from render import POOL_LABEL

ADMIN_PORT = 9644
BROKER_SELECTOR = "app.kubernetes.io/component=redpanda-statefulset"
ZONE_LABEL = "topology.kubernetes.io/zone"
CRD = dict(group="cluster.redpanda.com", version="v1alpha2", plural="redpandas")
RESOURCE_NAME = "redpanda"


@dataclass
class BrokerInfo:
    pod: str
    ready: bool
    node: str | None
    node_ip: str | None
    pod_ip: str | None
    zone: str | None     # read from the node the broker runs on, not from the definition


@dataclass
class ClusterStatus:
    nodes_ready: int
    brokers_ready: int
    brokers_total: int
    pvcs_pending: int
    brokers: list = field(default_factory=list)

    def as_dict(self):
        return asdict(self)


def _ordinal(name):
    m = re.search(r"-(\d+)$", name)
    return int(m.group(1)) if m else 0


def _node_ready(node):
    return any(c.get("type") == "Ready" and c.get("status") == "True"
               for c in node.get("status", {}).get("conditions", []))


def _internal_ip(node):
    for a in node.get("status", {}).get("addresses", []):
        if a.get("type") == "InternalIP":
            return a.get("address")
    return None


def summarise(pods, pvcs, nodes, cluster, brokers_total):
    """Build a ClusterStatus from API objects (as plain dicts)."""
    mine = {n["metadata"]["name"]: n for n in nodes
            if n["metadata"].get("labels", {}).get(POOL_LABEL) == cluster}
    brokers = []
    for p in sorted(pods, key=lambda p: _ordinal(p["metadata"]["name"])):
        statuses = p.get("status", {}).get("containerStatuses") or []
        node_name = p.get("spec", {}).get("nodeName")
        node = mine.get(node_name) if node_name else None
        brokers.append(BrokerInfo(
            pod=p["metadata"]["name"],
            ready=bool(statuses) and all(s.get("ready") for s in statuses),
            node=node_name,
            node_ip=_internal_ip(node) if node else None,
            pod_ip=p.get("status", {}).get("podIP"),
            zone=node["metadata"].get("labels", {}).get(ZONE_LABEL) if node else None,
        ))
    return ClusterStatus(
        nodes_ready=sum(1 for n in mine.values() if _node_ready(n)),
        brokers_ready=sum(1 for b in brokers if b.ready),
        brokers_total=brokers_total,
        pvcs_pending=sum(1 for c in pvcs if c.get("status", {}).get("phase") == "Pending"),
        brokers=brokers,
    )


def seed_brokers(status, nodeport):
    """Node internal IPs at the cluster's Kafka NodePort, for a client's bootstrap list."""
    return ",".join(f"{b.node_ip}:{nodeport}" for b in status.brokers if b.node_ip)


def scrape_targets(status):
    """Broker pod IPs at the admin port, for an external Prometheus."""
    return ",".join(f"{b.pod_ip}:{ADMIN_PORT}" for b in status.brokers if b.pod_ip)


async def _sync(func, *args, **kwargs):
    return await asyncio.get_running_loop().run_in_executor(None, functools.partial(func, *args, **kwargs))


class Kube:
    """The real cluster, through the in-cluster service account."""

    def __init__(self):
        from kubernetes import client, config
        config.load_incluster_config()
        self._client = client
        self.core, self.apps, self.custom = client.CoreV1Api(), client.AppsV1Api(), client.CustomObjectsApi()
        self._plain = client.ApiClient().sanitize_for_serialization

    async def _ignore_missing(self, func, *args, **kwargs):
        try:
            return await _sync(func, *args, **kwargs)
        except self._client.ApiException as e:
            if e.status != 404:
                raise
            return None

    async def ensure_namespace(self, ns):
        body = {"metadata": {"name": ns, "labels": {
            "app.kubernetes.io/managed-by": "cluster-manager",
            # The host-tuning init container in each broker pod is privileged.
            "pod-security.kubernetes.io/enforce": "privileged",
        }}}
        try:
            await _sync(self.core.create_namespace, body)
        except self._client.ApiException as e:
            if e.status != 409:
                raise

    async def get_redpanda(self, ns):
        return await self._ignore_missing(self.custom.get_namespaced_custom_object, namespace=ns, name=RESOURCE_NAME, **CRD)

    async def apply_redpanda(self, ns, body):
        current = await self.get_redpanda(ns)
        if current is None:
            await _sync(self.custom.create_namespaced_custom_object, namespace=ns, body=body, **CRD)
        else:
            body = {**body, "metadata": {**body["metadata"], "resourceVersion": current["metadata"]["resourceVersion"]}}
            await _sync(self.custom.replace_namespaced_custom_object, namespace=ns, name=RESOURCE_NAME, body=body, **CRD)

    async def delete_redpanda(self, ns):
        await self._ignore_missing(self.custom.delete_namespaced_custom_object, namespace=ns, name=RESOURCE_NAME, **CRD)

    async def delete_pvcs(self, ns):
        await self._ignore_missing(self.core.delete_collection_namespaced_persistent_volume_claim, ns)

    async def delete_namespace(self, ns):
        await self._ignore_missing(self.core.delete_namespace, ns)

    async def _volumes(self, ns):
        volumes = await _sync(self.core.list_persistent_volume)
        return [v.metadata.name for v in volumes.items if v.spec.claim_ref and v.spec.claim_ref.namespace == ns]

    async def volumes_left(self, ns):
        """PersistentVolumes that still belong to the namespace's claims."""
        return len(await self._volumes(ns))

    async def delete_volumes(self, ns):
        """Remove leftover PersistentVolume objects. Their data lives on local SSDs and goes with the nodes."""
        for name in await self._volumes(ns):
            await self._ignore_missing(self.core.patch_persistent_volume, name, {"metadata": {"finalizers": None}})
            await self._ignore_missing(self.core.delete_persistent_volume, name)

    async def status(self, ns, cluster, brokers_total):
        pods = await self._ignore_missing(self.core.list_namespaced_pod, ns, label_selector=BROKER_SELECTOR)
        pvcs = await self._ignore_missing(self.core.list_namespaced_persistent_volume_claim, ns)
        nodes = await _sync(self.core.list_node, label_selector=f"{POOL_LABEL}={cluster}")
        items = lambda r: self._plain(r).get("items", []) if r is not None else []
        return summarise(items(pods), items(pvcs), items(nodes), cluster, brokers_total)

    async def versions(self):
        version = await _sync(self._client.VersionApi().get_code)
        deployments = await _sync(self.apps.list_deployment_for_all_namespaces, label_selector="app.kubernetes.io/name=operator")
        image = next((d.spec.template.spec.containers[0].image for d in deployments.items), None)
        return {"kubernetes_version": version.git_version, "operator_image": image}
