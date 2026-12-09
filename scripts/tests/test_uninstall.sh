#!/usr/bin/env bash
# scripts/uninstall.sh against stand-ins for terraform and gcloud. Nothing real is called.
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
case "$*" in
  *"output -raw cluster_name"*)     [ -n "${NO_INSTALL:-}" ] && exit 1; printf cm-host;;
  *"output -raw cluster_location"*) printf us-central1-c;;
  *"output -raw project_id"*)       printf p;;
  *"output -raw state_bucket"*)     printf p-cm-host-tfstate;;
  *"terraform/platform destroy"*)   exit "${PLATFORM_RC:-0}";;
esac
STUB
cat > "$WORK/bin/gcloud" <<'STUB'
#!/usr/bin/env bash
echo "gcloud $*" >> "$CALLS"
case "$*" in
  *"node-pools list"*)   [ -n "${POOLS_FAIL:-}" ] && exit 1; printf '%s\n' system ${POOLS:-};;
  *"reservations list"*) printf '%s\n' ${RESERVATIONS:-};;
  *"storage ls"*)        [ -n "${OBJECTS:-}" ] && printf '%s\n' $OBJECTS; exit 0;;
esac
STUB
chmod +x "$WORK/bin/"*

run() { : > "$WORK/calls"; out="$(env "$@" CALLS="$WORK/calls" PATH="$WORK/bin:$PATH" "$ROOT/scripts/uninstall.sh" 2>&1)"; rc=$?; calls="$(cat "$WORK/calls")"; }
called() { case "$calls" in *"$2"*) ok "$1";; *) bad "$1 (no call \"$2\"): $out";; esac; }
uncalled() { case "$calls" in *"$2"*) bad "$1 (called \"$2\")";; *) ok "$1";; esac; }
says() { case "$out" in *"$2"*) ok "$1";; *) bad "$1 (wanted \"$2\"): $out";; esac; }

run OBJECTS="gs://p-cm-host-tfstate/clusters/1.tfstate#1"
[ "$rc" = 0 ] && ok "clean install: succeeds" || bad "clean install: exit $rc: $out"
called "removes the platform" "terraform -chdir=terraform/platform destroy"
called "empties the state bucket, old versions included" "storage rm --recursive --all-versions gs://p-cm-host-tfstate/**"
called "removes the host cluster" "terraform -chdir=terraform/install destroy"
order="$(grep -n -E 'platform destroy|storage rm|install destroy' "$WORK/calls" | cut -d: -f2- | sed -E 's/.*(platform destroy|storage rm|install destroy).*/\1/' | tr '\n' ',')"
[ "$order" = "platform destroy,storage rm,install destroy," ] && ok "platform, then bucket, then host cluster" || bad "wrong order: $order"
called "looks for node pools in the host cluster" "node-pools list --cluster cm-host --location us-central1-c --project p"

run POOLS="cm-redpanda-0001"
[ "$rc" != 0 ] && ok "a broker node pool: refuses" || bad "a broker node pool: did not refuse"
says "a broker node pool: names it" "cm-redpanda-0001"
says "a broker node pool: says to delete the cluster in the UI" "UI"
uncalled "a broker node pool: destroys nothing" "destroy"
uncalled "a broker node pool: leaves the bucket alone" "storage rm"

run RESERVATIONS="cm-redpanda-0002-brokers"
[ "$rc" != 0 ] && ok "a held reservation: refuses" || bad "a held reservation: did not refuse"
says "a held reservation: names it" "cm-redpanda-0002-brokers"
uncalled "a held reservation: destroys nothing" "destroy"

run POOLS_FAIL=1
[ "$rc" != 0 ] && ok "cannot list node pools: refuses" || bad "cannot list node pools: did not refuse"
uncalled "cannot list node pools: destroys nothing" "destroy"

run
[ "$rc" = 0 ] && ok "empty bucket: succeeds" || bad "empty bucket: exit $rc: $out"
uncalled "empty bucket: nothing to remove" "storage rm"
called "empty bucket: still removes the host cluster" "terraform -chdir=terraform/install destroy"

run PLATFORM_RC=1
[ "$rc" != 0 ] && ok "platform destroy fails: stops" || bad "platform destroy fails: carried on"
uncalled "platform destroy fails: leaves the bucket alone" "storage rm"
uncalled "platform destroy fails: leaves the host cluster" "terraform/install destroy"

run NO_INSTALL=1
[ "$rc" != 0 ] && ok "nothing installed: stops" || bad "nothing installed: did not stop"
says "nothing installed: says so" "nothing"
uncalled "nothing installed: destroys nothing" "destroy"

out="$(cd "$ROOT" && make -n uninstall 2>&1)"; says "make uninstall runs the script" "scripts/uninstall.sh"

[ "$failures" -eq 0 ] && echo "uninstall: all checks passed" || { echo "uninstall: $failures failed"; exit 1; }
