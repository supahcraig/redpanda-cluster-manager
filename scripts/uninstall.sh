#!/usr/bin/env bash
# Remove the whole install: the platform and control plane, the state bucket's
# contents, then the host cluster and its network pieces. Refuses while any
# Redpanda cluster still has machines, because once the control plane and the
# state bucket are gone nothing knows how to delete them.
# Each terraform destroy shows its plan and asks before changing anything.
set -euo pipefail
cd "$(dirname "$0")/.."

out() { terraform -chdir=terraform/install output -raw "$1" 2>/dev/null; }
cluster="$(out cluster_name)" || { echo "nothing to remove: terraform/install has no host cluster in its state" >&2; exit 1; }
location="$(out cluster_location)"
project="$(out project_id)"
bucket="$(out state_bucket)"

echo "Checking that no Redpanda cluster is left in $cluster..."
pools="$(gcloud container node-pools list --cluster "$cluster" --location "$location" --project "$project" --format='value(name)')" || {
  echo "could not list the node pools of $cluster, so cannot tell whether clusters are left. Nothing was removed." >&2; exit 1; }
left="$(echo "$pools" | grep -v -x -e system -e '' || true)"
held="$(gcloud compute reservations list --project "$project" --filter='name~^cm-.*-brokers$' --format='value(name)')" || {
  echo "could not list reservations, so cannot tell whether clusters are left. Nothing was removed." >&2; exit 1; }
if [ -n "$left$held" ]; then
  echo "Redpanda clusters still have machines. Delete each one in the UI and wait for it to finish, then run this again." >&2
  [ -n "$left" ] && echo "node pools:   $(echo $left)" >&2
  [ -n "$held" ] && echo "reservations: $(echo $held)" >&2
  echo "Nothing was removed." >&2
  exit 1
fi

# The app makes this one itself at run time, so removing the platform does not take it away.
CM_KUBE_URL="https://$(out cluster_dns_endpoint)" CM_KUBE_TOKEN="$(gcloud auth print-access-token)" \
  scripts/remove-api-service.sh

echo "Removing the platform and control plane..."
terraform -chdir=terraform/platform destroy

# Deleted clusters leave empty state files behind, and the bucket keeps old versions.
if [ -n "$(gcloud storage ls --all-versions "gs://$bucket/**" 2>/dev/null)" ]; then
  echo "Emptying the state bucket gs://$bucket..."
  gcloud storage rm --recursive --all-versions "gs://$bucket/**"
fi

echo "Removing the host cluster and its network pieces..."
terraform -chdir=terraform/install destroy
