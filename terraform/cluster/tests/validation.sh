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

GOOD=(-var project_id=p -var region=us-central1 -var zone=us-central1-c -var vpc_id=projects/p/global/networks/v
      -var host_cluster=host -var host_cluster_location=us-central1-a -var cluster_name=t1 -var node_service_account=nodes@p.iam.gserviceaccount.com
      -var machine_type=n2d-standard-16 -var broker_count=3 -var local_ssd_count=4 -var kafka_nodeport=31100
      -var 'client_cidrs=["10.1.0.0/16"]')
plan() { GOOGLE_OAUTH_ACCESS_TOKEN=offline terraform -chdir="$WORK" plan -input=false -refresh=false -lock=false -no-color "${GOOD[@]}" "$@" 2>&1; }

out="$(plan)"
# 4 = the preflight check, the reservation, the node pool and the firewall rule.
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
refuse "a zone outside the region" "us-east1-b" -var zone=us-east1-b

[ "$failures" -eq 0 ] && echo "terraform/cluster: all checks passed" || { echo "terraform/cluster: $failures failed"; exit 1; }
