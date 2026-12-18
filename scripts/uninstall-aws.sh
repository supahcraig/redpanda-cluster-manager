#!/usr/bin/env bash
# Remove the whole AWS install: the platform and control plane, the state bucket's
# contents, then the host cluster and its network pieces. Refuses while any
# Redpanda cluster still has machines, because once the control plane and the
# state bucket are gone nothing knows how to delete them.
# Each terraform destroy shows its plan and asks before changing anything.
set -euo pipefail
cd "$(dirname "$0")/.."

# An output of the install, or failure if it has none. When the state holds no outputs at all, terraform
# answers with a warning on stdout and exit 0, so anything that is not a single plain word is not a value.
out() {
  local v
  v="$(terraform -chdir=terraform/aws/install output -raw "$1" 2>/dev/null)" || return 1
  case "$v" in ''|*[[:space:]]*) return 1;; esac
  printf '%s' "$v"
}
if ! cluster="$(out cluster_name)"; then
  # No host cluster. Either nothing was installed, or an install stopped before it got that far, or an earlier
  # teardown stopped after removing it: with no cluster there is no platform, no Redpanda cluster and nothing
  # in the bucket, so what is left is simply removed.
  made="$(terraform -chdir=terraform/aws/install state list 2>/dev/null | grep -v '^data\.' || true)"
  [ -n "$made" ] || { echo "nothing to remove: terraform/aws/install has nothing in its state" >&2; exit 1; }
  echo "The install is only partly there (it has no host cluster). Removing what is left..."
  terraform -chdir=terraform/aws/install destroy
  exit
fi
region="$(out region)"
bucket="$(out state_bucket)"

echo "Checking that no Redpanda cluster is left in $cluster..."
# Every cluster has, in each of its zones, an Auto Scaling group cm-<name>-<zone> and a capacity reservation tagged
# cm-<name>-<zone>-brokers; both patterns below match them.
# The host's own system nodes are in a group EKS names eks-system-..., which this does not match.
left="$(aws autoscaling describe-auto-scaling-groups --region "$region" --output text \
  --query "AutoScalingGroups[?starts_with(AutoScalingGroupName, 'cm-')].AutoScalingGroupName")" || {
  echo "could not list Auto Scaling groups, so cannot tell whether clusters are left. Nothing was removed." >&2; exit 1; }
held="$(aws ec2 describe-capacity-reservations --region "$region" --output text \
  --filters Name=state,Values=active,pending 'Name=tag:Name,Values=cm-*-brokers' \
  --query 'CapacityReservations[].Tags[?Key==`Name`][].Value')" || {
  echo "could not list capacity reservations, so cannot tell whether clusters are left. Nothing was removed." >&2; exit 1; }
if [ -n "$left$held" ]; then
  echo "Redpanda clusters still have machines. Delete each one in the UI and wait for it to finish, then run this again." >&2
  [ -n "$left" ] && echo "Auto Scaling groups:   $(echo $left)" >&2
  [ -n "$held" ] && echo "capacity reservations: $(echo $held)" >&2
  echo "Nothing was removed." >&2
  exit 1
fi

# The app makes this one itself at run time, so removing the platform does not take it away.
ca="$(mktemp)"; trap 'rm -f "$ca"' EXIT
out cluster_ca | base64 --decode > "$ca"
CM_KUBE_URL="$(out cluster_endpoint)" CM_KUBE_CA="$ca" CM_NAMESPACE="$(out control_plane_namespace)" \
  CM_KUBE_TOKEN="$(aws eks get-token --cluster-name "$cluster" --region "$region" --query status.token --output text)" \
  scripts/remove-api-service.sh

echo "Removing the platform and control plane..."
terraform -chdir=terraform/aws/platform destroy

# A load balancer Kubernetes made (the UI's, Grafana's, a Console's) holds network interfaces in the subnets.
# One left behind would make the network's removal fail half-way, so stop here instead.
balancers="$(aws resourcegroupstaggingapi get-resources --region "$region" --output text \
  --resource-type-filters elasticloadbalancing --tag-filters "Key=kubernetes.io/cluster/$cluster" \
  --query 'ResourceTagMappingList[].ResourceARN')" || {
  echo "could not list load balancers, so cannot tell whether the network can be removed. The host cluster was kept." >&2; exit 1; }
if [ -n "$balancers" ]; then
  echo "These load balancers still belong to $cluster. They usually go a minute or two after the platform; run this again." >&2
  echo "If one stays, delete it in the EC2 console. The host cluster was kept." >&2
  for b in $balancers; do echo "  $b" >&2; done
  exit 1
fi

# Deleted clusters leave empty state files behind, and the bucket keeps old versions.
emptied=
while :; do
  page="$(aws s3api list-object-versions --bucket "$bucket" --max-items 500 --output json \
    --query '{Objects: [Versions, DeleteMarkers][][].{Key: Key, VersionId: VersionId}}')"
  case "$page" in *'"Key"'*) ;; *) break;; esac
  [ -n "$emptied" ] || echo "Emptying the state bucket s3://$bucket..."
  emptied=1
  aws s3api delete-objects --bucket "$bucket" --delete "$page" >/dev/null
done

echo "Removing the host cluster and its network pieces..."
terraform -chdir=terraform/aws/install destroy
