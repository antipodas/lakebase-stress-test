#!/usr/bin/env bash
# Deploy the Retail Performance Lab App and its worker Job.
#
#   1. Build the React UI (app/frontend/build, git-ignored).
#   2. Deploy the worker Job with the bundle (databricks.yml).
#   3. Create the App the first time, attached to the Lakebase database and the worker Job.
#   4. Sync the source (with the built UI) and deploy it.
#   5. Make sure the App's service principal has a Postgres role on the instance.
#
# Idempotent: re-running updates the existing App. Profile: $STRESSLAB_PROFILE (default demo).
set -euo pipefail
cd "$(dirname "$0")/.."

PROFILE="${STRESSLAB_PROFILE:-demo}"
APP="lakebase-stress-test"
JOB_NAME="lakebase-stress-test-worker"
INSTANCE="$(python3 -c 'import yaml; print(yaml.safe_load(open("config/default.yaml"))["lakebase"]["instance_name"])')"
DATABASE="$(python3 -c 'import yaml; print(yaml.safe_load(open("config/default.yaml"))["lakebase"]["database"])')"

echo "▸ 1/5 build the UI"
(cd app/frontend && npm install --no-audit --no-fund && npm run build)

echo "▸ 2/5 deploy the worker Job (bundle)"
databricks bundle deploy -t dev --profile "$PROFILE"

JOB_ID="$(databricks jobs list --profile "$PROFILE" -o json | python3 -c '
import json, sys
name = sys.argv[1]
jobs = json.load(sys.stdin)
# dev-mode bundles prefix the job name with "[dev <user>] ", so match the suffix
ids = [str(j["job_id"]) for j in jobs if (j.get("settings", {}).get("name") or "").endswith(name)]
print(ids[0] if ids else "")
' "$JOB_NAME")"
if [ -z "$JOB_ID" ]; then
  echo "✗ worker Job '$JOB_NAME' not found after bundle deploy" >&2
  exit 1
fi
echo "  worker job: $JOB_NAME (id $JOB_ID)"

ME="$(databricks current-user me --profile "$PROFILE" -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)["userName"])')"
SRC="/Workspace/Users/$ME/$APP"

echo "▸ 3/5 create the App (first run only)"
if databricks apps get "$APP" --profile "$PROFILE" -o json >/dev/null 2>&1; then
  echo "  app $APP exists, reusing"
else
  SPEC="$(python3 - "$INSTANCE" "$DATABASE" "$JOB_ID" <<'PY'
import json, sys
instance, database, job_id = sys.argv[1:4]
print(json.dumps({
    "name": "lakebase-stress-test",
    "description": "Retail Performance Lab, Lakebase stress-test control plane and UI",
    "resources": [
        {"name": "lakebase",
         "database": {"instance_name": instance, "database_name": database,
                      "permission": "CAN_CONNECT_AND_CREATE"}},
        {"name": "worker_job_id",
         "job": {"id": job_id, "permission": "CAN_MANAGE_RUN"}},
    ],
}))
PY
)"
  databricks apps create --profile "$PROFILE" --no-compute --no-wait --json "$SPEC" >/dev/null
  echo "  created app $APP"
fi

echo "▸ 4/5 sync the source and deploy the App"
COMPUTE="$(databricks apps get "$APP" --profile "$PROFILE" -o json | python3 -c 'import json,sys; print(json.load(sys.stdin).get("compute_status",{}).get("state") or "")')"
if [ "$COMPUTE" != "ACTIVE" ]; then
  databricks apps start "$APP" --profile "$PROFILE" --no-wait >/dev/null
  for _ in $(seq 1 60); do
    COMPUTE="$(databricks apps get "$APP" --profile "$PROFILE" -o json | python3 -c 'import json,sys; print(json.load(sys.stdin).get("compute_status",{}).get("state") or "")')"
    [ "$COMPUTE" = "ACTIVE" ] && break
    sleep 10
  done
  echo "  app compute: $COMPUTE"
fi
databricks sync . "$SRC" --include "app/frontend/build/**" --profile "$PROFILE" >/dev/null
databricks apps deploy "$APP" --source-code-path "$SRC" --profile "$PROFILE" --no-wait >/dev/null
echo "  deployment started: $SRC"

echo "▸ 5/5 Postgres role for the App's service principal"
SP_ID="$(databricks apps get "$APP" --profile "$PROFILE" -o json | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(d.get("service_principal_client_id") or "")
')"
if [ -n "$SP_ID" ]; then
  if databricks database create-database-instance-role "$INSTANCE" "$SP_ID" \
       --identity-type SERVICE_PRINCIPAL --profile "$PROFILE" -o json >/dev/null 2>&1; then
    echo "  created Postgres role for the service principal"
  else
    echo "  role for the service principal already exists (or was created by the database resource)"
  fi
else
  echo "  ! could not read the App's service principal id yet; re-run this script once the App is ACTIVE"
fi

if [ -n "$SP_ID" ]; then
  echo "▸ schema grants for the App's role (scripts/grant_app_role.py)"
  PY="python3"; [ -x .venv/bin/python ] && PY=".venv/bin/python"
  "$PY" scripts/grant_app_role.py "$SP_ID" --profile "$PROFILE"
fi

echo "✓ done. Check: databricks apps get $APP --profile $PROFILE"
echo "  The App and the Lakebase instance bill while they run (the instance even when idle)."
echo "  Pause compute: scripts/teardown.sh $PROFILE --stop-only   check: scripts/teardown.sh $PROFILE --dry-run"
echo "  Delete everything: scripts/teardown.sh $PROFILE"
