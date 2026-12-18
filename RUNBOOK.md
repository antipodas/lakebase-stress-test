# Runbook, Retail Performance Lab

Prereqs: Databricks CLI ≥ 0.285, profile `demo`, local `psql`
(v14+ ok for PG16), Python 3.10+ with `pip install -e .`.

## 1. Discover (read-only)
```bash
python notebooks/01_discover_environment.py   #
```

## 2. Bootstrap (creates isolated project + schemas)
```bash
python scripts/bootstrap.py --profile demo --wait
```
Creates project `retail-stress-lab`, branch `retail-stress-main`, db `retail_stress`,
5 schemas, 38 tables, seed data. Refuses to touch a pre-existing project.

## 3. Dry run (no resources, no data)
```bash
python scripts/run.py --mode dry_run --profile-id mixed_70_20_10
```

## 4. Generate datasets
```bash
python scripts/generate.py --mode smoke_test       --profile demo   # ~1 GiB
python scripts/generate.py --mode validation_test  --profile demo   # ~10 GiB
# FULL requires the phrase:
python scripts/generate.py --mode full_test --profile demo --confirm "CONFIRM FULL 500GB"
```
Resumable: re-run the same command; it continues from `benchmark_checkpoints`.

## 5. Run benchmarks
```bash
python scripts/run.py --mode validation_test --profile-id mixed_70_20_10 --run --profile demo
```
Or use the App (Run Test tab). Scenarios A-L: baseline, read-heavy, mixed,
write-heavy, checkout tx, hot-keys, batch-vs-single, complex selects,
connection churn, ramp, spike, soak.

## 6. Validate size & integrity
```bash
psql "$DSN" -f sql/007_validation_queries.sql
```

## 6b. Async worker (how the App runs long work)
The App never runs generation/benchmarks in the HTTP process. It writes a job spec
to `retail_admin.demo_config` and triggers a **Databricks Job** via
`w.jobs.run_now(job_id, job_parameters={job_id, mode})`.
- Deploy the worker Job: `databricks bundle deploy -t dev --profile demo`
- The App finds the Job by name (`lakebase-stress-test-worker`, env `STRESSLAB_WORKER_JOB_NAME`).
  To pin an id instead, set `STRESSLAB_WORKER_JOB_ID`. Grant the App's service principal
  `CAN_MANAGE_RUN` on the Job (see `resources/permissions.yaml`).

## 7. Run the App locally
```bash
uvicorn app.backend.main:app --reload --port 8000        # backend
cd app/frontend && npm install && npm run dev            # UI (proxies /api → :8000)
# production: npm run build  → backend serves app/frontend/dist
```

## Cancel / reset / cleanup
- **Cancel a run**: App → Run Test → Cancel, or `POST /api/runs/{id}/cancel`.
- **Reset data** (keep resources): truncate retail_core/ops/bench and delete checkpoints.
- **Cleanup resources** (never automatic): delete ONLY `retail-stress-lab`:
  ```bash
  databricks postgres delete-project projects/retail-stress-lab --profile demo
  ```
  Verify against `retail_admin.managed_resources` first. Do NOT delete
  a pre-existing project.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `unknown command postgres` | CLI < 0.285, upgrade. |
| endpoint not ACTIVE | wait 1-2 min; re-run bootstrap (idempotent). |
| OAuth token expired | tokens last ~1h; regenerated automatically by the pool/`db.py`. |
| `permission denied for schema public` | work in `retail_stress`, not `postgres`. |
| size over target after load | indexes are built before calibration; if you used `--no-indexes`, size excludes them. |
| double-run rejected (409) | a lock is held in `retail_admin.run_locks`; wait or clear an expired lock. |
