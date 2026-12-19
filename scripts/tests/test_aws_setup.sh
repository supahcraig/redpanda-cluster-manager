#!/usr/bin/env bash
# scripts/aws-setup.sh against a stand-in for the aws CLI. Nothing real is called.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
failures=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

mkdir "$WORK/bin"
cat > "$WORK/bin/aws" <<'STUB'
#!/usr/bin/env bash
echo "aws $*" >> "$CALLS"
region=""; prev=""; for a in "$@"; do [ "$prev" = --region ] && region="$a"; prev="$a"; done
case "$*" in
  "configure get region")          [ -n "${DEFAULT_REGION-us-east-2}" ] && printf '%s\n' "${DEFAULT_REGION-us-east-2}" || exit 1;;
  *"sts get-caller-identity"*)     [ -n "${NO_LOGIN:-}" ] && { echo "Unable to locate credentials" >&2; exit 253; }; printf '123456789012\n';;
  *"ec2 describe-regions"*)        printf 'us-east-2\tus-west-2\tus-east-1\n';;
  *"ec2 describe-vpcs"*vpc-nowhere*) echo "InvalidVpcID.NotFound" >&2; exit 254;;
  *"ec2 describe-vpcs"*)           [ "$region" = us-east-1 ] && printf '%s\n' "${VPC_CIDRS:-10.0.0.0/16}" || { echo "InvalidVpcID.NotFound" >&2; exit 254; };;
  *"ec2 describe-subnets"*)        printf '%b' "${SUBNETS-us-east-1a\t10.0.0.0/24\nus-east-1a\t10.0.2.0/24\nus-east-1b\t10.0.1.0/24\nus-east-1b\t10.0.3.0/24\n}";;
  *"describe-availability-zones"*) printf '%s\n' "${ZONES-${region}a ${region}b ${region}c ${region}d ${region}e ${region}f ${region}-bos-1a}" | tr ' ' '\t';;
  *"describe-instance-type-offerings"*) printf '%s\n' "${OFFERED-${region}a ${region}b ${region}c ${region}d}" | tr ' ' '\t';;
  *"ecr describe-repositories"*)   [ -n "${REPO_EXISTS:-}" ] || { echo "RepositoryNotFoundException" >&2; exit 254; };;
  *"ecr create-repository"*)       :;;
esac
STUB
chmod +x "$WORK/bin/aws"

# Each run gets its own copy of the two settings directories, so the real ones are never written.
run() {
  rm -rf "$WORK/tf" && mkdir -p "$WORK/tf/install" "$WORK/tf/platform"; : > "$WORK/calls"
  for arg in "$@"; do        # settings files that are already there before the script runs
    case "$arg" in
      SEED_INSTALL=*)  printf '%s\n' "${arg#SEED_INSTALL=}" > "$WORK/tf/install/terraform.tfvars";;
      SEED_PLATFORM=*) printf '%s\n' "${arg#SEED_PLATFORM=}" > "$WORK/tf/platform/terraform.tfvars";;
      SEED_STATE=*)    printf '%s\n' "${arg#SEED_STATE=}" > "$WORK/tf/install/terraform.tfstate";;
    esac
  done
  out="$(env "$@" CALLS="$WORK/calls" PATH="$WORK/bin:$PATH" CM_AWS_TF_DIR="$WORK/tf" "$ROOT/scripts/aws-setup.sh" 2>&1)"; rc=$?
  calls="$(cat "$WORK/calls")"
  # The files are written with their = signs lined up, as terraform fmt lays them out; the checks below
  # read them with single spaces.
  install="$(sed -E 's/ +=/ =/' "$WORK/tf/install/terraform.tfvars" 2>/dev/null)"; platform="$(sed -E 's/ +=/ =/' "$WORK/tf/platform/terraform.tfvars" 2>/dev/null)"
}
# The repo's own checks run terraform fmt over these directories, so a file written here must already pass it.
formatted() {
  local bad_files
  if bad_files="$(terraform fmt -check "$WORK/tf/install" "$WORK/tf/platform" 2>&1)"; then ok "$1: the files written pass terraform fmt"
  else bad "$1: terraform fmt would change $(echo $bad_files)"; fi
}
has() { case "$3" in *"$2"*) ok "$1";; *) bad "$1 (wanted \"$2\"): $3 / $out";; esac; }
hasnt() { case "$3" in *"$2"*) bad "$1 (found \"$2\")";; *) ok "$1";; esac; }

