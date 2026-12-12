#!/usr/bin/env bash
# Before an install or a deploy: is this version of the control plane image published where the cluster's
# nodes can pull it without a login? Only the GitHub registry is checked; a registry of your own is yours.
#   scripts/check-published.sh <repository> <version>
set -euo pipefail
repository="$1"; version="$2"
case "$repository" in ghcr.io/*) ;; *) exit 0;; esac
name="${repository#ghcr.io/}"

stop() { echo "$*" >&2; exit 1; }
# A package keeps its own visibility: making the repository public does not make its image public.
private() { stop "$repository exists but is not public, so the cluster's nodes could not pull it." \
  "Make the package public, once: https://github.com/users/${name%%/*}/packages/container/${name#*/}/settings" \
  "(Danger Zone, Change visibility, Public). A public repository does not do this by itself. Nothing was changed."; }
unpublished() { stop "$1 It is built when a commit with VERSION=$version is merged to main" \
  "(GitHub: Actions, \"Build and publish the control plane image\"). Wait for that run, or check the VERSION file. Nothing was changed."; }

# Anyone may ask for a token to pull a public image. ghcr.io answers 401 for a private one and 403 for one that does not exist.
body="$(mktemp)"; trap 'rm -f "$body"' EXIT
code="$(curl -s -m 20 -o "$body" -w '%{http_code}' "https://ghcr.io/token?scope=repository:$name:pull" 2>/dev/null)" || code=000
case "$code" in
  200) ;;
  401) private;;
  403) unpublished "$repository has not been published.";;
  *)   stop "Could not reach ghcr.io to check that $repository:$version is published (answer: $code). Nothing was changed.";;
esac
token="$(sed -n 's/.*"token" *: *"\([^"]*\)".*/\1/p' "$body")"
[ -n "$token" ] || stop "ghcr.io gave no token to check $repository:$version with. Nothing was changed."

code="$(curl -s -m 20 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" \
  -H 'Accept: application/vnd.oci.image.index.v1+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json,application/vnd.docker.distribution.manifest.list.v2+json' \
  "https://ghcr.io/v2/$name/manifests/$version")" || code=000
case "$code" in
  200) echo "Image: $repository:$version is published.";;
  404) unpublished "$repository:$version is not published yet.";;
  401|403) private;;
  *) stop "ghcr.io answered $code when asked for $repository:$version. Nothing was changed.";;
esac
