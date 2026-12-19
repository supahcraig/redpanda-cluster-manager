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

# --- AWS: the same two steps, for the other cloud. Offline: formatting, validity, and that nothing drifts from GCP. ---
for tree in aws/install aws/platform; do
  terraform -chdir="terraform/$tree" fmt -check >/dev/null 2>&1 && ok "$tree: fmt" || bad "$tree: terraform fmt -check"
  mkdir -p "$WORK/terraform/$tree" && cp terraform/$tree/*.tf terraform/$tree/*.example "$WORK/terraform/$tree/"
  terraform -chdir="$WORK/terraform/$tree" init -backend=false -input=false >/dev/null 2>&1 || bad "$tree: terraform init"
  terraform -chdir="$WORK/terraform/$tree" validate >/dev/null 2>&1 && ok "$tree: validate" || bad "$tree: terraform validate: $(terraform -chdir="$WORK/terraform/$tree" validate -no-color 2>&1 | head -8)"
done
# The two platform steps repeat the same releases. Their pinned versions and monitoring settings must not drift apart.
pins() { awk '/^variable "(operator|csi_driver_lvm|cert_manager|kube_prometheus_stack)_chart_version"/{f=1} f&&/default/{print; f=0}' "$1"; }
[ -n "$(pins terraform/platform/variables.tf)" ] && [ "$(pins terraform/platform/variables.tf)" = "$(pins terraform/aws/platform/variables.tf)" ] \
  && ok "aws/platform: chart versions are GCP's" || bad "aws/platform: chart versions differ from terraform/platform"
monitoring() { sed -n '/^resource "helm_release" "kube_prometheus_stack"/,/^}/p' "$1" | grep -E 'scrapeClasses|regex|targetLabel|replacement|auth.anonymous|disable_login_form|NilUsesHelmValues'; }
[ "$(monitoring terraform/platform/platform.tf)" = "$(monitoring terraform/aws/platform/platform.tf)" ] \
  && ok "aws/platform: Prometheus and Grafana are set up as on GCP" || bad "aws/platform: monitoring settings differ from terraform/platform"
grep -q 'if !startswith(lookup(s.tags, "Name", ""), "${var.name}-")' terraform/aws/install/checks.tf \
  && ok "aws/install: a second apply does not mistake its own subnets for someone else's" || bad "aws/install: the overlap check counts the install's own subnets"
grep -q 'CM_CLOUD *= *"aws"' terraform/aws/platform/platform.tf && ok "aws/platform: tells the control plane it is on AWS" || bad "aws/platform: CM_CLOUD is not set"
grep -q 'length(var.zones) <= 3' terraform/aws/install/variables.tf \
  && bad "aws/install: zones are capped: an install should be able to list every zone of its region" || ok "aws/install: zones are not capped"
mkdir -p "$WORK/terraform/aws/install/tests" && cp terraform/aws/install/tests/*.tftest.hcl "$WORK/terraform/aws/install/tests/"
terraform -chdir="$WORK/terraform/aws/install" test -no-color >/dev/null 2>&1 \
  && ok "aws/install: each zone's subnets sit where its letter puts them, whatever the order (terraform test)" \
  || bad "aws/install: terraform test: $(terraform -chdir="$WORK/terraform/aws/install" test -no-color 2>&1 | grep -E 'fail|Error' | head -6)"
[ "$(grep -c 'subnet_ids *= *\[for z in local.host_zones : aws_subnet.private\[z\].id\]' terraform/aws/install/eks.tf)" = 2 ] \
  && ok "aws/install: the EKS control plane and system nodes use only the host zones" || bad "aws/install: the host cluster uses more than the host zones"
grep -q 'aws_subnet.public\[local.host_zones\[0\]\]' terraform/aws/install/network.tf \
  && ok "aws/install: the NAT gateway is in a host zone, so it stays put when zones change" || bad "aws/install: the NAT gateway follows the zone list"
grep -A3 'resources: \["nodes"\]' charts/cluster-manager/templates/rbac.yaml | grep -q '"patch"' \
  && ok "chart: nodes may be patched, to cordon a machine when a broker is failed on purpose" || bad "chart: no patch on nodes"
grep -Eq 'recommended|latest' terraform/aws/install/eks.tf && bad "aws/install: an unpinned image or add-on version" || ok "aws/install: node image and add-ons are pinned"
out="$(helm template cm charts/cluster-manager --namespace cluster-manager --set image=example.test/cluster-manager:0.1.0 2>&1)"
hasnt_text() { case "$out" in *"$2"*) bad "$1 (found \"$2\")";; *) ok "$1";; esac; }
hasnt_text "chart: no GCP annotation without a GCP service account (AWS)" "iam.gke.io"
out="$(helm template cm charts/cluster-manager --namespace cluster-manager --set image=example.test/cluster-manager:0.1.0 --set gcpServiceAccount=cp@p.iam 2>&1)"
case "$out" in *"iam.gke.io/gcp-service-account: cp@p.iam"*) ok "chart: the GCP annotation is kept on GCP";; *) bad "chart: the GCP annotation is missing";; esac
out="$(make -n deploy CLOUD=aws IMAGE_REPOSITORY=123456789012.dkr.ecr.us-east-2.amazonaws.com/cluster-manager 2>&1)"
case "$out" in *"terraform -chdir=terraform/aws/platform apply"*) ok "make deploy CLOUD=aws applies the AWS platform step";; *) bad "make deploy CLOUD=aws does not use terraform/aws/platform";; esac
case "$out" in *"aws ecr get-login-password --region us-east-2 | docker login --username AWS --password-stdin 123456789012.dkr.ecr.us-east-2.amazonaws.com"*) ok "make deploy logs in to ECR";; *) bad "make deploy does not log in to ECR: $(echo "$out" | grep -i ecr | head -2)";; esac
# A first install writes the settings file during the run, so the Makefile must not read it before then.
T="$WORK/late.tfvars"; rm -f "$T"
cat > "$WORK/late.mk" <<MK
include Makefile
late:
	echo 'image_repository = "123456789012.dkr.ecr.eu-west-1.amazonaws.com/cluster-manager"' > $T
	@\$(MAKE) --no-print-directory -n push PLATFORM_TFVARS=$T
both: late
	@echo "registry=\$(ECR_REGISTRY) region=\$(ECR_REGION)"
MK
out="$(make -f "$WORK/late.mk" both PLATFORM_TFVARS="$T" 2>&1)"
case "$out" in *"registry=123456789012.dkr.ecr.eu-west-1.amazonaws.com region=eu-west-1"*) ok "make reads the image repository after the setup step has written it";; *) bad "make read the image repository too early: $(echo "$out" | tail -2)";; esac
out="$(make -n deploy IMAGE_REPOSITORY=us-central1-docker.pkg.dev/p/cluster-manager/cluster-manager 2>&1)"
case "$out" in *"terraform -chdir=terraform/platform apply"*) ok "make deploy still applies the GCP platform step by default";; *) bad "make deploy no longer uses terraform/platform";; esac
case "$out" in *"ecr"*) bad "make deploy logs in to ECR for a non-ECR repository";; *) ok "make deploy leaves a non-ECR repository alone";; esac

# --- nothing personal is tracked: editor swap files carry a copy of the file being edited, and the machine's and user's names ---
left="$(git ls-files | grep -E '\.sw[a-p]$|~$|\.DS_Store$|\.tfvars$|\.tfstate' || true)"
[ -z "$left" ] && ok "no editor leftovers, settings or state files are tracked" || bad "tracked files that should not be: $left"
for pattern in '*.swp' '*.tfvars' '*.tfstate*'; do
  grep -qxF "$pattern" .gitignore && ok "git ignores $pattern" || bad ".gitignore does not list $pattern"
done

# --- the image holds everything the backend imports, and both clouds' cluster modules and providers ---
for dir in backend/*/; do
  name="$(basename "$dir")"
  case "$name" in tests|static|__pycache__) continue;; esac
  ls "$dir"*.py >/dev/null 2>&1 || continue
  grep -q "COPY backend/$name/ " Dockerfile && ok "image: has backend/$name" || bad "image: backend/$name is not copied into the image, so the app cannot import it"
