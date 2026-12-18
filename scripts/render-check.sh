#!/usr/bin/env bash
# Render the Redpanda resource for two definitions and check that the pinned
# redpanda chart accepts each clusterSpec as its values (which is what the
# operator does with it), exposes exactly one NodePort (the cluster's), pins
# the brokers to the cluster's own node pool, sets each broker's rack to its
# node's zone and renders no TLS resources.
# Needs helm and the redpanda chart repo; touches no cluster.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHART_VERSION="26.3.1"
PY="${PY:-$ROOT/.venv/bin/python}"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
fail() { echo "render-check: $1" >&2; exit 1; }

check() { # check <name> <machine> <brokers> <disks> <port>
  local name=$1 machine=$2 brokers=$3 disks=$4 port=$5
  ( cd "$ROOT/backend" && "$PY" - "$name" "$machine" "$brokers" "$disks" "$port" > "$WORK/values.json" ) <<'PY'
import json, sys
from render import redpanda_resource
from schemas import ClusterDefinition
name, machine, brokers, disks, port = sys.argv[1:]
d = ClusterDefinition(name=name, machine_type=machine, brokers=int(brokers), disks=int(disks),
                      zones=["any"], redpanda_version="v26.3.1", cluster_properties={"default_topic_replications": 1})
cr, ignored = redpanda_resource(d, d.derived(), int(port))
assert ignored == []
print(json.dumps(cr["spec"]["clusterSpec"]))
PY
  helm template redpanda redpanda/redpanda --version "$CHART_VERSION" --namespace "cm-$name" \
    -f "$WORK/values.json" > "$WORK/chart.yaml"
  grep -q "\\\\\"address\\\\\":\\\\\"\$HOST_IP_ADDRESS\\\\\",\\\\\"name\\\\\":\\\\\"default\\\\\",\\\\\"port\\\\\":$port" "$WORK/chart.yaml" \
    || fail "$name: the external Kafka listener does not advertise \$HOST_IP_ADDRESS:$port"
  grep -q "cluster-manager/cluster: $name" "$WORK/chart.yaml" || fail "$name: no nodeSelector for the cluster's pool"
  grep -A4 'tolerations:' "$WORK/chart.yaml" | grep -q 'key: cluster-manager/cluster' || fail "$name: no toleration for the cluster's pool"
  grep -q "replicas: $brokers" "$WORK/chart.yaml" || fail "$name: the StatefulSet does not have $brokers replicas"
  [ "$(grep -c 'nodePort:' "$WORK/chart.yaml")" -eq 1 ] || fail "$name: expected exactly one NodePort, got: $(grep 'nodePort:' "$WORK/chart.yaml" | tr -s ' ' | tr '\n' ';')"
  grep -q "nodePort: $port" "$WORK/chart.yaml" || fail "$name: Kafka NodePort $port is not exposed"
  if grep -q -E '^kind: (Certificate|Issuer)' "$WORK/chart.yaml"; then fail "$name: cert-manager resources rendered although TLS is off"; fi
  grep -q '^kind: ServiceMonitor' "$WORK/chart.yaml" || fail "$name: no ServiceMonitor rendered"
  # Rack awareness: on for the cluster, each broker's rack read from its node's zone label, and the
  # permission to read its node.
  grep -q '"enable_rack_awareness":"true"' "$WORK/chart.yaml" || fail "$name: enable_rack_awareness is not set to true"
  grep -q "grep '\"topology.kubernetes.io/zone\"'" "$WORK/chart.yaml" || fail "$name: the brokers' rack is not read from the node's zone label"
  grep -q 'redpanda config set redpanda.rack' "$WORK/chart.yaml" || fail "$name: no broker rack is set"
  grep -q "name: redpanda-cm-$name-rack-awareness" "$WORK/chart.yaml" || fail "$name: no rack-awareness ClusterRole for reading nodes"
  echo "render-check: OK ($name: $brokers x $machine, $disks disks, port $port)"
}

check t1 n2d-standard-16 3 4 31100
check solo n2d-standard-8 1 1 31101
