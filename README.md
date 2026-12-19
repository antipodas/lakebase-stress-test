# Lakebase Stress Test

A controlled lab for stress-testing Databricks Lakebase (managed Postgres) on a synthetic
retail dataset. It generates a calibrated dataset of a target size, drives concurrent
workloads against it (ramps, spikes, soak runs, and scenarios), and reports results with
explicit provenance, so client-side latency is never presented as a database metric.

> Company names are fictional and every dataset is synthetic.

## What it does

- **Generates** a retail schema (brands, stores, customers, products, orders, payments,
  shipments, returns, and so on) at a target size. Generation is seeded and deterministic,
  loads with `COPY` in bounded batches, and resumes from checkpoints after a disconnect.
- **Calibrates** the physical size. Indexes are built before the payload is topped up, so
  the final size, measured from `pg_total_relation_size`, lands within tolerance.
- **Runs workloads**: point lookups, mixed read/write profiles, hot-key contention, ramps,
  spikes, and soak runs, with a configurable concurrency level and resource budget.
- **Reports** percentiles, throughput, errors, connection counts, and resource metrics per
  run, with success criteria evaluated for each run. Results can be compared against a
  baseline and exported as CSV, JSON, or a report.
- **Protects its own footprint**: every run takes a lock, and cleanup only touches
  resources the lab created and marked as its own.

## Architecture

| Plane | Component | Role |
|-------|-----------|------|
| Control | FastAPI backend plus a React UI, hosted as a Databricks App | Run lifecycle and state. It never runs long loads inside a request |
| Data | Lakebase Postgres database (`retail_stress`) | Retail tables, run configuration, and results, in five schemas |
| Execution | Async worker, run as a Databricks Job on serverless compute | Dataset generation and benchmark runs, away from the HTTP process |
| Observability | `retail_results` tables | Samples, operation metrics, errors, and resource metrics |

The app writes a job spec, triggers the worker Job, and polls progress from the results
tables. Generating hundreds of GiB and driving hundreds of concurrent connections would
exhaust a web process, so it stays out of it.

Every metric row carries a `measurement_source`:

| Source | Meaning |
|--------|---------|
| `client` | Measured in the benchmark client (latency, throughput, errors) |
| `lakebase_pg` | Read from Postgres catalog and statistics views (sizes, connections, transactions) |
| `databricks_api` | Read from control-plane APIs (autoscaling capacity), where the principal can see them |
| `configured` | A configured value, not an observation (for example, estimated storage cost) |
| `not_available` | Could not be captured, so it is reported as missing rather than estimated |

### Data model

| Schema | Tables | Contents |
|--------|-------:|----------|
| `retail_core` | 12 | Brands, countries, regions, segments, suppliers, categories, warehouses, stores, customers, products, variants, promotions |
| `retail_ops` | 10 | Inventory, movements, orders, order items, payments, shipments, returns, customer events, reviews, store events |
| `retail_bench` | 4 | Calibration payloads, hot keys, workload profiles, generation checkpoints |
| `retail_results` | 8 | Test runs, scenarios, samples, operation metrics, errors, resource metrics, query catalog, comparisons |
| `retail_admin` | 4 | Demo configuration, run locks, load registry, managed resources |

### Safety

Modes: `dry_run` (no resources, no data), `smoke_test` (about 1 GiB), `validation_test`
(about 10 GiB), and `full_test` (500 GiB). The full run needs an explicit confirmation
phrase. Double runs are blocked by run locks, each run has a budget, and runs can be
cancelled cooperatively.

## Verified run

Verified on an Azure workspace (CLI 1.20.0, Python 3.11, psql 14 client, Node 26) in one
session, with the commands in the sections below. Times are wall-clock on that run:

| Step | Command | Time | Result |
|------|---------|-----:|--------|
| Bootstrap | `scripts/bootstrap.py` | about 25 s (instance AVAILABLE in about 20 s) | instance `retail-stress-lab` (CU_1), database, 38 tables in 5 schemas, UC catalog |
| 1 GiB dataset | `scripts/generate.py --mode smoke_test` | 139 s | 992.28 MiB total, delta -3.10% (tolerance 5%), `within_tolerance=True` |
| Worker Job, UI, App | `scripts/deploy_app.sh` | about 4 min on the first run | App RUNNING, `/api/health` healthy |
| One workload | `scripts/run.py --mode smoke_test --profile-id read_heavy --scenarios B_read_heavy --run` | 2 min 6 s | PASSED, 0.00% errors |

