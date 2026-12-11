#!/usr/bin/env bash
# Offline checks of the install: the host-cluster and platform Terraform, the
# control plane's Helm chart, and that every version is pinned. No credentials,
# no API calls, nothing applied.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
failures=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

cp VERSION "$WORK/VERSION" 2>/dev/null
for tree in install platform; do
  # Checked on the copies, so your own terraform.tfvars (which git ignores) cannot fail it.
  mkdir -p "$WORK/terraform/$tree" && cp terraform/$tree/*.tf terraform/$tree/*.example "$WORK/terraform/$tree/"
  [ -d terraform/$tree/dashboards ] && cp -R terraform/$tree/dashboards "$WORK/terraform/$tree/"
  terraform -chdir="$WORK/terraform/$tree" fmt -check >/dev/null 2>&1 && ok "$tree: fmt" || bad "$tree: terraform fmt -check"
  terraform -chdir="$WORK/terraform/$tree" init -backend=false -input=false >/dev/null 2>&1 || bad "$tree: terraform init"
  terraform -chdir="$WORK/terraform/$tree" validate >/dev/null 2>&1 && ok "$tree: validate" || bad "$tree: terraform validate: $(terraform -chdir="$WORK/terraform/$tree" validate -no-color 2>&1 | head -8)"
done

# --- install: what it plans, and what it refuses ---
BASE=(-var project_id=p -var region=us-central1 -var zone=us-central1-a -var 'zones=["us-central1-a","us-central1-c"]')
plan() { GOOGLE_OAUTH_ACCESS_TOKEN=offline terraform -chdir="$WORK/terraform/install" plan -input=false -refresh=false -lock=false -no-color "${BASE[@]}" "$@" 2>&1; }
has() { case "$out" in *"$2"*) ok "$1";; *) bad "$1 (wanted \"$2\"): $(echo "$out" | grep -E 'Error|Plan:' | head -4)";; esac; }
hasnt() { case "$out" in *"$2"*) bad "$1 (found \"$2\")";; *) ok "$1";; esac; }

out="$(plan -var vpc_id=projects/p/global/networks/existing)"
has "existing VPC: plans without error" "Plan:"
hasnt "existing VPC: creates no network" "google_compute_network.own"
for want in google_container_cluster.host google_container_node_pool.system google_compute_subnetwork.host \
            google_compute_router_nat.host google_storage_bucket.state google_service_account.control_plane \
            google_service_account.nodes 'roles/artifactregistry.reader' 'iam.workloadIdentityUser' 'NO_MINOR_OR_NODE_UPGRADES' 'p.svc.id.goog'; do
  has "existing VPC: plan has $want" "$want"
done
hasnt "the control plane is not a project owner or editor" 'roles/owner'
hasnt "the control plane is not a project editor" 'roles/editor'
has "the control plane may create reservations" "compute.reservations.create"
has "the control plane may delete reservations" "compute.reservations.delete"
hasnt "the control plane is not a compute admin" 'roles/compute.admin'

out="$(plan -var vpc_id=projects/p/global/networks/existing -var 'default_client_cidrs=["10.1.0.0/33"]')"
has "refuses a default client range that is not a CIDR" "default_client_cidrs"
grep -q 'CM_DEFAULT_CLIENT_CIDRS' terraform/platform/platform.tf && ok "platform: passes the default client ranges to the control plane" || bad "platform: default client ranges do not reach the control plane"

out="$(plan -var create_vpc=true)"
has "create_vpc: creates its own network" "google_compute_network.own[0]"

out="$(plan)"
has "refuses neither a VPC nor create_vpc" "vpc_id"
out="$(plan -var create_vpc=true -var vpc_id=projects/p/global/networks/existing)"
has "refuses both a VPC and create_vpc" "not both"
out="$(plan -var vpc_id=projects/p/global/networks/existing -var 'reserved_cidrs=["10.3.4.0/24"]')"
has "refuses a subnet that overlaps a reserved range" "overlaps 10.3.4.0/24"
out="$(plan -var vpc_id=projects/p/global/networks/existing -var 'zones=["us-central1-a","us-east1-b"]')"
has "refuses a zone outside the region" "us-east1-b"
out="$(plan -var vpc_id=projects/p/global/networks/existing -var 'zones=[]')"
has "refuses an empty zone list" "zones"

# --- platform: the control plane image must be pinned ---
grep -q 'latest' terraform/platform/variables.tf && ok "platform: has a check against latest" || bad "platform: no check against an unpinned image"

# --- one version, read by the build, the push and the apply ---
V="$(cat VERSION 2>/dev/null)"
[[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && ok "VERSION holds an exact version ($V)" || bad "VERSION is missing or not x.y.z"
grep -q 'variable "image_repository"' terraform/platform/variables.tf && grep -q 'variable "image_tag"' terraform/platform/variables.tf && ok "platform: takes the image repository and tag separately" || bad "platform: no image_repository / image_tag"
grep -q 'variable "image"' terraform/platform/variables.tf && bad "platform: still takes a whole image name" || ok "platform: no whole-image variable"
grep -q 'VERSION' terraform/platform/*.tf && ok "platform: the tag defaults to VERSION" || bad "platform: the tag does not default to VERSION"
pplan() { GOOGLE_OAUTH_ACCESS_TOKEN=offline terraform -chdir="$WORK/terraform/platform" plan -input=false -refresh=false -lock=false -no-color "$@" 2>&1; }
out="$(pplan -var image_repository=example.test/cm:0.1.0)"; has "platform: refuses a repository that carries a tag" "image_repository"
out="$(pplan -var image_repository=example.test/cm -var image_tag=latest)"; has "platform: refuses the latest tag" "image_tag"
out="$(pplan -var image_repository=example.test/cm)"; hasnt "platform: accepts a bare repository" "image_repository must"
dry() { make -n "$@" PLATFORM_TFVARS="${TFV:-$WORK/none.tfvars}" 2>&1; }
out="$(dry deploy IMAGE_REPOSITORY=example.test/cm)"
has "make deploy: builds the image at VERSION" "-t example.test/cm:$V"
has "make deploy: pushes it" "docker push example.test/cm:$V"
has "make deploy: applies the platform step with the same tag" "image_tag=$V"
hasnt "make deploy: leaves the host cluster step alone" "terraform/install"
out="$(dry install IMAGE_REPOSITORY=example.test/cm)"
has "make install: applies the host cluster step" "terraform -chdir=terraform/install apply"
has "make install: then deploys" "docker push example.test/cm:$V"
out="$(dry deploy)"; has "make deploy: says how to name the repository when there is none" "image_repository"
printf 'ui_allow_my_ip = true\nimage_repository = "tfvars.test/cm" # set once\n' > "$WORK/p.tfvars"
out="$(TFV="$WORK/p.tfvars" dry deploy)"; has "make deploy: reads the repository from the platform tfvars" "docker push tfvars.test/cm:$V"
out="$(dry deploy IMAGE_REPOSITORY=example.test/cm VERSION=latest)"; has "make deploy: refuses latest" "latest"

# --- the chart ---
helm lint charts/cluster-manager --set image=example.test/cluster-manager:0.1.0 >/dev/null 2>&1 && ok "chart: lint" || bad "chart: helm lint: $(helm lint charts/cluster-manager --set image=x:1 2>&1 | tail -5)"
helm template cm charts/cluster-manager --namespace cluster-manager --set image=example.test/cluster-manager:0.1.0 \
  --set gcpServiceAccount=cm@p.iam.gserviceaccount.com --set settings.CM_REGION=us-central1 --set settings.CM_PROJECT_ID=123 > "$WORK/chart.yaml" 2>"$WORK/chart.err" \
  || bad "chart: helm template: $(cat "$WORK/chart.err")"
count() { grep -c "$1" "$WORK/chart.yaml"; }
[ "$(count '^kind: Deployment')" = 1 ] && ok "chart: one Deployment" || bad "chart: expected one Deployment"
grep -q 'mountPath: /data' "$WORK/chart.yaml" && grep -q '^kind: PersistentVolumeClaim' "$WORK/chart.yaml" && ok "chart: /data is on a volume claim" || bad "chart: no volume claim mounted at /data"
grep -q 'iam.gke.io/gcp-service-account: cm@p.iam.gserviceaccount.com' "$WORK/chart.yaml" && ok "chart: Workload Identity annotation" || bad "chart: no Workload Identity annotation"
grep -q 'image: example.test/cluster-manager:0.1.0' "$WORK/chart.yaml" && ok "chart: uses the given image" || bad "chart: image not set"
grep -q 'CM_REGION: "us-central1"' "$WORK/chart.yaml" && grep -q 'CM_PROJECT_ID: "123"' "$WORK/chart.yaml" && ok "chart: settings reach the pod" || bad "chart: settings missing"
grep -q 'terminationGracePeriodSeconds: 900' "$WORK/chart.yaml" && ok "chart: Terraform gets time to finish before the pod stops" || bad "chart: no long termination grace period"
grep -q 'type: Recreate' "$WORK/chart.yaml" && ok "chart: never two pods on one database" || bad "chart: strategy is not Recreate"
if grep -E '^\s*-?\s*(apiGroups|resources|verbs):.*"\*"|^\s*- "\*"' "$WORK/chart.yaml" >/dev/null; then bad "chart: RBAC has a wildcard"; else ok "chart: no wildcard in RBAC"; fi
grep -q 'redpandas' "$WORK/chart.yaml" && grep -q 'deletecollection' "$WORK/chart.yaml" && ok "chart: RBAC covers the Redpanda resource and claim cleanup" || bad "chart: RBAC is missing rules the backend needs"
out="$(helm template cm charts/cluster-manager 2>&1)"; has "chart: refuses to render without an image" "image"
out="$(helm template cm charts/cluster-manager --set image=example.test/cm:latest 2>&1)"; has "chart: refuses the latest tag" "latest"
out="$(helm template cm charts/cluster-manager --set image=example.test/cm 2>&1)"; has "chart: refuses an image with no tag" "tag"

# --- exposing the UI through a load balancer ---
T=(helm template cm charts/cluster-manager --namespace cluster-manager --set image=example.test/cluster-manager:0.1.0)
out="$("${T[@]}" 2>&1)"
has "chart: the UI is not exposed unless asked" "type: ClusterIP"
hasnt "chart: no load balancer unless asked" "LoadBalancer"
out="$("${T[@]}" --set 'service.allowedCIDRs[0]=203.0.113.7/32' --set service.loadBalancerIP=198.51.100.9 2>&1)"
has "chart: allowed ranges make the service a load balancer" "type: LoadBalancer"
has "chart: the load balancer only admits the allowed ranges" "203.0.113.7/32"
has "chart: the load balancer uses the reserved address" "loadBalancerIP: 198.51.100.9"
out="$("${T[@]}" --set 'service.allowedCIDRs[0]=0.0.0.0/0' 2>&1)"
has "chart: refuses to open the UI to every address" "0.0.0.0/0"
grep -q 'ui_allowed_cidrs' terraform/platform/variables.tf && grep -q 'ui_allow_my_ip' terraform/platform/variables.tf && ok "platform: the UI's allowed ranges are settable" || bad "platform: no ui_allowed_cidrs / ui_allow_my_ip"
grep -q 'output "ui_url"' terraform/platform/*.tf && grep -q 'output "grafana_url"' terraform/platform/*.tf && ok "platform: prints the UI and Grafana URLs" || bad "platform: no ui_url / grafana_url outputs"
# Grafana has no login, as the UI has none: the allowed ranges are the access control, and no password is stored anywhere.
G="$(sed -n '/^resource "helm_release" "kube_prometheus_stack"/,/^}/p' terraform/platform/platform.tf)"
echo "$G" | grep -q '"auth.anonymous" *= *{ *enabled *= *true, *org_role *= *"Admin" *}' && echo "$G" | grep -q 'disable_login_form *= *true' \
  && ok "platform: Grafana opens without a login, as an admin" || bad "platform: Grafana still asks for a login"
echo "$G" | grep -qi 'adminPassword' && bad "platform: a Grafana password is set in Terraform" || ok "platform: no Grafana password in Terraform"
# Grafana ships Redpanda's dashboard, and every broker metric carries its cluster's name for the dashboard to select by.
D=terraform/platform/dashboards
python3 -c "import json,sys; d=json.load(open('$D/redpanda-ops.json')); sys.exit(0 if d['title'] and d['uid'] else 1)" 2>/dev/null \
  && ok "dashboard: the Redpanda dashboard is valid JSON" || bad "dashboard: $D/redpanda-ops.json is missing or not a dashboard"
[ "$(wc -c < "$D/redpanda-ops.json" 2>/dev/null || echo 9999999)" -lt 900000 ] && ok "dashboard: fits in a ConfigMap" || bad "dashboard: too large for a ConfigMap (1 MiB)"
grep -Eq 'redpanda-data/observability.*[0-9a-f]{40}' "$D/SOURCE.md" 2>/dev/null && ok "dashboard: its source is pinned to a commit" || bad "dashboard: $D/SOURCE.md does not name a commit"
grep -q 'grafana_dashboard *= *"1"' terraform/platform/platform.tf && grep -q 'dashboards/redpanda-ops.json' terraform/platform/platform.tf \
  && ok "platform: installs the dashboard where Grafana's sidecar finds it" || bad "platform: the dashboard is not installed"
echo "$G" | grep -q 'scrapeClasses' && echo "$G" | grep -q 'regex *= *"cm-(.+)"' && echo "$G" | grep -q 'targetLabel *= *"cluster"' \
  && ok "platform: metrics from cm-<name> are labelled cluster=<name>" || bad "platform: no cluster label on broker metrics"
git check-ignore -q terraform/platform/terraform.tfvars && [ -f terraform/platform/terraform.tfvars.example ] && ok "platform: has an example tfvars, and the real one is ignored" || bad "platform: no terraform.tfvars.example"

# --- the example settings file ---
out="$(GOOGLE_OAUTH_ACCESS_TOKEN=offline terraform -chdir="$WORK/terraform/install" plan -input=false -refresh=false -lock=false -no-color -var-file="$ROOT/terraform/install/terraform.tfvars.example" 2>&1)"
has "the example tfvars plans as written" "Plan:"
git check-ignore -q terraform/install/terraform.tfvars && ok "terraform.tfvars is ignored by git" || bad "terraform.tfvars is not ignored by git"
git check-ignore -q terraform/install/terraform.tfvars.example && bad "the example tfvars is ignored by git" || ok "the example tfvars is tracked"
grep -q -E '[a-z]+-[0-9]{6}' terraform/install/terraform.tfvars.example 2>/dev/null && bad "the example tfvars looks like it holds a real project id" || ok "the example tfvars holds placeholders"

# --- everything pinned ---
if grep -rn -E 'version\s*=\s*"(~>|>=|>|\^)' terraform/*/versions.tf | grep -v required_version; then bad "a provider version is not exact"; else ok "provider versions are exact"; fi
if grep -rn -i -E ':latest|"latest"' Dockerfile charts terraform --include='*.tf' --include='*.yaml' --include=Dockerfile | grep -v -E 'validation|error_message|fail |hasSuffix|must not|not be|condition'; then bad "something uses latest"; else ok "nothing uses latest"; fi
grep -E '^FROM ' Dockerfile | grep -v -E ':[0-9][^ ]*( |$)' | grep -q . && bad "a Dockerfile base image has no version tag" || ok "Dockerfile base images are tagged"
grep -q 'TERRAFORM_VERSION=[0-9]' Dockerfile && grep -q 'SHA256SUMS' Dockerfile && ok "Dockerfile pins and verifies Terraform" || bad "Dockerfile does not pin and verify Terraform"

[ "$failures" -eq 0 ] && echo "install: all checks passed" || { echo "install: $failures failed"; exit 1; }
