#!/usr/bin/env bash
# Before an install or a deploy: is this version of the control plane image published where the cluster's
# nodes can pull it without a login? Only the GitHub registry is checked; a registry of your own is yours.
#   scripts/check-published.sh <repository> <version>
set -euo pipefail
repository="$1"; version="$2"
case "$repository" in ghcr.io/*) ;; *) exit 0;; esac
name="${repository#ghcr.io/}"

stop() { echo "$*" >&2; exit 1; }
token="$(curl -fsS -m 20 "https://ghcr.io/token?scope=repository:$name:pull" 2>/dev/null \
  | sed -n 's/.*"token" *: *"\([^"]*\)".*/\1/p')" || true
[ -n "$token" ] || stop "Could not reach ghcr.io to check that $repository:$version is published. Nothing was changed."
code="$(curl -s -m 20 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" \
  -H 'Accept: application/vnd.oci.image.index.v1+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json,application/vnd.docker.distribution.manifest.list.v2+json' \
  "https://ghcr.io/v2/$name/manifests/$version")"
case "$code" in
  200) echo "Image: $repository:$version is published.";;
  404) stop "$repository:$version is not published yet. It is built when a commit with VERSION=$version is merged to main" \
            "(GitHub: Actions, \"Build and publish the control plane image\"). Wait for that run, or check the VERSION file. Nothing was changed.";;
  401|403) stop "$repository exists but is not public, so the cluster's nodes could not pull it." \
                "Make the package public (GitHub: the package's settings, Change visibility). Nothing was changed.";;
  *) stop "ghcr.io answered $code when asked for $repository:$version. Nothing was changed.";;
esac