Workload numbers (scenario B_read_heavy, 25 connections, 120 s, client-measured, from
`retail_results.test_runs`): 69,652 operations, 585 ops/s, p50 42.3 ms, p95 46.1 ms,
p99 52.6 ms, p99.9 142 ms, 0 errors, 0 timeouts. These are client-side latencies through the
connection pool, not server-side metrics.

## Prerequisites

- A Databricks workspace where **Lakebase database instances** are available, and a user who
  can create database instances and catalogs. The lab's catalog name is `lakebase_stress_demo`.
- Databricks CLI 0.285 or newer, with a configured profile (`demo` by default; pass
  `--profile <name>` to the scripts, or set `STRESSLAB_PROFILE` for `deploy_app.sh`).
- Python 3.10 or newer, and `psql` (a v14 or v16 client works against PostgreSQL 16).
- Node.js 18 or newer for the React UI.

## Configure

Everything environment-specific is discovered at run time, so there is nothing to edit for a
fresh workspace. The defaults are in `config/default.yaml`:

| Setting | Default | Notes |
|---------|---------|-------|
| `databricks.profile` | `demo` | Override with `--profile` on each script |
| `lakebase.tier` | `provisioned` | The database-instance path. `autoscaling` is an option, see `LIMITATIONS.md` |
| `lakebase.instance_name` | `retail-stress-lab` | Created by `bootstrap.py`. Change it if the name is taken |
| `lakebase.instance_dns` | empty | Discovered from the instance's read-write DNS. Set it only to pin a host |
| `databricks.uc_catalog` | `lakebase_stress_demo` | Falls back to `lakebase_stress_fallback` if the name is taken |

`PROTECTED_PROJECTS` in `scripts/bootstrap.py` lists pre-existing projects or instances the
lab must never touch. The lab only creates and deletes resources it names itself (the
cleanup path matches `ops.managed_project_marker`). Add other teams' names there if you share
a workspace.

## Deploy

The App needs its worker Job, its Lakebase database resource and a Postgres role for its
service principal. `scripts/deploy_app.sh` does all of it and is safe to re-run:

```bash
# 1. Lakebase instance, schemas and UC catalog (creates the instance, waits until AVAILABLE)
python scripts/bootstrap.py --profile demo

# 2. Dataset (about 1 GiB, about 2.5 minutes)
python scripts/generate.py --mode smoke_test --profile demo

# 3. Worker Job, UI build, App, schema grants
STRESSLAB_PROFILE=demo scripts/deploy_app.sh
```

`deploy_app.sh` builds the UI, deploys the worker Job with the bundle (dev mode, so the job
name is prefixed `[dev <user>]`), creates the App the first time with its `lakebase` database
resource (`CAN_CONNECT_AND_CREATE`) and its worker job resource (`CAN_MANAGE_RUN`), starts it,
syncs the source with the built UI, deploys it, and grants the App's service principal schema
privileges through `scripts/grant_app_role.py`. The App finds the worker by name
(`lakebase-stress-test-worker`); `STRESSLAB_WORKER_JOB_ID` pins an id instead.

Check the deployment with `databricks apps get lakebase-stress-test --profile demo` and
`curl` the App's `/api/health` with a user token. The health endpoint should report
`"status":"healthy"` and `"lakebase_state":"ready"`.

## Run a workload

```bash
python scripts/run.py --mode dry_run --profile-id mixed_70_20_10        # plan only, no resources
python scripts/run.py --mode smoke_test --profile-id read_heavy --scenarios B_read_heavy --run --profile demo   # about 2 minutes
```

The scenario keys are in `benchmark/runner.py` (`SCENARIO_PLAN`). The profiles are in
`benchmark/profiles.py`. Each run has a budget (`benchmark.budget`), takes a lock, and records
its samples and metrics in `retail_results`. You can also start runs from the App (Run Test).

Larger modes exist but cost more time and storage:

- `validation_test` (about 10 GiB): `scripts/generate.py --mode validation_test --parallel --workers 8`.
- `full_test` (500 GiB): hours of load and a continuous instance bill. It needs
  `--confirm "CONFIRM FULL 500GB"`. Do not run it on a shared demo workspace.

