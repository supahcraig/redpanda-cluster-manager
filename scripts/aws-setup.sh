#!/usr/bin/env bash
# Work out an AWS install's settings so that nothing has to be filled in by hand.
# Run by `make install CLOUD=aws`. It only reads from AWS; it creates nothing there.
#
#   VPC=vpc-...   install inside this existing VPC (for example an OMB rig's). Without it: a VPC of its own.
#   REGION=...    the region, when it is not the VPC's and not the AWS CLI's default.
#
# It writes terraform/aws/install/terraform.tfvars and terraform/aws/platform/terraform.tfvars only where
# they do not exist. Settings that are already there are never changed: edit or delete the file to change them.
set -euo pipefail
cd "$(dirname "$0")/.."
TF="${CM_AWS_TF_DIR:-terraform/aws}"
INSTALL="$TF/install/terraform.tfvars"
PLATFORM="$TF/platform/terraform.tfvars"
SYSTEM_TYPE=m7i.xlarge      # terraform/aws/install's default for the host's own nodes
VPC="${VPC:-}"

stop() { echo "$*" >&2; exit 1; }
setting() { sed -n "s/^$1 *= *\"\\([^\"]*\\)\".*/\\1/p" "$2" 2>/dev/null | head -1; }

aws sts get-caller-identity --query Account --output text >/dev/null 2>&1 \
  || stop "The aws CLI is not logged in to an account. Log in (aws sso login, or aws configure), then run this again."

# No settings file, but an install already exists: settings worked out now would describe a different install
# (a new address block, other zones), and applying them would rebuild the network under a running host cluster.
if [ ! -f "$INSTALL" ]; then
  made="$(terraform -chdir="$TF/install" state list 2>/dev/null | grep -v '^data\.' || true)"
  if [ -n "$made" ]; then
    stop "$INSTALL is missing, but an install already exists ($(echo "$made" | wc -l | tr -d ' ') resources in its Terraform state$(echo "$made" | grep -q '^aws_eks_cluster\.host$' && echo ', the host cluster among them')).
New settings would describe a different install, and applying them would rebuild its network under it. Either:
  - put back the settings file it was installed with, then run this again; or
  - remove the install first: put that file back, run make uninstall CLOUD=aws, then delete the file and run this again.
Its region and zones, if the file is lost: terraform -chdir=$TF/install output. Nothing was changed."
  fi
fi

if [ -f "$INSTALL" ]; then
  echo "Install settings: kept $INSTALL as it is."
  region="$(setting region "$INSTALL")"
  [ -n "$region" ] || stop "$INSTALL has no region. Add one, or delete the file to have it written for you."
else
  # --- the region: the VPC's, or the one asked for, or the CLI's default ---
  region="${REGION:-}"
  cidrs=""
  if [ -n "$VPC" ]; then
    default="$(aws configure get region 2>/dev/null || true)"
    for r in $region $default $(aws ec2 describe-regions --query 'Regions[].RegionName' --output text); do
      if cidrs="$(aws ec2 describe-vpcs --region "$r" --vpc-ids "$VPC" --query 'Vpcs[0].CidrBlockAssociationSet[].CidrBlock' --output text 2>/dev/null)" && [ -n "$cidrs" ]; then
        region="$r"; break
      fi
      cidrs=""
    done
    [ -n "$cidrs" ] || stop "$VPC was not found in any region of this account."
  else
    [ -n "$region" ] || region="$(aws configure get region 2>/dev/null || true)"
    [ -n "$region" ] || stop "No region: the aws CLI has no default one. Run this with REGION=<region>, for example REGION=us-east-2."
  fi

  # --- zones: every zone of the region, so no later benchmark is kept out of one. The host's own two (its
  # control plane and system nodes) must offer its node type; the zones an existing VPC already uses come first ---
  all_zones="$(aws ec2 describe-availability-zones --region "$region" \
    --filters Name=zone-type,Values=availability-zone Name=state,Values=available \
    --query 'AvailabilityZones[].ZoneName' --output text)"
  offered="$(aws ec2 describe-instance-type-offerings --region "$region" --location-type availability-zone \
    --filters "Name=instance-type,Values=$SYSTEM_TYPE" --query 'InstanceTypeOfferings[].Location' --output text)"
  subnets=""
  [ -z "$VPC" ] || subnets="$(aws ec2 describe-subnets --region "$region" --filters "Name=vpc-id,Values=$VPC" \
    --query 'Subnets[].[AvailabilityZone,CidrBlock]' --output text)"

  # --- the address block, and the settings file ---
  chosen="$(VPC="$VPC" REGION="$region" CIDRS="$cidrs" ALL_ZONES="$all_zones" SYSTEM_TYPE="$SYSTEM_TYPE" OFFERED="$offered" SUBNETS="$subnets" python3 - <<'PY'
