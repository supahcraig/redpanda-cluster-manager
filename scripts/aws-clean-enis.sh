#!/usr/bin/env bash
# Remove the pod-networking interfaces the EKS network plugin left behind for one cluster.
#
#   aws-clean-enis.sh <region> <cluster name>
#
# The plugin (amazon-vpc-cni) makes extra network interfaces for a node's pods and tags each with the
# cluster's name. When a node is terminated it does not always remove them, and a subnet that still holds
# one cannot be deleted. terraform/aws/install runs this on destroy, after the nodes are gone and before the
# subnets are removed. It only deletes interfaces that are attached to nothing, and it never fails the
# teardown: anything it could not remove is reported by the subnet's own delete.
set -u
region="$1"; cluster="$2"
wait_s="${CM_ENI_WAIT:-5}"; tries="${CM_ENI_TRIES:-12}"

i=0
while [ "$i" -lt "$tries" ]; do
  i=$((i + 1))
  listing="$(aws ec2 describe-network-interfaces --region "$region" \
    --filters "Name=tag:cluster.k8s.amazonaws.com/name,Values=$cluster" \
    --query 'NetworkInterfaces[].[NetworkInterfaceId,Status]' --output text 2>/dev/null)" || {
    echo "Could not list $cluster's leftover network interfaces; carrying on." >&2; exit 0; }
  [ -n "$listing" ] || exit 0
  while read -r eni status; do
    [ "$status" = available ] || continue
    echo "Removing a network interface the cluster's nodes left behind: $eni"
    aws ec2 delete-network-interface --region "$region" --network-interface-id "$eni" >/dev/null 2>&1 \
      || echo "Could not remove $eni; carrying on." >&2
  done <<< "$listing"
  # Interfaces still attached belong to nodes that are shutting down: they are deleted with the node, or freed.
  [ "$i" -lt "$tries" ] && [ "$wait_s" != 0 ] && sleep "$wait_s"
done
exit 0
