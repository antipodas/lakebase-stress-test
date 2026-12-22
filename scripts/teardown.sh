#!/usr/bin/env bash
# Teardown and cost guard for the Retail Performance Lab (Lakebase stress test).
#
#   scripts/teardown.sh <profile> [--target dev] --dry-run     read-only: what still exists and what bills while idle
#   scripts/teardown.sh <profile> [--target dev] --stop-only   stop the App and the Lakebase compute, keep all data
#   scripts/teardown.sh <profile> [--target dev]               delete everything this demo created (asks for DELETE)
#   scripts/teardown.sh <profile> [--target dev] --yes         same, without the prompt
#
# Only objects named by this demo are touched. Names come from config/default.yaml, databricks.yml
# and scripts/deploy_app.sh. Anything else in the workspace is never changed.
# Exit codes: 0 clean (or success), 1 error or could not verify, 2 demo resources still exist.
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP="lakebase-stress-test"                             # deploy_app.sh, databricks.yml
JOB_RE='^(\[dev [^]]+\] )?lakebase-stress-test-worker$'  # bundle job, dev mode adds a "[dev <user>] " prefix
SRC_DIR_NAME="lakebase-stress-test"                    # deploy_app.sh syncs the source to /Workspace/Users/<me>/<APP>
BUNDLE_DIR_NAME=".bundle/lakebase-stress-test/dev"     # bundle state written by `bundle deploy -t dev`

usage() {
  sed -n '2,11p' "$0" | sed -e 's/^# \{0,1\}//'
}

cfg() {  # cfg <instance|project|catalog|catalog_fallback>: one value from config/default.yaml
  python3 - "$REPO/config/default.yaml" "$1" <<'PY'
import sys, yaml
c = yaml.safe_load(open(sys.argv[1]))
vals = {"instance": c["lakebase"]["instance_name"], "project": c["lakebase"]["project_id"],
        "catalog": c["databricks"]["uc_catalog"], "catalog_fallback": c["databricks"]["uc_catalog_fallback"]}
print(vals[sys.argv[2]])
PY
}

# ---- arguments ---------------------------------------------------------------
[ $# -ge 1 ] || { usage >&2; exit 1; }
case "$1" in
  -h|--help) usage; exit 0 ;;
  -*) echo "error: the first argument must be the CLI profile name" >&2; usage >&2; exit 1 ;;
esac
PROFILE="$1"; shift
MODE=""; ASSUME_YES=0; TARGET="dev"
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|--stop-only)
      [ -z "$MODE" ] || { echo "error: use only one of --dry-run and --stop-only" >&2; exit 1; }
      if [ "$1" = "--dry-run" ]; then MODE="dry-run"; else MODE="stop"; fi ;;
    --yes) ASSUME_YES=1 ;;
    --target)
      shift; TARGET="${1:-}"
      [ -n "$TARGET" ] || { echo "error: --target needs a value" >&2; exit 1; } ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
  shift
done
[ -n "$MODE" ] || MODE="delete"   # no flag: delete (asks for DELETE unless --yes)

INSTANCE="$(cfg instance)" && PROJECT="$(cfg project)" && CATALOG="$(cfg catalog)" && CATALOG_FALLBACK="$(cfg catalog_fallback)" \
  || { echo "error: cannot read $REPO/config/default.yaml (PyYAML needed)" >&2; exit 1; }

# ---- helpers -----------------------------------------------------------------
OUT=""; ERRTXT=""; STATE=""
probe() {  # probe <cmd...>: read-only lookup. Sets STATE=found|absent|error, OUT=stdout, ERRTXT=stderr
  local errf rc=0
  errf="$(mktemp)"
  OUT="$("$@" 2>"$errf")" || rc=$?
  ERRTXT="$(head -c 300 "$errf" | tr '\n' ' ')"
  rm -f "$errf"
  if [ "$rc" -eq 0 ]; then
    STATE="found"
  elif printf '%s' "$ERRTXT" | grep -qiE "does not exist|doesn't exist|not found|RESOURCE_DOES_NOT_EXIST|NOT_FOUND"; then
    STATE="absent"
  else
    STATE="error"
  fi
}

jfield() {  # jfield <json> <a.b.c>: one field of a JSON object, empty if missing
  printf '%s' "$1" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = None
for k in sys.argv[1].split("."):
    d = d.get(k) if isinstance(d, dict) else None
print("" if d is None else d)
' "$2" 2>/dev/null
}

