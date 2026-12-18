#!/usr/bin/env bash
# Remove the internal load balancer the app keeps for its API callers, and wait until it is gone.
#
# The app creates that Service at run time (Settings, "API callers"), so it is not part of the Helm release the
# platform's removal takes away. Left behind, its load balancer keeps a subnet from being deleted, and in a VPC
# shared with another tool it keeps that tool from deleting its VPC.
#
# Run by the uninstall scripts, which pass the cluster in the environment:
#   CM_KUBE_URL    the Kubernetes API, https://...
#   CM_KUBE_TOKEN  a token for it. Sent on curl's standard input, never as an argument.
#   CM_KUBE_CA     a file holding the cluster's certificate authority; unset where the endpoint has a public certificate
#   CM_NAMESPACE   the control plane's namespace (default cluster-manager)
set -u
url="$CM_KUBE_URL/api/v1/namespaces/${CM_NAMESPACE:-cluster-manager}/services/cluster-manager-api"
tries="${CM_API_SERVICE_TRIES:-60}"; pause="${CM_API_SERVICE_PAUSE:-5}"

ask() { # method -> the HTTP status, or 000 when the API could not be reached
  printf 'header = "Authorization: Bearer %s"\n' "$CM_KUBE_TOKEN" \
    | curl --config - -s -o /dev/null -w '%{http_code}' --max-time 20 ${CM_KUBE_CA:+--cacert "$CM_KUBE_CA"} -X "$1" "$url"
}
stop() {
  echo "$1" >&2
  echo "Remove every caller under Settings, \"API callers\", wait for the private address to go, then run this again." >&2
  echo "Nothing was removed." >&2
  exit 1
}

code="$(ask DELETE)" || true
case "$code" in
  404) exit 0;;                                   # no callers were ever added, or the last one was removed
  200|202) echo "Removing the API callers' private load balancer...";;
  *) stop "Could not ask Kubernetes to remove the API callers' private load balancer (HTTP $code).";;
esac
i=0
while [ "$i" -lt "$tries" ]; do
  i=$((i + 1))
  [ "$(ask GET)" = 404 ] && exit 0                # Kubernetes lets the Service go only once the load balancer is deleted
  [ "$pause" = 0 ] || sleep "$pause"
done
stop "The API callers' private load balancer is still being deleted."