# --- inside an existing VPC, such as an OMB rig's ---
run VPC=vpc-0abc
[ "$rc" = 0 ] && ok "existing VPC: succeeds" || bad "existing VPC: exit $rc: $out"
formatted "existing VPC"
has "existing VPC: finds the region the VPC is in, not the CLI's default" 'region = "us-east-1"' "$install"
has "existing VPC: names the VPC" 'vpc_id = "vpc-0abc"' "$install"
hasnt "existing VPC: does not create one" "create_vpc" "$install"
has "existing VPC: picks a block clear of the VPC's subnets" 'cidr = "10.0.64.0/18"' "$install"
has "existing VPC: lets the VPC's own range connect" 'default_client_cidrs = ["10.0.0.0/16"]' "$install"
has "existing VPC: every zone of the region, those the VPC already uses first" 'zones = ["us-east-1a", "us-east-1b", "us-east-1c", "us-east-1d", "us-east-1e", "us-east-1f"]' "$install"
hasnt "existing VPC: no Local Zone" "bos" "$install"
has "existing VPC: the host's two zones are ones the VPC already uses" 'host_zones = ["us-east-1a", "us-east-1b"]' "$install"
has "says what it chose" "10.0.64.0/18" "$out"

run VPC=vpc-0abc SUBNETS='us-east-1a\t10.0.0.0/18\nus-east-1b\t10.0.64.0/18\n'
has "skips blocks that are in use" 'cidr = "10.0.128.0/18"' "$install"
run VPC=vpc-0abc VPC_CIDRS=10.20.0.0/19 SUBNETS=''
has "a small VPC gets a /19" 'cidr = "10.20.0.0/19"' "$install"
run VPC=vpc-0abc VPC_CIDRS=10.20.0.0/20 SUBNETS=''
[ "$rc" != 0 ] && ok "a VPC with no room: stops" || bad "a VPC with no room: carried on"
has "a VPC with no room: says so" "no free" "$out"
[ -z "$install" ] && ok "a VPC with no room: writes nothing" || bad "a VPC with no room: wrote a file"

run VPC=vpc-nowhere DEFAULT_REGION=us-west-2
[ "$rc" != 0 ] && ok "a VPC that is in no region: stops" || bad "a VPC that is in no region: carried on"
has "a VPC that is in no region: names it" "vpc-nowhere" "$out"

# --- a VPC of its own ---
run
[ "$rc" = 0 ] && ok "own VPC: succeeds" || bad "own VPC: exit $rc: $out"
formatted "own VPC"
has "own VPC: the CLI's default region" 'region = "us-east-2"' "$install"
has "own VPC: creates one" "create_vpc = true" "$install"
hasnt "own VPC: no vpc_id" "vpc_id" "$install"
has "own VPC: every zone of the region" 'zones = ["us-east-2a", "us-east-2b", "us-east-2c", "us-east-2d", "us-east-2e", "us-east-2f"]' "$install"
has "own VPC: two host zones" 'host_zones = ["us-east-2a", "us-east-2b"]' "$install"
run OFFERED="us-east-2c us-east-2e us-east-2f"
has "the host's zones offer its node type" 'host_zones = ["us-east-2c", "us-east-2e"]' "$install"
has "zones a host node cannot run in are still listed for brokers" '"us-east-2a"' "$install"

run REGION=eu-west-1
has "REGION= chooses the region" 'region = "eu-west-1"' "$install"
run DEFAULT_REGION=
[ "$rc" != 0 ] && ok "no region anywhere: stops" || bad "no region anywhere: carried on"
has "no region anywhere: says how to give one" "REGION=" "$out"
run OFFERED="us-east-2a"
[ "$rc" != 0 ] && ok "a region with one usable zone: stops" || bad "one usable zone: carried on"