jrows() {  # jrows <json> <a.b> [<c.d> ...]: one tab-separated line per item of a JSON array
  printf '%s' "$1" | python3 -c '
import json, sys
try:
    items = json.load(sys.stdin) or []
except Exception:
    items = []
def get(d, path):
    for k in path.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return "" if d is None else str(d)
for it in (items if isinstance(items, list) else []):
    print("\t".join(get(it, p) for p in sys.argv[1:]))
' "${@:2}" 2>/dev/null
}

RESULTS=""
row() {  # row <STATUS> <kind> <name> <idle-cost yes|storage|no|-> <detail>
  printf '  %-8s %-20s %-34s %-8s %s\n' "$1" "$2" "$3" "$4" "$5"
  case "$1" in
    FOUND)
      FOUND_COUNT=$((FOUND_COUNT + 1))
      case "$4" in yes|storage) BILL_COUNT=$((BILL_COUNT + 1)) ;; esac ;;
    ERROR) ERROR_COUNT=$((ERROR_COUNT + 1)) ;;
  esac
}

run() {  # run <dir> <label> <cmd...>: a state-changing CLI call, run from <dir>, outcome recorded
  local dir="$1" label="$2" errf rc=0
  shift 2
  errf="$(mktemp)"
  (cd "$dir" && "$@") >/dev/null 2>"$errf" || rc=$?
  if [ "$rc" -eq 0 ]; then
    RESULTS="${RESULTS}  done     ${label}"$'\n'
  else
    RESULTS="${RESULTS}  FAILED   ${label}: $(head -c 300 "$errf" | tr '\n' ' ')"$'\n'
  fi
  rm -f "$errf"
  return "$rc"
}

finish() {  # finish <code>: print what was done, then exit
  if [ -n "$RESULTS" ]; then
    echo ""
    echo "Summary of actions"
    printf '%s' "$RESULTS"
  fi
  exit "$1"
}

wait_instance() {  # wait_instance <STATE|absent>: poll the instance until it reaches that state
  local want="$1" waited=0 st
  while [ "$waited" -lt 1200 ]; do
    probe databricks database get-database-instance "$INSTANCE" --profile "$PROFILE" -o json
    if [ "$STATE" = "absent" ] && [ "$want" = "absent" ]; then return 0; fi
    if [ "$STATE" = "found" ]; then
      st="$(jfield "$OUT" state)"
      if [ "$st" = "$want" ]; then return 0; fi
      echo "  waiting: instance $INSTANCE state=${st:-?}"
    fi
    sleep 20; waited=$((waited + 20))
  done
  echo "  timed out waiting for instance $INSTANCE to reach $want" >&2
  return 1
}

