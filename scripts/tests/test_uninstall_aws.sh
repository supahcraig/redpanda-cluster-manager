#!/usr/bin/env bash
# scripts/uninstall-aws.sh against stand-ins for terraform and aws. Nothing real is called.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
failures=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

mkdir "$WORK/bin"
cat > "$WORK/bin/terraform" <<'STUB'
#!/usr/bin/env bash
echo "terraform $*" >> "$CALLS"
# With no outputs at all in the state, the real terraform prints this warning to stdout and exits 0.
case "${NO_OUTPUTS:-}:$*" in 1:*"output -raw"*) printf '%s\n' '+' '| Warning: No outputs found' '|' '| The state file either has no outputs defined' '+'; exit 0;; esac
case "$*" in
  *"output -raw cluster_name"*) [ -n "${NO_INSTALL:-}${PARTIAL:-}" ] && exit 1; printf cm-host;;
  *"aws/install state list"*)   [ -n "${PARTIAL:-}${NO_OUTPUTS:-}" ] && printf '%s\n' aws_iam_role.cluster aws_subnet.private aws_s3_bucket.state; exit 0;;
  *"output -raw region"*)       printf us-east-2;;
  *"output -raw state_bucket"*) printf cm-host-state-1-us-east-2;;
  *"aws/platform destroy"*)     exit "${PLATFORM_RC:-0}";;
esac
STUB
cat > "$WORK/bin/aws" <<'STUB'
#!/usr/bin/env bash
echo "aws $*" >> "$CALLS"
case "$*" in
  *"describe-auto-scaling-groups"*) [ -n "${GROUPS_FAIL:-}" ] && exit 1; printf '%s\n' ${GROUPS_LEFT:-};;
  *"describe-capacity-reservations"*) printf '%s\n' ${RESERVATIONS:-};;
  *"get-resources"*) printf '%s\n' ${BALANCERS:-};;
  *"list-object-versions"*)
    # One page of versions the first time, then none: the script asks until the bucket is empty.
    if [ -n "${OBJECTS:-}" ] && [ ! -e "$CALLS.listed" ]; then touch "$CALLS.listed"; printf '{"Objects":[{"Key":"clusters/t1/terraform.tfstate","VersionId":"v1"}]}'
    else printf '{"Objects":null}'; fi;;
esac
STUB
chmod +x "$WORK/bin/"*

run() { : > "$WORK/calls"; rm -f "$WORK/calls.listed"; out="$(env "$@" CALLS="$WORK/calls" PATH="$WORK/bin:$PATH" "$ROOT/scripts/uninstall-aws.sh" 2>&1)"; rc=$?; calls="$(cat "$WORK/calls")"; }
called() { case "$calls" in *"$2"*) ok "$1";; *) bad "$1 (no call \"$2\"): $out";; esac; }
uncalled() { case "$calls" in *"$2"*) bad "$1 (called \"$2\")";; *) ok "$1";; esac; }
says() { case "$out" in *"$2"*) ok "$1";; *) bad "$1 (wanted \"$2\"): $out";; esac; }

run OBJECTS=1
[ "$rc" = 0 ] && ok "clean install: succeeds" || bad "clean install: exit $rc: $out"
called "removes the platform" "terraform -chdir=terraform/aws/platform destroy"
called "empties the state bucket, old versions included" "s3api delete-objects --bucket cm-host-state-1-us-east-2"
called "removes the host cluster" "terraform -chdir=terraform/aws/install destroy"
order="$(grep -n -E 'platform destroy|delete-objects|install destroy' "$WORK/calls" | cut -d: -f2- | sed -E 's/.*(platform destroy|delete-objects|install destroy).*/\1/' | tr '\n' ',')"
[ "$order" = "platform destroy,delete-objects,install destroy," ] && ok "platform, then bucket, then host cluster" || bad "wrong order: $order"
called "looks for broker groups in the region" "autoscaling describe-auto-scaling-groups --region us-east-2"

