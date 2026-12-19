"""Kubernetes: the namespace and Redpanda resource of each cluster, and what is running."""
import asyncio
import functools
import re
from dataclasses import asdict, dataclass, field

from render import POOL_LABEL, ZONE_LABEL

ADMIN_PORT = 9644
BROKER_SELECTOR = "app.kubernetes.io/component=redpanda-statefulset"
CRD = dict(group="cluster.redpanda.com", version="v1alpha2", plural="redpandas")
CONSOLE_CRD = dict(group="cluster.redpanda.com", version="v1alpha2", plural="consoles")
RESOURCE_NAME = "redpanda"
BROKER_CONTAINER = "redpanda"
MAX_OUTPUT = 256 * 1024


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
    held_down: list = field(default_factory=list)    # the cluster's machines cordoned to fail a broker on purpose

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
        held_down=sorted(name for name, n in mine.items() if n.get("spec", {}).get("unschedulable")),
    )


def seed_brokers(status, nodeport):
    """Node internal IPs at the cluster's Kafka NodePort, for a client's bootstrap list."""
    return ",".join(f"{b.node_ip}:{nodeport}" for b in status.brokers if b.node_ip)


def scrape_targets(status):
    """Broker pod IPs at the admin port, for an external Prometheus."""
    return ",".join(f"{b.pod_ip}:{ADMIN_PORT}" for b in status.brokers if b.pod_ip)


def exit_code(status):
    """The exit code in the status object Kubernetes sends when an exec'd command ends."""
    if status.get("status") == "Success":
        return 0
    for cause in status.get("details", {}).get("causes", []):
        if cause.get("reason") == "ExitCode":
            return int(cause["message"])
    return None


async def admin_call(ip, method, path, transport=None):
    """One call to Redpanda's admin API on a broker pod. Returns the reply's JSON, or None when it has no body.

    Clusters here run without TLS or authentication on the admin port. A broker that is not the controller
    leader may answer with a redirect to the one that is, so redirects are followed.
    """
    import httpx
    async with httpx.AsyncClient(transport=transport, timeout=30, follow_redirects=True) as http:
        reply = await http.request(method, f"http://{ip}:{ADMIN_PORT}{path}")
    if reply.status_code >= 300:
        try:
            reason = reply.json().get("message", reply.text)
        except Exception:
            reason = reply.text
        raise RuntimeError(f"admin API {method} {path}: {reply.status_code} {str(reason)[:300]}")
    return reply.json() if reply.content else None


def claims_of(names, pod):
    """The volume claims of one pod: a StatefulSet names them <template>-<pod>."""
    return [n for n in names if n.endswith(f"-{pod}")]


MANAGED_BY = ("app.kubernetes.io/managed-by", "cluster-manager")


class NotOurs(RuntimeError):
    """A namespace with a cluster's name exists but this tool did not create it. It is never touched."""


def check_namespace(ns):
    """Raise unless the namespace (a plain dict) was made by this tool and is not on its way out."""
    meta = ns["metadata"]
    if meta.get("labels", {}).get(MANAGED_BY[0]) != MANAGED_BY[1]:
        raise NotOurs(f"namespace {meta['name']} already exists and was not created by the cluster manager; "
                      "it is left alone. Use another cluster name or remove that namespace yourself.")
    if meta.get("deletionTimestamp"):
        raise RuntimeError(f"namespace {meta['name']} is still being deleted; retry in a minute")


def own_namespace(mount="/var/run/secrets/kubernetes.io/serviceaccount/namespace"):
    """The namespace this app runs in: the pod's own, or the chart's default where there is no pod (local runs, tests)."""
    try:
        with open(mount) as f:
            return f.read().strip() or "cluster-manager"
    except OSError:
        return "cluster-manager"


async def _sync(func, *args, **kwargs):
    return await asyncio.get_running_loop().run_in_executor(None, functools.partial(func, *args, **kwargs))