# ---- inventory (read-only) ---------------------------------------------------
ME=""
inventory() {
  FOUND_COUNT=0; BILL_COUNT=0; ERROR_COUNT=0
  APP_FOUND=0; APP_COMPUTE=""
  JOB_LINES=""
  INST_FOUND=0; INST_STATE=""
  CAT_BOUND=""
  PG_FOUND=0; PG_ENDPOINTS=""
  SRC_FOUND=0; BUNDLE_FOUND=0
  local src_path="/Workspace/Users/$ME/$SRC_DIR_NAME"
  local bundle_path="/Workspace/Users/$ME/$BUNDLE_DIR_NAME"

  echo "Demo resources in profile $PROFILE (target $TARGET), read-only:"
  printf '  %-8s %-20s %-34s %-8s %s\n' "STATUS" "KIND" "NAME" "IDLE" "DETAIL"

  # App
  probe databricks apps get "$APP" --profile "$PROFILE" -o json
  case "$STATE" in
    found)
      APP_FOUND=1
      APP_COMPUTE="$(jfield "$OUT" compute_status.state)"
      local app_state; app_state="$(jfield "$OUT" app_status.state)"
      local idle="yes"; [ "$APP_COMPUTE" = "STOPPED" ] && idle="no"
      row FOUND "app" "$APP" "$idle" "compute=${APP_COMPUTE:-?} app=${app_state:-?} (compute bills while running)" ;;
    absent) row GONE "app" "$APP" "-" "not in this workspace" ;;
    *) row ERROR "app" "$APP" "?" "$ERRTXT" ;;
  esac

  # Worker Job (bundle-managed, serverless: billed per run, not while idle)
  probe databricks jobs list --profile "$PROFILE" -o json
  if [ "$STATE" = "found" ]; then
    local jr jid jname
    while IFS=$'\t' read -r jid jname; do
      if [[ "$jname" =~ $JOB_RE ]]; then JOB_LINES="${JOB_LINES}${jid}|${jname}"$'\n'; fi
    done < <(jrows "$OUT" job_id settings.name)
    if [ -z "$JOB_LINES" ]; then
      row GONE "job" "lakebase-stress-test-worker" "-" "no bundle job found"
    else
      while IFS='|' read -r jid jname; do
        [ -n "$jid" ] || continue
        row FOUND "job (bundle)" "$jname" "no" "id $jid, serverless, billed per run only"
      done <<< "$JOB_LINES"
    fi
  else
    row ERROR "job" "lakebase-stress-test-worker" "?" "$ERRTXT"
  fi

  # Lakebase database instance (provisioned tier, the default path)
  probe databricks database get-database-instance "$INSTANCE" --profile "$PROFILE" -o json
  case "$STATE" in
    found)
      INST_FOUND=1
      INST_STATE="$(jfield "$OUT" state)"
      local cap; cap="$(jfield "$OUT" capacity)"
      local idle="yes"; [ "$INST_STATE" = "STOPPED" ] && idle="storage"
      row FOUND "lakebase instance" "$INSTANCE" "$idle" "capacity=${cap:-?} state=${INST_STATE:-?} (holds all demo data)" ;;
    absent) row GONE "lakebase instance" "$INSTANCE" "-" "not in this workspace" ;;
    *) row ERROR "lakebase instance" "$INSTANCE" "?" "$ERRTXT" ;;
  esac

  # UC database catalogs. Only ones bound to this demo's instance are ours.
  local cat bound
  for cat in "$CATALOG" "$CATALOG_FALLBACK" "lakebase"; do  # "lakebase": name used in sql/001 before config existed
    probe databricks database get-database-catalog "$cat" --profile "$PROFILE" -o json
    case "$STATE" in
      found)
        bound="$(jfield "$OUT" database_instance_name)"
        if [ "$bound" = "$INSTANCE" ]; then
          CAT_BOUND="$CAT_BOUND $cat"
          row FOUND "UC database catalog" "$cat" "no" "bound to $INSTANCE, deleted before the instance"
        else
          row SKIPPED "UC catalog" "$cat" "-" "not bound to $INSTANCE, left alone"
        fi ;;
      absent) row GONE "UC database catalog" "$cat" "-" "not found" ;;
      *)
        if [ "$cat" = "lakebase" ]; then  # legacy name, may be an unrelated catalog: never an error
          row SKIPPED "UC catalog" "$cat" "-" "could not check, left alone (only deleted if bound to $INSTANCE)"
        else
          row ERROR "UC database catalog" "$cat" "?" "$ERRTXT"
        fi ;;
    esac
  done

  # Autoscaling (postgres API) project. Only exists if it was created in an earlier phase (see LIMITATIONS.md).
  probe databricks postgres get-project "projects/$PROJECT" --profile "$PROFILE" -o json
  case "$STATE" in
    found)
      PG_FOUND=1
      local branches="" br n_branches=0 n_endpoints=0 ep ep_state
      probe databricks postgres list-branches "projects/$PROJECT" --profile "$PROFILE" -o json
      if [ "$STATE" = "found" ]; then
        branches="$(jrows "$OUT" name)"
      fi
      while IFS=$'\t' read -r br _; do
        [ -n "$br" ] || continue
        n_branches=$((n_branches + 1))
        probe databricks postgres list-endpoints "$br" --profile "$PROFILE" -o json
        [ "$STATE" = "found" ] || continue
        while IFS=$'\t' read -r ep ep_state; do
          [ -n "$ep" ] || continue
          n_endpoints=$((n_endpoints + 1))
          PG_ENDPOINTS="${PG_ENDPOINTS}${ep}"$'\t'"${ep_state}"$'\n'
        done < <(jrows "$OUT" name status.current_state)
      done <<< "$branches"
      row FOUND "autoscaling project" "$PROJECT" "yes" "branches=$n_branches endpoints=$n_endpoints (storage always, compute while an endpoint is active)" ;;
    absent) row GONE "autoscaling project" "$PROJECT" "-" "not found" ;;
    *) row ERROR "autoscaling project" "$PROJECT" "?" "$ERRTXT" ;;
  esac

  # Workspace folders (no charge): source copy from deploy_app.sh and bundle state
  probe databricks workspace get-status "$src_path" --profile "$PROFILE" -o json
  case "$STATE" in
    found) SRC_FOUND=1; row FOUND "workspace folder" "$src_path" "no" "source synced by deploy_app.sh" ;;
    absent) row GONE "workspace folder" "$src_path" "-" "not found" ;;
    *) row ERROR "workspace folder" "$src_path" "?" "$ERRTXT" ;;
  esac
  probe databricks workspace get-status "$bundle_path" --profile "$PROFILE" -o json
  case "$STATE" in
    found) BUNDLE_FOUND=1; row FOUND "workspace folder" "$bundle_path" "no" "bundle state (bundle deploy -t $TARGET)" ;;
    absent) row GONE "workspace folder" "$bundle_path" "-" "not found" ;;
    *) row ERROR "workspace folder" "$bundle_path" "?" "$ERRTXT" ;;
  esac

  echo "  -> found $FOUND_COUNT demo resource(s), $BILL_COUNT still billing (yes = while idle, storage = data kept while stopped), $ERROR_COUNT could not be verified"
}