# --- the platform's settings ---
run VPC=vpc-0abc
has "the UI is opened to the address the install is run from" "ui_allow_my_ip = true" "$platform"
has "says the UI will be reachable from this address only" "no login" "$out"
hasnt "the image comes from GitHub: no address is written" "image_repository" "$platform"
case "$calls" in *create-*|*delete-*|*put-*|*modify-*) bad "it changed something in AWS: $(echo "$calls" | grep -E 'create-|delete-|put-|modify-')";; *) ok "it only reads from AWS";; esac

# --- it never overwrites settings that are already there ---
run VPC=vpc-0abc SEED_INSTALL='region = "ap-south-1"' SEED_PLATFORM='image_repository = "example.test/mine"'
[ "$install" = 'region = "ap-south-1"' ] && ok "existing install settings are kept" || bad "existing install settings were changed: $install"
[ "$platform" = 'image_repository = "example.test/mine"' ] && ok "existing platform settings are kept" || bad "existing platform settings were changed: $platform"
has "says it kept them" "kept" "$out"

# --- an install that exists but has lost its settings file: no new settings are worked out over it ---
state() {  # a local Terraform state holding the given resources (type.name pairs)
  local res="" sep=""
  for r in "$@"; do
    res="$res$sep{\"mode\":\"${r%%:*}\",\"type\":\"${r#*:}\",\"name\":\"host\",\"provider\":\"provider[\\\"registry.terraform.io/hashicorp/aws\\\"]\",\"instances\":[{\"attributes\":{\"id\":\"x\"}}]}"; sep=","
  done
  printf '{"version":4,"terraform_version":"1.7.4","serial":1,"lineage":"t","outputs":{},"resources":[%s]}' "$res"
}
run VPC=vpc-0abc SEED_STATE="$(state managed:aws_eks_cluster managed:aws_vpc data:aws_vpc)"
[ "$rc" != 0 ] && ok "lost settings over an existing install: stops" || bad "lost settings over an existing install: carried on"
has "lost settings over an existing install: says the host cluster exists" "2 resources in its Terraform state, the host cluster among them" "$out"
has "lost settings over an existing install: says how to put it right" "make uninstall CLOUD=aws" "$out"
[ -z "$install" ] && ok "lost settings over an existing install: writes nothing" || bad "lost settings over an existing install: wrote a file"
run VPC=vpc-0abc SEED_STATE="$(state data:aws_vpc data:aws_caller_identity)"
[ "$rc" = 0 ] && ok "a state holding only data sources (nothing made): carries on" || bad "only data sources: stopped: $out"
run VPC=vpc-0abc SEED_INSTALL='region = "us-east-1"' SEED_STATE="$(state managed:aws_eks_cluster)"
[ "$rc" = 0 ] && ok "an existing install with its settings file: carries on, keeping the file" || bad "existing install with settings: stopped: $out"

run NO_LOGIN=1
[ "$rc" != 0 ] && ok "not logged in to AWS: stops" || bad "not logged in: carried on"
has "not logged in to AWS: says so" "logged in" "$out"

out="$(cd "$ROOT" && make -n install CLOUD=aws VPC=vpc-0abc 2>&1)"
has "make install CLOUD=aws works out the settings first" "VPC=vpc-0abc" "$(echo "$out" | grep aws-setup.sh)"
first="$(echo "$out" | grep -n -E 'aws-setup.sh|terraform -chdir=terraform/aws/install apply|docker build' | head -1)"
case "$first" in *aws-setup.sh*) ok "settings come before the build and the applies";; *) bad "aws-setup.sh is not first: $first";; esac
out="$(cd "$ROOT" && make -n install 2>&1)"; hasnt "make install on GCP is unchanged" "aws-setup" "$out"

[ "$failures" -eq 0 ] && echo "aws setup: all checks passed" || { echo "aws setup: $failures failed"; exit 1; }