run GROUPS_LEFT="cm-redpanda-0001"
[ "$rc" != 0 ] && ok "a broker group: refuses" || bad "a broker group: did not refuse"
says "a broker group: names it" "cm-redpanda-0001"
says "a broker group: says to delete the cluster in the UI" "UI"
uncalled "a broker group: destroys nothing" "destroy"
uncalled "a broker group: leaves the bucket alone" "delete-objects"

run RESERVATIONS="cm-redpanda-0002-brokers"
[ "$rc" != 0 ] && ok "a held reservation: refuses" || bad "a held reservation: did not refuse"
says "a held reservation: names it" "cm-redpanda-0002-brokers"
uncalled "a held reservation: destroys nothing" "destroy"

run GROUPS_FAIL=1
[ "$rc" != 0 ] && ok "cannot list groups: refuses" || bad "cannot list groups: did not refuse"
uncalled "cannot list groups: destroys nothing" "destroy"

run BALANCERS="arn:aws:elasticloadbalancing:us-east-2:1:loadbalancer/a1b2"
[ "$rc" != 0 ] && ok "a load balancer left after the platform is gone: stops" || bad "a leftover load balancer: carried on"
says "a leftover load balancer: names it" "loadbalancer/a1b2"
called "a leftover load balancer: the platform was removed first" "terraform -chdir=terraform/aws/platform destroy"
uncalled "a leftover load balancer: the host cluster is kept" "aws/install destroy"

run
[ "$rc" = 0 ] && ok "empty bucket: succeeds" || bad "empty bucket: exit $rc: $out"
uncalled "empty bucket: nothing to remove" "delete-objects"
called "empty bucket: still removes the host cluster" "terraform -chdir=terraform/aws/install destroy"

run PLATFORM_RC=1
[ "$rc" != 0 ] && ok "platform destroy fails: stops" || bad "platform destroy fails: carried on"
uncalled "platform destroy fails: leaves the bucket alone" "delete-objects"
uncalled "platform destroy fails: leaves the host cluster" "aws/install destroy"

# An install that stopped part-way has no host cluster yet, but it has made things that must still be removable.
run PARTIAL=1
[ "$rc" = 0 ] && ok "a part-made install: succeeds" || bad "a part-made install: exit $rc: $out"
says "a part-made install: says that is what it found" "only partly"
called "a part-made install: removes what was made" "terraform -chdir=terraform/aws/install destroy"
uncalled "a part-made install: there is no platform to remove" "aws/platform destroy"
uncalled "a part-made install: no cluster to look in" "describe-auto-scaling-groups"

# A teardown that stopped part-way leaves a state with resources but no outputs. Terraform then answers any
# output request with a warning on stdout and exit 0, which must not be taken for a cluster name.
run NO_OUTPUTS=1
[ "$rc" = 0 ] && ok "a half-removed install: succeeds" || bad "a half-removed install: exit $rc: $out"
called "a half-removed install: removes what is left" "terraform -chdir=terraform/aws/install destroy"
uncalled "a half-removed install: no cluster to look in" "describe-auto-scaling-groups"
uncalled "a half-removed install: there is no platform to remove" "aws/platform destroy"

run NO_INSTALL=1
[ "$rc" != 0 ] && ok "nothing installed: stops" || bad "nothing installed: did not stop"
says "nothing installed: says so" "nothing"
uncalled "nothing installed: destroys nothing" "destroy"

out="$(cd "$ROOT" && make -n uninstall CLOUD=aws 2>&1)"; says "make uninstall CLOUD=aws runs the AWS script" "scripts/uninstall-aws.sh"
out="$(cd "$ROOT" && make -n uninstall 2>&1)"; says "make uninstall still runs the GCP script by default" "scripts/uninstall.sh"

[ "$failures" -eq 0 ] && echo "uninstall (aws): all checks passed" || { echo "uninstall (aws): $failures failed"; exit 1; }