# ---- preflight ---------------------------------------------------------------
probe databricks current-user me --profile "$PROFILE" -o json
if [ "$STATE" != "found" ]; then
  echo "error: cannot authenticate with profile '$PROFILE', so nothing was checked: $ERRTXT" >&2
  exit 1
fi
ME="$(jfield "$OUT" userName)"
[ -n "$ME" ] || { echo "error: could not read the user name for profile '$PROFILE'" >&2; exit 1; }

# ---- dry run -----------------------------------------------------------------
if [ "$MODE" = "dry-run" ]; then
  inventory
  if [ "$ERROR_COUNT" -gt 0 ]; then
    echo "Could not verify $ERROR_COUNT item(s). Do not treat this as clean; fix access and re-run."
    exit 1
  fi
  if [ "$FOUND_COUNT" -gt 0 ]; then
    echo "Still deployed. Delete everything with: scripts/teardown.sh $PROFILE --target $TARGET"
    echo "Or pause compute only with:           scripts/teardown.sh $PROFILE --stop-only"
    exit 2
  fi
  echo "Nothing from this demo is left in profile $PROFILE. Nothing is billing."
  exit 0
fi

# ---- stop only ---------------------------------------------------------------
if [ "$MODE" = "stop" ]; then
  inventory
  [ "$ERROR_COUNT" -eq 0 ] || { echo "Could not verify everything, so nothing was stopped." >&2; exit 1; }
  echo ""
  echo "Stopping compute. Data is kept (instance storage, project storage, app source, Postgres roles)."
  if [ "$APP_FOUND" -eq 1 ] && [ "$APP_COMPUTE" != "STOPPED" ]; then
    run "$HOME" "app $APP: stop" databricks apps stop "$APP" --profile "$PROFILE" --timeout 15m || true
  fi
  if [ "$INST_FOUND" -eq 1 ] && [ "$INST_STATE" != "STOPPED" ]; then
    run "$HOME" "lakebase instance $INSTANCE: stop (data kept)" \
      databricks database update-database-instance "$INSTANCE" stopped --stopped --profile "$PROFILE" || true
    wait_instance STOPPED || true
  fi
  if [ "$PG_FOUND" -eq 1 ]; then
    local_ep=""; local_state=""
    while IFS=$'\t' read -r local_ep local_state; do
      [ -n "$local_ep" ] || continue
      run "$HOME" "autoscaling endpoint $local_ep: disable (compute suspended, data kept)" \
        databricks postgres update-endpoint "$local_ep" spec.disabled \
        --json '{"spec": {"disabled": true}}' --profile "$PROFILE" || true
    done <<< "$PG_ENDPOINTS"
  fi
  echo ""
  echo "Re-checking (read-only):"
  inventory
  echo ""
  echo "To resume later:"
  echo "  databricks apps start $APP --profile $PROFILE"
  echo "  databricks database update-database-instance $INSTANCE stopped --stopped=false --profile $PROFILE"
  echo "  databricks postgres update-endpoint <endpoint> spec.disabled --json '{\"spec\": {\"disabled\": false}}' --profile $PROFILE"
  finish 0
fi

# ---- delete ------------------------------------------------------------------
inventory
[ "$ERROR_COUNT" -eq 0 ] || { echo "Could not verify everything, so nothing was deleted. Fix access and re-run." >&2; exit 1; }
if [ "$FOUND_COUNT" -eq 0 ]; then
  echo "Nothing from this demo is left in profile $PROFILE. Nothing to delete."
  exit 0
