#!/usr/bin/env bash
# Run the whole UI locally against stand-ins for Terraform and Kubernetes (CM_FAKE=1).
# Nothing in any cloud or cluster is touched. Usage: scripts/run-local.sh [port]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${1:-8000}"
( cd "$ROOT/frontend" && npm run build >/dev/null )
rm -rf "$ROOT/backend/static" && cp -R "$ROOT/frontend/build" "$ROOT/backend/static"
cd "$ROOT/backend"
export CM_FAKE=1 CM_FAKE_DELAY_S="${CM_FAKE_DELAY_S:-3}" CM_POLL_S=1 CM_DB_PATH="${CM_DB_PATH:-$ROOT/work/local.db}"
export CM_PROJECT_ID=local-project CM_REGION=us-central1 CM_ZONES=us-central1-a,us-central1-b,us-central1-c,us-central1-f
export CM_DEFAULT_CLIENT_CIDRS=10.1.0.0/16,10.68.0.0/14
export CM_VPC_ID=projects/local-project/global/networks/local-vpc CM_HOST_CLUSTER=cm-host CM_HOST_CLUSTER_LOCATION=us-central1-a
mkdir -p "$(dirname "$CM_DB_PATH")"
exec "$ROOT/.venv/bin/uvicorn" main:app --host 127.0.0.1 --port "$PORT"
