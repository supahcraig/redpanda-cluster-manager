#!/usr/bin/env bash
# scripts/aws-clean-enis.sh against a stand-in for aws. Nothing real is called.
# The EKS network plugin can leave a pod-networking interface behind when a node is terminated; a subnet
# holding one cannot be deleted. The install's Terraform runs this script between removing the nodes and
# removing the subnets.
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
case "$*" in
  *"describe-network-interfaces"*)
    [ -n "${LIST_FAILS:-}" ] && exit 255
    n=$(cat "$CALLS.n" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$CALLS.n"
    # LISTINGS is one listing per poll, separated by "|"; the last one repeats.
    IFS='|' read -ra pages <<< "${LISTINGS:-}"
    [ ${#pages[@]} -eq 0 ] && exit 0
    i=$((n - 1)); [ $i -ge ${#pages[@]} ] && i=$((${#pages[@]} - 1))
    printf '%s\n' "${pages[$i]}" | tr ';' '\n' | sed '/^$/d';;
  *"delete-network-interface"*) exit "${DELETE_RC:-0}";;
esac
STUB
chmod +x "$WORK/bin/aws"

run() { : > "$WORK/calls"; rm -f "$WORK/calls.n"; out="$(env "$@" CM_ENI_WAIT=0 CALLS="$WORK/calls" PATH="$WORK/bin:$PATH" "$ROOT/scripts/aws-clean-enis.sh" us-east-1 cm-host 2>&1)"; rc=$?; calls="$(cat "$WORK/calls")"; }
called() { case "$calls" in *"$2"*) ok "$1";; *) bad "$1 (no call \"$2\"): $out";; esac; }
uncalled() { case "$calls" in *"$2"*) bad "$1 (called \"$2\")";; *) ok "$1";; esac; }

run "LISTINGS=eni-0aaa available|"
[ "$rc" = 0 ] && ok "one left behind: succeeds" || bad "one left behind: exit $rc: $out"
called "one left behind: deleted" "ec2 delete-network-interface --region us-east-1 --network-interface-id eni-0aaa"
called "only this cluster's interfaces are looked at" "Name=tag:cluster.k8s.amazonaws.com/name,Values=cm-host"

run LISTINGS=
[ "$rc" = 0 ] && ok "nothing left behind: succeeds" || bad "nothing left behind: exit $rc: $out"
uncalled "nothing left behind: nothing deleted" "delete-network-interface"

run "LISTINGS=eni-0bbb in-use|eni-0bbb available|"
called "still attached at first: deleted once it is free" "--network-interface-id eni-0bbb"

run "LISTINGS=eni-0ccc in-use"
[ "$rc" = 0 ] && ok "never freed: gives up without failing the teardown" || bad "never freed: exit $rc: $out"
uncalled "never freed: an attached interface is not deleted" "delete-network-interface"

run "LISTINGS=eni-0ddd available;eni-0eee available|"
called "two left behind: first deleted" "--network-interface-id eni-0ddd"
called "two left behind: second deleted" "--network-interface-id eni-0eee"

run LIST_FAILS=1
[ "$rc" = 0 ] && ok "aws unreachable: does not fail the teardown" || bad "aws unreachable: exit $rc: $out"

run "LISTINGS=eni-0fff available" DELETE_RC=254
[ "$rc" = 0 ] && ok "a delete refused: does not fail the teardown" || bad "a delete refused: exit $rc: $out"

# The install's Terraform must run it after the nodes are gone and before the subnets are removed.
eks="$ROOT/terraform/aws/install/eks.tf"
grep -q 'aws-clean-enis.sh' "$ROOT"/terraform/aws/install/*.tf && ok "the install runs the script on destroy" || bad "the install does not run the script"
awk '/resource "aws_eks_node_group" "system"/{f=1} f && /depends_on/{print; exit}' "$eks" | grep -q 'terraform_data.eni_cleanup' \
  && ok "the nodes are removed before the clean-up runs" || bad "the system node group does not depend on the clean-up"

[ "$failures" = 0 ] && echo "aws clean enis: all checks passed" || { echo "aws clean enis: $failures failed"; exit 1; }