fi

if [ "$ASSUME_YES" -ne 1 ]; then
  echo ""
  echo "This permanently deletes the $FOUND_COUNT FOUND resource(s) above."
  echo "Deleting the Lakebase instance also deletes all of its data."
  printf 'Type DELETE to continue: '
  answer=""; read -r answer || true
  if [ "$answer" != "DELETE" ]; then
    echo "Aborted. Nothing was changed."
    exit 1
  fi
fi

echo ""
echo "Deleting in dependency order..."

# 1. App first: it holds the database and job resources. Always delete by name, never a project-directory destroy.
if [ "$APP_FOUND" -eq 1 ]; then
  if [ "$APP_COMPUTE" != "STOPPED" ]; then
    run "$HOME" "app $APP: stop" databricks apps stop "$APP" --profile "$PROFILE" --timeout 15m || true
  fi
  run "$HOME" "app $APP: delete" databricks apps delete "$APP" --profile "$PROFILE" || true
fi

# 2. Worker job: bundle destroy removes what the bundle recorded. Then delete any leftover job with the bundle's name.
if [ -n "$JOB_LINES" ] || [ "$BUNDLE_FOUND" -eq 1 ]; then
  run "$REPO" "bundle destroy (target $TARGET): worker job and bundle state" \
    databricks bundle destroy -t "$TARGET" --profile "$PROFILE" --auto-approve || true
fi
if [ -n "$JOB_LINES" ]; then
  while IFS='|' read -r jid jname; do
    [ -n "$jid" ] || continue
    probe databricks jobs get "$jid" --profile "$PROFILE" -o json
    if [ "$STATE" = "found" ]; then
      run "$HOME" "job $jid ($jname): delete" databricks jobs delete "$jid" --profile "$PROFILE" || true
    fi
  done <<< "$JOB_LINES"
fi

# 3. UC database catalogs point at the instance, so they go before it. A failure here keeps the instance.
for cat in $CAT_BOUND; do
  if ! run "$HOME" "UC database catalog $cat: delete" databricks database delete-database-catalog "$cat" --profile "$PROFILE"; then
    echo "Stopping: catalog $cat was not deleted, so the Lakebase instance is kept (it is still billing)." >&2
    finish 1
  fi
done

# 4. Autoscaling project, if one exists (created in an earlier phase, see LIMITATIONS.md). Purge = hard delete.
if [ "$PG_FOUND" -eq 1 ]; then
  run "$HOME" "autoscaling project $PROJECT: delete (purge)" \
    databricks postgres delete-project "projects/$PROJECT" --purge --timeout 20m --profile "$PROFILE" || true
fi

# 5. Lakebase instance: removes the database, roles, and the App's database access with it.
if [ "$INST_FOUND" -eq 1 ]; then
  run "$HOME" "lakebase instance $INSTANCE: delete" \
    databricks database delete-database-instance "$INSTANCE" --profile "$PROFILE" || true
  wait_instance absent || true
fi

# 6. Workspace folders (no charge). The bundle state is removed by bundle destroy; check again first.
if [ "$SRC_FOUND" -eq 1 ]; then
  run "$HOME" "workspace folder /Workspace/Users/<me>/$SRC_DIR_NAME: delete" \
    databricks workspace delete "/Workspace/Users/$ME/$SRC_DIR_NAME" --recursive --profile "$PROFILE" || true
fi
probe databricks workspace get-status "/Workspace/Users/$ME/$BUNDLE_DIR_NAME" --profile "$PROFILE" -o json
if [ "$STATE" = "found" ]; then
  run "$HOME" "workspace folder /Workspace/Users/<me>/$BUNDLE_DIR_NAME: delete" \
    databricks workspace delete "/Workspace/Users/$ME/$BUNDLE_DIR_NAME" --recursive --profile "$PROFILE" || true
fi

# ---- verify ------------------------------------------------------------------
echo ""
echo "Re-checking that nothing is left (read-only):"
inventory
if [ "$ERROR_COUNT" -gt 0 ]; then
  echo "Could not verify $ERROR_COUNT item(s). Check them by hand." >&2
  finish 1
fi
if [ "$FOUND_COUNT" -gt 0 ]; then
  echo "Still present after the delete: $FOUND_COUNT item(s). Re-run this script, or check the FAILED lines above." >&2
  finish 2
fi
echo "Verified: nothing from this demo is left in profile $PROFILE. Nothing is billing."
finish 0