import ipaddress, os, re, sys
vpc, region = os.environ["VPC"], os.environ["REGION"]
quoted = lambda zones: "[" + ", ".join(f'"{z}"' for z in zones) + "]"
# Only zones ending in a to g: each letter fixes where the subnets of the zone go: see terraform/aws/install/network.tf.
every = sorted(z for z in os.environ["ALL_ZONES"].split() if re.fullmatch(re.escape(region) + "[a-g]", z))
offered = set(os.environ["OFFERED"].split())
used = [line.split() for line in os.environ["SUBNETS"].splitlines() if line.split()]
in_use = sorted({zone for zone, _ in used if zone in every})
zones = in_use + [z for z in every if z not in in_use]          # "any zone" tries them in this order
host = [z for z in zones if z in offered][:2]
if len(host) < 2:
    sys.exit(f"{region} has fewer than two zones that offer {os.environ.get('SYSTEM_TYPE', 'the host node type')} "
             f"({', '.join(host) or 'none'}); EKS needs two.")
lines = [f'region = "{region}"', f"zones = {quoted(zones)}", f"host_zones = {quoted(host)}"]
if not vpc:
    lines.append("create_vpc = true")
else:
    taken = [ipaddress.ip_network(cidr) for _, cidr in used]
    ranges = [ipaddress.ip_network(c) for c in os.environ["CIDRS"].split()]
    block = next((b for prefix in (18, 19) for r in ranges if r.prefixlen <= prefix
                  for b in r.subnets(new_prefix=prefix) if not any(b.overlaps(t) for t in taken)), None)
    if block is None:
        sys.exit(f"{vpc} ({', '.join(map(str, ranges))}) has no free /18 or /19 block for this install. "
                 "Use a larger VPC, or leave VPC= out to give the install a VPC of its own.")
    lines += [f'vpc_id = "{vpc}"', f'cidr = "{block}"',
              "default_client_cidrs = [" + ", ".join(f'"{r}"' for r in ranges) + "]"]
# Lined up as terraform fmt lays out a block of settings, so the file passes the format check this repo runs.
pairs = [line.split(" = ", 1) for line in lines]
width = max(len(key) for key, _ in pairs)
print("\n".join(f"{key.ljust(width)} = {value}" for key, value in pairs))
PY
)" || exit 1
  mkdir -p "$(dirname "$INSTALL")"
  { echo "# Written by scripts/aws-setup.sh. Edit it to change the install; delete it to have it worked out again."
    echo "# Every setting and its meaning: terraform.tfvars.example and variables.tf."
    echo "$chosen"; } > "$INSTALL"
  echo "Install settings: wrote $INSTALL"
  echo "$chosen" | sed 's/^/    /'
fi

# --- the platform's settings ---
if [ -f "$PLATFORM" ]; then
  echo "Platform settings: kept $PLATFORM as it is."
else
  mkdir -p "$(dirname "$PLATFORM")"
  { echo "# Written by scripts/aws-setup.sh. Edit it to change the install; delete it to have it worked out again."
    echo "# The UI has no login: this allows only the public address the install is run from. Add others with"
    echo "# ui_allowed_cidrs = [\"203.0.113.7/32\"], or set this to false to keep the UI inside the cluster."
    echo "ui_allow_my_ip = true"; } > "$PLATFORM"
  echo "Platform settings: wrote $PLATFORM"
  echo "    The UI has no login. It will be reachable only from the public address this install is run from."
fi