def ingress_address(service):
    """Where a LoadBalancer Service can be reached from outside, once it has been given an address.
    GCP assigns an IP; AWS assigns a DNS name and no IP."""
    if service is None or not service.status.load_balancer:
        return None
    ingress = service.status.load_balancer.ingress or []
    return (ingress[0].ip or ingress[0].hostname) if ingress else None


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
            MANAGED_BY[0]: MANAGED_BY[1],
            # The host-tuning init container in each broker pod is privileged.
            "pod-security.kubernetes.io/enforce": "privileged",
        }}}
        try:
            await _sync(self.core.create_namespace, body)
        except self._client.ApiException as e:
            if e.status != 409:
                raise
            check_namespace(self._plain(await _sync(self.core.read_namespace, ns)))

    async def _ours(self, ns):
        """True if the namespace exists and this tool made it; False if it does not exist. Raises NotOurs otherwise."""
        found = await self._ignore_missing(self.core.read_namespace, ns)
        if found is None:
            return False
        meta = self._plain(found)["metadata"]
        if meta.get("labels", {}).get(MANAGED_BY[0]) != MANAGED_BY[1]:
            raise NotOurs(f"namespace {ns} was not created by the cluster manager; it is left alone")
        return True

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
        if not await self._ours(ns):
            return
        await self._ignore_missing(self.custom.delete_namespaced_custom_object, namespace=ns, name=RESOURCE_NAME, **CRD)

    async def delete_pvcs(self, ns):
        if not await self._ours(ns):
            return
        await self._ignore_missing(self.core.delete_collection_namespaced_persistent_volume_claim, ns)

    async def delete_namespace(self, ns):
        if not await self._ours(ns):
            return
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

    async def admin(self, ns, ip, method, path):
        return await admin_call(ip, method, path)

    async def nodes(self, cluster):
        """Names of the cluster's nodes in the host cluster, with or without a broker on them."""
        found = await _sync(self.core.list_node, label_selector=f"{POOL_LABEL}={cluster}")
        return [n.metadata.name for n in found.items]

    async def cordon(self, cluster, node, on):
        """Cordon or uncordon one of the cluster's own machines. Any other node is refused."""
        found = self._plain(await _sync(self.core.read_node, node))
        if found["metadata"].get("labels", {}).get(POOL_LABEL) != cluster:
            raise RuntimeError(f"{node} is not a machine of {cluster}, so it is left alone")
        await _sync(self.core.patch_node, node, {"spec": {"unschedulable": bool(on)}})

    async def delete_pod(self, ns, pod):
        """Delete one broker pod of the cluster's own namespace; its StatefulSet makes it again."""
        if not await self._ours(ns):
            raise RuntimeError(f"namespace {ns} does not exist")
        await self._ignore_missing(self.core.delete_namespaced_pod, pod, ns)

    async def _claims(self, ns, pod):
        found = await self._ignore_missing(self.core.list_namespaced_persistent_volume_claim, ns)
        return claims_of([c.metadata.name for c in found.items] if found is not None else [], pod)

    async def _claim_volumes(self, ns, pod):
        volumes = await _sync(self.core.list_persistent_volume)
        return [v.metadata.name for v in volumes.items if v.spec.claim_ref and v.spec.claim_ref.namespace == ns
                and claims_of([v.spec.claim_ref.name], pod)]

    async def delete_claim(self, ns, pod):
        """Delete the volume claims a removed broker pod left behind."""
        if not await self._ours(ns):
            return
        for name in await self._claims(ns, pod):
            await self._ignore_missing(self.core.delete_namespaced_persistent_volume_claim, name, ns)

    async def claim_volumes_left(self, ns, pod):
        return len(await self._claim_volumes(ns, pod))

    async def delete_claim_volumes(self, ns, pod):
        for name in await self._claim_volumes(ns, pod):
            await self._ignore_missing(self.core.patch_persistent_volume, name, {"metadata": {"finalizers": None}})
            await self._ignore_missing(self.core.delete_persistent_volume, name)

    async def apply_console(self, ns, console, service):
        """Create or update the Console resource, and the public Service (removed when service is None)."""
        name = console["metadata"]["name"]
        current = await self._ignore_missing(self.custom.get_namespaced_custom_object, namespace=ns, name=name, **CONSOLE_CRD)
        if current is None:
            await _sync(self.custom.create_namespaced_custom_object, namespace=ns, body=console, **CONSOLE_CRD)
        else:
            body = {**console, "metadata": {**console["metadata"], "resourceVersion": current["metadata"]["resourceVersion"]}}
            await _sync(self.custom.replace_namespaced_custom_object, namespace=ns, name=name, body=body, **CONSOLE_CRD)
        from render import CONSOLE_PUBLIC_SERVICE
        if service is None:
            await self._ignore_missing(self.core.delete_namespaced_service, CONSOLE_PUBLIC_SERVICE, ns)
        elif await self._ignore_missing(self.core.read_namespaced_service, CONSOLE_PUBLIC_SERVICE, ns) is None:
            await _sync(self.core.create_namespaced_service, ns, service)
        else:
            await _sync(self.core.patch_namespaced_service, CONSOLE_PUBLIC_SERVICE, ns, service)

    async def delete_console(self, ns):
        if not await self._ours(ns):
            return
        from render import CONSOLE_NAME, CONSOLE_PUBLIC_SERVICE
        await self._ignore_missing(self.core.delete_namespaced_service, CONSOLE_PUBLIC_SERVICE, ns)
        await self._ignore_missing(self.custom.delete_namespaced_custom_object, namespace=ns, name=CONSOLE_NAME, **CONSOLE_CRD)

    async def console(self, ns):
        """Whether the namespace has a Console, and the outside address of its load balancer once one is assigned."""
        from render import CONSOLE_NAME, CONSOLE_PUBLIC_SERVICE
        found = await self._ignore_missing(self.custom.get_namespaced_custom_object, namespace=ns, name=CONSOLE_NAME, **CONSOLE_CRD)
        service = await self._ignore_missing(self.core.read_namespaced_service, CONSOLE_PUBLIC_SERVICE, ns)
        return {"exists": found is not None, "address": ingress_address(service)}

    async def apply_api_service(self, ns, service):
        """Create or update the internal load balancer in front of this app's API, or remove it (service is None).
        A Service of that name this app did not make is never touched."""
        from render import API_SERVICE, MANAGED_BY
        current = await self._ignore_missing(self.core.read_namespaced_service, API_SERVICE, ns)
        if current is not None and not all((current.metadata.labels or {}).get(k) == v for k, v in MANAGED_BY.items()):
            raise NotOurs(f"service {ns}/{API_SERVICE} already exists and was not created by the cluster manager; it is left alone")
        if service is None:
            if current is not None:
                await self._ignore_missing(self.core.delete_namespaced_service, API_SERVICE, ns)
        elif current is None:
            await _sync(self.core.create_namespaced_service, ns, service)
        else:
            await _sync(self.core.patch_namespaced_service, API_SERVICE, ns, service)

    async def api_service(self, ns):
        """The internal load balancer as it is now: whether it exists, its address once assigned, and the ranges it admits."""
        from render import API_SERVICE
        service = await self._ignore_missing(self.core.read_namespaced_service, API_SERVICE, ns)
        ranges = list(service.spec.load_balancer_source_ranges or []) if service is not None else []
        return {"exists": service is not None, "address": ingress_address(service), "ranges": ranges}

    async def rpk(self, ns, pod, args, timeout_s):
        """Run `rpk <args>` in a broker pod, where rpk is already set up for the cluster. Returns (exit code, output)."""
        return await _sync(self._exec, ns, pod, ["rpk", *args], timeout_s)

    def _exec(self, ns, pod, command, timeout_s):
        import json
        import time
        from kubernetes.stream import stream
        from websocket import ABNF, WebSocketConnectionClosedException, WebSocketTimeoutException
        # A client of its own: stream() swaps the client's request method while it runs.
        api = self._client.CoreV1Api(self._client.ApiClient())
        resp = stream(api.connect_get_namespaced_pod_exec, pod, ns, command=command, container=BROKER_CONTAINER,
                      stderr=True, stdin=False, stdout=True, tty=False, _preload_content=False)
        # Frames are read here, not with the client's update(): that polls the raw socket and so misses frames
        # already decrypted and buffered, which left finished commands looking as if they were still running.
        sock = resp.sock
        sock.settimeout(1)
        chunks, size, code, note, deadline = [], 0, None, "", time.monotonic() + timeout_s
        try:
            while True:
                if time.monotonic() > deadline:
                    note = (f"\n[stopped after {timeout_s:.0f} s. Commands that wait for input or run until "
                            "interrupted cannot be used here.]\n")
                    break
                try:
                    op_code, frame = sock.recv_data_frame(True)
                except WebSocketTimeoutException:
                    continue
                except WebSocketConnectionClosedException:
                    break
                if op_code == ABNF.OPCODE_CLOSE:
                    break
                if op_code not in (ABNF.OPCODE_BINARY, ABNF.OPCODE_TEXT) or len(frame.data) < 2:
                    continue
                channel, text = frame.data[0], frame.data[1:].decode("utf-8", "replace")
                if channel in (1, 2):                 # stdout, stderr
                    chunks.append(text)
                    size += len(text)
                    if size > MAX_OUTPUT:
                        note = f"\n[stopped: more than {MAX_OUTPUT // 1024} KB of output]\n"
                        break
                elif channel == 3:                    # the command's final status
                    code = exit_code(json.loads(text))
                    break
        finally:
            resp.close()
        return code, "".join(chunks)[:MAX_OUTPUT] + note

    async def versions(self):
        version = await _sync(self._client.VersionApi().get_code)
        deployments = await _sync(self.apps.list_deployment_for_all_namespaces, label_selector="app.kubernetes.io/name=operator")
        image = next((d.spec.template.spec.containers[0].image for d in deployments.items), None)
        return {"kubernetes_version": version.git_version, "operator_image": image}