done
for module in terraform/cluster terraform/aws/cluster; do
  [ "$(grep -c "COPY $module/ /app/$module/" Dockerfile)" = 2 ] && ok "image: has $module, for the provider copy and at run time" || bad "image: $module is not copied in both stages"
  grep -q "terraform -chdir=/app/$module providers mirror" Dockerfile && ok "image: carries the providers of $module" || bad "image: no provider copy for $module"
done
for kept_out in '**/.terraform' '**/*.tfstate*' '**/*.tfvars'; do
  grep -qxF "$kept_out" .dockerignore 2>/dev/null && ok "image: $kept_out stays out of the build" || bad "image: .dockerignore does not exclude $kept_out"
done
terraform -chdir=terraform/aws/cluster fmt -check >/dev/null 2>&1 && ok "aws/cluster: fmt" || bad "aws/cluster: terraform fmt -check"
mkdir -p "$WORK/terraform/aws/cluster" && cp terraform/aws/cluster/*.tf "$WORK/terraform/aws/cluster/"
terraform -chdir="$WORK/terraform/aws/cluster" init -backend=false -input=false >/dev/null 2>&1 || bad "aws/cluster: terraform init"
terraform -chdir="$WORK/terraform/aws/cluster" validate >/dev/null 2>&1 && ok "aws/cluster: validate" || bad "aws/cluster: terraform validate: $(terraform -chdir="$WORK/terraform/aws/cluster" validate -no-color 2>&1 | head -8)"
M=terraform/aws/cluster/main.tf
grep -q 'instance_match_criteria *= *"targeted"' $M && grep -q 'capacity_reservation_id *= *aws_ec2_capacity_reservation.brokers\[each.key\].id' $M \
  && ok "aws/cluster: machines launch only into their zone's own reservation" || bad "aws/cluster: the group is not tied to the reservation"
grep -q 'protect_from_scale_in *= *true' $M && grep -q 'suspended_processes *= *\["ReplaceUnhealthy", "AZRebalance"\]' $M && grep -Eq 'min_size *= *0' $M \
  && ok "aws/cluster: AWS never replaces or picks a broker's machine itself" || bad "aws/cluster: scale-in protection, suspended processes or min_size 0 is missing"
grep -q 'recommended' $M && bad "aws/cluster: the node image is not pinned" || ok "aws/cluster: the node image is pinned"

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
out="$(plan -var vpc_id=projects/p/global/networks/existing -var 'zones=["us-central1-a","us-central1-b","us-central1-c","us-central1-f"]')"
has "takes every zone of the region" "Plan:"
out="$(plan -var vpc_id=projects/p/global/networks/existing -var 'zones=["us-central1-a","us-central1-a"]')"
has "refuses a zone listed twice" "different zones"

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
# With no repository of your own, an install uses the image GitHub publishes for this repo: nothing is built or pushed.
PUB=ghcr.io/supahcraig/redpanda-cluster-manager
out="$(dry deploy)"
hasnt "make deploy: builds nothing when the published image is used" "docker build"
hasnt "make deploy: pushes nothing when the published image is used" "docker push"
has "make deploy: checks that this version has been published" "scripts/check-published.sh $PUB $V"
has "make deploy: applies with the published image" "image_repository=$PUB -var image_tag=$V"
first="$(echo "$out" | grep -n -E 'check-published|platform apply' | head -1)"
case "$first" in *check-published*) ok "make deploy: the check comes before the apply";; *) bad "make deploy: applies before checking the image exists";; esac
out="$(dry install)"; hasnt "make install: needs no Docker" "docker"
for tree in terraform/platform terraform/aws/platform; do
  grep -A12 '^variable "image_repository"' $tree/variables.tf | grep -q "default *= *\"$PUB\"" && ok "$tree: uses the published image unless told otherwise" || bad "$tree: image_repository has no default of $PUB"
done

# --- the workflow that publishes it ---
W=.github/workflows/build-image.yml
[ -f $W ] && ok "workflow: exists" || bad "workflow: $W is missing"
grep -q 'redpanda-cluster-manager' $W 2>/dev/null && grep -q 'ghcr.io' $W && ok "workflow: publishes to the address installs pull from" || bad "workflow: does not publish $PUB"
grep -q 'cat VERSION' $W 2>/dev/null && ok "workflow: tags the image with the VERSION file" || bad "workflow: does not read VERSION"
grep -Eq ':latest|, *latest' $W 2>/dev/null && bad "workflow: publishes a latest tag" || ok "workflow: publishes no latest tag"
grep -q 'linux/amd64' $W 2>/dev/null && ok "workflow: builds for the system nodes' architecture" || bad "workflow: no linux/amd64 build"
[ -z "$(grep -E '^ *uses: ' $W 2>/dev/null | grep -Ev '@[0-9a-f]{40} # v[0-9]+\.[0-9]+\.[0-9]+$')" ] && ok "workflow: every action is pinned to a commit" || bad "workflow: an action is not pinned to a commit: $(grep -E '^ *uses: ' $W | grep -Ev '@[0-9a-f]{40} # v' | head -2)"
grep -q 'packages: write' $W 2>/dev/null && grep -q 'contents: read' $W && ok "workflow: can publish packages and nothing more" || bad "workflow: permissions are not contents: read, packages: write"

# --- checking that a version is published, against a stand-in for curl ---
mkdir -p "$WORK/curlbin"
cat > "$WORK/curlbin/curl" <<'STUB'
#!/usr/bin/env bash
# The script asks for the status code on stdout (-w) and the body in a file (-o).
body=""; prev=""; for a in "$@"; do [ "$prev" = -o ] && body="$a"; prev="$a"; done
case "$*" in
  *"/token?"*) [ -n "${NO_NETWORK:-}" ] && exit 6
               [ "${TOKEN_CODE:-200}" = 200 ] && printf '{"token":"t"}' > "$body" || printf '{"errors":[]}' > "$body"
               printf '%s' "${TOKEN_CODE:-200}";;
  *"/manifests/"*) printf '%s' "${MANIFEST_CODE:-200}";;
esac
STUB
chmod +x "$WORK/curlbin/curl"
pub() { out="$(env "$@" PATH="$WORK/curlbin:$PATH" scripts/check-published.sh $PUB 0.1.8 2>&1)"; rc=$?; }
pub; [ "$rc" = 0 ] && ok "published check: a published version passes" || bad "published check: exit $rc: $out"
pub MANIFEST_CODE=404; [ "$rc" != 0 ] && ok "published check: an unpublished version stops the install" || bad "published check: an unpublished version passed"
has "published check: says which version and what to do" "0.1.8" ; has "published check: says how it gets published" "main"
pub MANIFEST_CODE=401; [ "$rc" != 0 ] && ok "published check: a private image stops the install" || bad "published check: a private image passed"
has "published check: says the image is not public" "public"
# What ghcr.io really answers (seen 2026-12-11): 401 at the token step for a private image, 403 for one that does not exist.
pub TOKEN_CODE=401; [ "$rc" != 0 ] && ok "published check: a private image is refused at the token step" || bad "published check: a private image passed"
has "published check: a private image is called that, not a network problem" "not public"
pub TOKEN_CODE=403; [ "$rc" != 0 ] && ok "published check: an image that was never published stops the install" || bad "published check: a missing image passed"
has "published check: a missing image is called that" "has not been published"
pub NO_NETWORK=1; [ "$rc" != 0 ] && ok "published check: no answer from the registry stops the install" || bad "published check: no network passed"
out="$(scripts/check-published.sh example.test/cm 0.1.8 2>&1)"; rc=$?
[ "$rc" = 0 ] && ok "published check: a registry of your own is not checked" || bad "published check: refused another registry: $out"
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
# On AWS a token read while planning lasts 15 minutes: an apply that waits at its prompt, or runs long, then
# fails with "the server has asked for the client to provide credentials". The providers ask for a fresh one each time.
P="$(cat terraform/aws/platform/versions.tf)"
echo "$P" | grep -q '"get-token"' && [ "$(echo "$P" | grep -c 'args *= *local.cluster_token.args')" = 2 ] && ! echo "$P" | grep -q -E 'aws_eks_cluster_auth|^ *token *= ' \
  && ok "aws/platform: both cluster providers fetch a fresh token when they need one" || bad "aws/platform: a provider uses a token read at plan time"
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