Generation resumes after a disconnect: rerun with `--load-id <id>` and without `--delete-first`.

## Run locally

```bash
cd app/frontend && npm install && npm run build && cd ../..
python -m uvicorn app.backend.main:app --reload --port 8000
```

The local backend uses your profile. Without an App, the worker is started as a local process
(the App never runs long work in its own process).

## Tests

```bash
.venv/bin/python -m pytest -q                              # offline (the SPA test needs the UI build)
STRESSLAB_LIVE=1 STRESSLAB_PROFILE=demo pytest tests/test_schema.py -v   # live checks, needs the instance
```

## Cost

**The Lakebase instance bills continuously while it runs**, even when no workload is active.
`retail-stress-lab` is a provisioned instance at **CU_1, the minimum capacity**, and its compute
is billed per hour for as long as it is AVAILABLE. The stored dataset (about 1 GiB) and the
results tables add storage cost, which is small. The App also consumes compute while it is
running. The App's cost figures are estimates (`measurement_source=configured`), not billing data.

To stop the instance when the demo is over (**not yet verified live**; the flag comes from the
CLI help for `databricks database update-database-instance`):

```bash
databricks database update-database-instance retail-stress-lab stopped --stopped --profile demo
# restart with:
databricks database update-database-instance retail-stress-lab stopped --stopped=false --profile demo
```

Stopping the instance makes the App's health report `"lakebase_state":"error"` until it is
started again. To remove the lab entirely, delete the instance, the App and the worker Job, and
drop the catalog and schemas, as described in `RUNBOOK.md`. Deleting the instance also deletes
its data.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `npm install` fails with `ERESOLVE` | The committed lockfile predates npm 11. `app/frontend/.npmrc` sets `legacy-peer-deps=true`. Use `npm install`, not `npm ci`. |
| `bootstrap.py`: `no Lakebase host` | The instance has no read-write DNS yet. Wait for AVAILABLE, or set `lakebase.instance_dns`. |
| `permission denied for schema retail_results` in the App | The App's Postgres role has only CONNECT. Run `scripts/grant_app_role.py <sp-application-id>` (`deploy_app.sh` does this in step 5). |
| `/api/health` returns `degraded` with `lakebase_state":"error"` | Check the error field. Permission errors mean the grants are missing. A stopped instance also shows this. |
| `apps create`: `no positional arguments are allowed` | Pass the App name only inside the `--json` body. `deploy_app.sh` already does this. |
| `Cannot deploy app ... not in RUNNING state` | Start the App first (`databricks apps start lakebase-stress-test`). `deploy_app.sh` starts it. |
| The worker Job is not found | The bundle prefixes job names in dev mode (`[dev <user>] ...`). The lookup matches the suffix. Run `databricks bundle deploy -t dev --profile <name>` first. |
| Dispatch fails inside the App | Grant the App's service principal `CAN_MANAGE_RUN` on the worker Job (`resources/permissions.yaml`). |
| `size over target after load` | Indexes are built before calibration. If you used `--no-indexes`, the reported size excludes them. |
| `double-run rejected (409)` | A lock is held in `retail_admin.run_locks`. Wait for the run to end, or clear an expired lock. |
| Generation stopped part way | Rerun the same command with `--load-id <id>`. |

## Repository layout

```
app/backend/       FastAPI app and the async worker
app/frontend/      React + TypeScript UI (Vite); .npmrc sets legacy-peer-deps
benchmark/         workload engine, connection pool, metrics, results store, scenarios
generator/         dataset generator, parallel loader, size calibration, checkpoints
stresslab/         configuration loader and database helpers
config/            default, smoke, validation, and full profiles
scripts/           bootstrap, generate, run, deploy_app, grant_app_role, scale_instance
sql/               ordered DDL, indexes, reference data, results tables, validation queries
notebooks/         Databricks notebooks for discovery, generation, and benchmarks
resources/         permissions and App/Job resource definitions (documentation; the bundle is databricks.yml)
tests/             offline tests (plus opt-in live tests)
```

See [`LIMITATIONS.md`](LIMITATIONS.md) for what the environment supports,
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the design, and [`RUNBOOK.md`](RUNBOOK.md) for
operator procedures.

## License

Apache License 2.0. See [LICENSE](LICENSE). Copyright 2026 Pedro Algaba.
