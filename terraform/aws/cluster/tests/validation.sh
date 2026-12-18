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

out="$(terraform -chdir="$WORK" test -no-color 2>&1)"
echo "$out" | grep -E '^ +run "' | sed 's/^ */     /'
case "$out" in *"0 failed"*) ok "terraform test";; *) bad "terraform test: $out";; esac

[ "$failures" -eq 0 ] && echo "terraform/aws/cluster: all checks passed" || { echo "terraform/aws/cluster: $failures failed"; exit 1; }
