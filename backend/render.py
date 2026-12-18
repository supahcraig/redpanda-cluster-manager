"""Build a cluster's Redpanda resource from its definition."""
import copy
import os

import yaml

POOL_LABEL = "cluster-manager/cluster"   # node label and taint key of a cluster's node pool
ZONE_LABEL = "topology.kubernetes.io/zone"   # the zone a node is in, as the cloud labels it; each broker's rack
STORAGE_CLASS = "csi-driver-lvm-striped-xfs"
_TEMPLATE = os.path.join(os.path.dirname(__file__), "templates", "redpanda.yaml")
_MISSING = object()


def namespace(name):
    return f"cm-{name}"


def _merge(base, extra):
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)


def _get(tree, path):
    for key in path:
        if not isinstance(tree, dict) or key not in tree:
            return _MISSING
        tree = tree[key]
    return tree


def _set(tree, path, value):
    for key in path[:-1]:
        if not isinstance(tree.get(key), dict):
            tree[key] = {}
        tree = tree[key]
    tree[path[-1]] = value


def managed_fields(defn, derived, nodeport):
    """The fields the tool owns. An override can never change them."""
    cores = defn.cores or derived.cores
    memory = defn.memory_gi or derived.memory_gi
    pod = ("statefulset", "podTemplate", "spec")
    return {
        ("image", "tag"): defn.redpanda_version,
        ("statefulset", "replicas"): defn.brokers,
        pod + ("nodeSelector",): {POOL_LABEL: defn.name},
        pod + ("tolerations",): [{"key": POOL_LABEL, "operator": "Equal", "value": defn.name, "effect": "NoSchedule"}],
        ("resources", "cpu", "cores"): cores,
        ("resources", "memory", "container", "max"): f"{memory}Gi",
        ("storage", "persistentVolume", "size"): f"{derived.pvc_gi}Gi",
        ("storage", "persistentVolume", "storageClass"): STORAGE_CLASS,
        ("tls", "enabled"): False,
        # A broker's rack is its node's zone, set without anyone asking; an override cannot turn it off.
        ("rackAwareness", "enabled"): True,
        ("rackAwareness", "nodeAnnotation"): ZONE_LABEL,
        ("auth", "sasl", "enabled"): False,
        ("external", "enabled"): True,
        ("external", "type"): "NodePort",
        ("listeners", "kafka", "external", "default", "advertisedPorts"): [nodeport],
    }


def redpanda_resource(defn, derived, nodeport):
    """Return (resource, ignored): the resource and the override paths a managed field replaced."""
    with open(_TEMPLATE) as f:
        cr = yaml.safe_load(f)
    cr["metadata"]["namespace"] = namespace(defn.name)
    spec = cr["spec"]["clusterSpec"]
    _merge(spec.setdefault("config", {}).setdefault("cluster", {}), defn.cluster_properties)
    _merge(spec, defn.overrides)
    ignored = []
    for path, value in managed_fields(defn, derived, nodeport).items():
        asked = _get(defn.overrides, path)
        if asked is not _MISSING and asked != value:
            ignored.append(".".join(path))
        _set(spec, path, copy.deepcopy(value))
    return cr, sorted(ignored)


def to_yaml(resource):
    return yaml.safe_dump(resource, sort_keys=False, default_flow_style=False)


# --- Redpanda Console, one per cluster ---

CONSOLE_LABEL = "cluster-manager/console"   # on the Console pods, so this tool's Service can select them
CONSOLE_NAME = "console"
CONSOLE_PUBLIC_SERVICE = "console-public"
CONSOLE_TARGET_PORT = 8080
CONSOLE_FIRST_PORT = 9000


def console_port(nodeport):
    """The port of a cluster's Console on the UI's address: one per cluster, following its Kafka NodePort."""
    import ports
    return CONSOLE_FIRST_PORT + (nodeport - ports.FIRST)


def console_resource(name):
    """The operator's Console resource, connected to the cluster's Redpanda resource in the same namespace."""
    return {
        "apiVersion": "cluster.redpanda.com/v1alpha2", "kind": "Console",
        "metadata": {"name": CONSOLE_NAME},
        "spec": {
            "cluster": {"clusterRef": {"name": "redpanda"}},
            "podLabels": {CONSOLE_LABEL: name},
            "service": {"type": "ClusterIP", "port": CONSOLE_TARGET_PORT, "targetPort": CONSOLE_TARGET_PORT},
        },
    }


def console_service(name, nodeport, address, allowed_cidrs):
    """A load balancer for the Console on the UI's address, open only to the allowed ranges. None when there are none."""
    if not allowed_cidrs:
        return None
    spec = {
        "type": "LoadBalancer",
        "loadBalancerSourceRanges": list(allowed_cidrs),
        "selector": {CONSOLE_LABEL: name},
        "ports": [{"name": "http", "port": console_port(nodeport), "targetPort": CONSOLE_TARGET_PORT}],
    }
    if address:
        spec["loadBalancerIP"] = address
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": CONSOLE_PUBLIC_SERVICE}, "spec": spec}


API_SERVICE = "cluster-manager-api"
APP_SELECTOR, APP_PORT, APP_TARGET_PORT = {"app": "cluster-manager"}, 80, 8000     # as charts/cluster-manager runs the app
MANAGED_BY = {"app.kubernetes.io/managed-by": "cluster-manager"}


def api_service(cidrs, internal_annotations):
    """An internal load balancer in front of this app's own API, open only to the callers' ranges. None when
    there are none: a load balancer with no source ranges admits everyone."""
    ranges = sorted(set(cidrs))
    if not ranges:
        return None
    if not internal_annotations:
        raise ValueError("this cloud has no way to make a load balancer internal, so the API is not given one")
    if any(r.endswith("/0") for r in ranges):
        raise ValueError("a /0 range would open the API to every address")
    return {
        "apiVersion": "v1", "kind": "Service",
        "metadata": {"name": API_SERVICE, "labels": dict(MANAGED_BY), "annotations": dict(internal_annotations)},
        "spec": {
            "type": "LoadBalancer",
            "loadBalancerSourceRanges": ranges,
            "selector": dict(APP_SELECTOR),
            "ports": [{"name": "http", "port": APP_PORT, "targetPort": APP_TARGET_PORT}],
        },
    }


# The dashboard the install ships (terraform/platform/dashboards/redpanda-ops.json) and its cluster variable.
GRAFANA_DASHBOARD_UID = "FejE4c6nz"
GRAFANA_CLUSTER_VARIABLE = "self_managed_cluster"


def grafana_dashboard_url(grafana, name):
    """Grafana, opened on Redpanda's dashboard with this cluster selected."""
    return f"{grafana.rstrip('/')}/d/{GRAFANA_DASHBOARD_UID}/redpanda-ops-dashboard?var-{GRAFANA_CLUSTER_VARIABLE}={name}"
