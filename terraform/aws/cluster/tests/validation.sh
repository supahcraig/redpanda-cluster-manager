#!/usr/bin/env bash
# Offline checks of the AWS per-cluster module: formatting, validity, and the tests in
# tests/*.tftest.hcl, which run against a mocked AWS provider (no credentials, no API calls).
# The backend is left out.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
failures=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

terraform -chdir="$HERE" fmt -check -recursive >/dev/null 2>&1 && ok "fmt" || bad "terraform fmt -check"
cp "$HERE"/*.tf "$WORK"/; rm -f "$WORK/backend.tf"
mkdir -p "$WORK/tests"; cp "$HERE"/tests/*.tftest.hcl "$WORK/tests/"
terraform -chdir="$WORK" init -input=false >/dev/null 2>&1 || bad "terraform init"
terraform -chdir="$WORK" validate >/dev/null 2>&1 && ok "validate" || bad "terraform validate"

# --- every machine waits for every reservation ---
# Terraform orders whole resources: an instance of one waits for all instances of what it depends on. So a path
# in the graph from a resource to the reservations means none of it is created until every zone's reservation
# exists, and a zone that refuses leaves only reservations behind.
graph="$(terraform -chdir="$WORK" graph 2>/dev/null)"
for r in aws_security_group.brokers aws_launch_template.brokers aws_autoscaling_group.brokers; do
  if echo "$graph" | python3 -c '
import re, sys
edges = {}
for a, b in re.findall(r"\"([^\"]+)\" -> \"([^\"]+)\"", sys.stdin.read()):
    edges.setdefault(a, set()).add(b)
start, goal, seen = sys.argv[1], sys.argv[2], set()
todo = [start]
while todo:
    n = todo.pop()
    if n == goal:
        sys.exit(0)
    if n not in seen:
        seen.add(n)
        todo.extend(edges.get(n, ()))
sys.exit(1)' "$r" "aws_ec2_capacity_reservation.brokers"; then ok "$r waits for every zone's reservation"; else bad "$r does not wait for the reservations"; fi
done

out="$(terraform -chdir="$WORK" test -no-color 2>&1)"
echo "$out" | grep -E '^ +run "' | sed 's/^ */     /'
case "$out" in *"0 failed"*) ok "terraform test";; *) bad "terraform test: $out";; esac

[ "$failures" -eq 0 ] && echo "terraform/aws/cluster: all checks passed" || { echo "terraform/aws/cluster: $failures failed"; exit 1; }
