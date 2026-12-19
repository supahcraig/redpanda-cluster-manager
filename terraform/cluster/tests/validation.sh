#!/usr/bin/env bash
# Offline checks of the per-cluster module: formatting, validity, and that bad
# input is refused at plan time with a message naming the value. No credentials
# and no API calls: the plan has no data sources, and the backend is left out.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
failures=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

terraform -chdir="$HERE" fmt -check >/dev/null 2>&1 && ok "fmt" || bad "terraform fmt -check"
cp "$HERE"/*.tf "$WORK"/ 2>/dev/null; rm -f "$WORK/backend.tf"
terraform -chdir="$WORK" init -input=false >/dev/null 2>&1 || bad "terraform init"
terraform -chdir="$WORK" validate >/dev/null 2>&1 && ok "validate" || bad "terraform validate"

# --- every machine waits for every reservation ---
# Terraform orders whole resources: an instance of one waits for all instances of what it depends on. So a path
# in the graph from a resource to the reservations means none of it is created until every zone's reservation
# exists, and a zone that refuses leaves only reservations behind.
graph="$(terraform -chdir="$WORK" graph 2>/dev/null)"
for r in google_container_node_pool.brokers google_compute_firewall.clients; do
  if echo "$graph" | python3 -c '
import re, sys
edges = {}
for a, b in re.findall(r"\"([^\"]+)\" -> \"([^\"]+)\"", sys.stdin.read()):
    edges.setdefault(a, set()).add(b)
start, goal, seen = sys.argv[1], sys.argv[2], set()
todo = [start]
while todo:
    n = todo.pop()
    if n == goal:
        sys.exit(0)
    if n not in seen:
        seen.add(n)
        todo.extend(edges.get(n, ()))
sys.exit(1)' "$r" "google_compute_reservation.brokers"; then ok "$r waits for every zone's reservation"; else bad "$r does not wait for the reservations"; fi
done

GOOD=(-var project_id=p -var region=us-central1 -var 'zones=["us-central1-c"]' -var vpc_id=projects/p/global/networks/v
      -var host_cluster=host -var host_cluster_location=us-central1-a -var cluster_name=t1 -var node_service_account=nodes@p.iam.gserviceaccount.com
      -var machine_type=n2d-standard-16 -var broker_count=3 -var local_ssd_count=4 -var kafka_nodeport=31100
      -var 'client_cidrs=["10.1.0.0/16"]')
plan() { GOOGLE_OAUTH_ACCESS_TOKEN=offline terraform -chdir="$WORK" plan -input=false -refresh=false -lock=false -no-color "${GOOD[@]}" "$@" 2>&1; }

out="$(plan)"
# 4 = the preflight check, the reservation in the one zone, the node pool and the firewall rule.
case "$out" in *"4 to add, 0 to change, 0 to destroy"*) ok "a valid definition plans a reservation, a node pool and a firewall rule";; *) bad "valid plan: $out";; esac
for want in 'cm-t1-brokers' '"cm-t1"' 'cm-t1-clients' '"31100"' '"9644"' 'cluster-manager/cluster'; do
  case "$out" in *"$want"*) ok "plan contains $want";; *) bad "plan does not contain $want";; esac
done

out="$(plan -var 'client_cidrs=[]')"
case "$out" in *"3 to add"*) ok "no client ranges means no firewall rule";; *) bad "empty client_cidrs: $out";; esac

refuse() { # refuse <description> <must contain> <-var ...>
  local what="$1" has="$2"; shift 2
  out="$(plan "$@")"
  case "$out" in *Error*"$has"*) ok "refuses $what";; *) bad "did not refuse $what (wanted \"$has\"): $(echo "$out" | tail -5)";; esac
}
refuse "another machine family" "n2-standard-16" -var machine_type=n2-standard-16
refuse "a disk count GCP does not offer" "6 local SSD" -var local_ssd_count=6
refuse "zero brokers" "broker_count" -var broker_count=0
refuse "a 21-character name" "cluster_name" -var cluster_name=aaaaaaaaaaaaaaaaaaaaa
refuse "a port outside the tool's range" "kafka_nodeport" -var kafka_nodeport=30000
refuse "a zone outside the region" "us-east1-b" -var 'zones=["us-east1-b"]'
refuse "one zone of three outside the region" "zone us-east1-b is not in region" -var 'zones=["us-central1-a","us-east1-b","us-central1-c"]'
refuse "two zones" "one entry or three" -var 'zones=["us-central1-a","us-central1-b"]'
refuse "no zone" "one entry or three" -var 'zones=[]'
refuse "a zone named twice" "more than once" -var 'zones=["us-central1-a","us-central1-a","us-central1-b"]'
refuse "three zones with a count that does not divide" "cannot be spread evenly" -var broker_count=4 -var 'zones=["us-central1-a","us-central1-b","us-central1-c"]'

# --- three zones, which the module accepts (the backend does not ask for it yet) ---
THREE=(-var 'zones=["us-central1-a","us-central1-b","us-central1-c"]' -var broker_count=6)
out="$(plan "${THREE[@]}")"
# 6 = the preflight check, a reservation in each of the three zones, one node pool and one firewall rule.
case "$out" in *"6 to add, 0 to change, 0 to destroy"*) ok "three zones plan three reservations, one node pool and one firewall rule";; *) bad "three zones: $out";; esac
for z in a b c; do
  case "$out" in *"google_compute_reservation.brokers[\"us-central1-$z\"]"*) ok "three zones: a reservation in us-central1-$z";; *) bad "three zones: no reservation in us-central1-$z";; esac
done
[ "$(echo "$out" | grep -c '"cm-t1-brokers"')" -ge 4 ] && ok "three zones: every reservation, and the pool's affinity, use one name" || bad "three zones: reservation names differ: $(echo "$out" | grep 'cm-t1-brokers')"
[ "$(echo "$out" | grep -cE '^ +[+] count += 2$')" -eq 3 ] && ok "three zones: each reservation holds 6 / 3 = 2 machines" || bad "three zones: reservation counts: $(echo "$out" | grep -E '^ +[+] count +=')"
case "$out" in *"node_count                  = 2"*) ok "three zones: the pool has 2 nodes per zone";; *) bad "three zones: node_count: $(echo "$out" | grep node_count)";; esac
case "$out" in *'"us-central1-a"'*'"us-central1-b"'*'"us-central1-c"'*) ok "three zones: the pool's node locations list every zone";; *) bad "three zones: node_locations";; esac

# --- changing the broker count of a cluster that exists ---
# Adding or removing brokers must resize the reservation and the node pool where they are. A replacement
# would delete the machines under the running brokers. Checked against a state made from a 3-broker plan.
plan -out="$WORK/three.plan" >/dev/null
terraform -chdir="$WORK" show -json "$WORK/three.plan" > "$WORK/three.json" 2>/dev/null
terraform -chdir="$WORK" providers schema -json > "$WORK/schema.json" 2>/dev/null
python3 - "$WORK" <<'PY'
import json, sys
work = sys.argv[1]
plan, schema = json.load(open(f"{work}/three.json")), json.load(open(f"{work}/schema.json"))
versions = schema["provider_schemas"]["registry.terraform.io/hashicorp/google"]["resource_schemas"]
resources = []
for r in plan["planned_values"]["root_module"]["resources"]:
    if r["type"] == "terraform_data":
        continue
    instance = {"schema_version": versions[r["type"]]["version"], "attributes": {**r["values"], "id": "x"}, "sensitive_attributes": []}
    if "index" in r:
        instance["index_key"] = r["index"]
    resources.append({"mode": "managed", "type": r["type"], "name": r["name"],
                      "provider": 'provider["registry.terraform.io/hashicorp/google"]', "instances": [instance]})
json.dump({"version": 4, "terraform_version": "1.7.0", "serial": 1, "lineage": "00000000-0000-0000-0000-000000000000",
           "outputs": {}, "resources": resources, "check_results": None}, open(f"{work}/terraform.tfstate", "w"))
PY
for count in 5 2; do
  out="$(plan -var broker_count=$count)"
  case "$out" in *"count         = 3 -> $count"*"node_count"*"= 3 -> $count"*) ok "broker count 3 -> $count resizes the reservation and the node pool";; *) bad "3 -> $count: no resize in the plan: $(echo "$out" | tail -8)";; esac
  case "$out" in *"must be replaced"*|*"will be destroyed"*) bad "3 -> $count would replace or destroy something: $(echo "$out" | grep -E 'replaced|destroyed')";; *) ok "broker count 3 -> $count replaces and destroys nothing";; esac
  case "$out" in *"0 to destroy"*) ok "broker count 3 -> $count: 0 to destroy";; *) bad "3 -> $count: $(echo "$out" | grep Plan:)";; esac
done
rm -f "$WORK/terraform.tfstate"

[ "$failures" -eq 0 ] && echo "terraform/cluster: all checks passed" || { echo "terraform/cluster: $failures failed"; exit 1; }
