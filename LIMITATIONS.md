# Limitations & Known Constraints

Honest record of what is configured vs observed, and what the environment does
or doesn't support (req 1.4 / 14).

## Environment (Phase 0, 2026-08-07, `demo`, Azure westus2)
- Lakebase **available**. A pre-existing project exists and
  is **protected**, this demo never touches it. A new isolated project
  `retail-stress-lab` was created instead.
- User is workspace admin; can create catalogs, apps, jobs.

## Lakebase resource model, instance vs Autoscaling project (IMPORTANT)
- The demo first created an **Autoscaling project** (`postgres create-project`,
  `retail-stress-lab`). In this workspace that path did **not** support:
  (a) App service-principal → Postgres identity federation (managed-role API
  404s; no auto-provision on connect), nor (b) UC catalog registration
  (`create-database-catalog` → "Database instance not found").
- **Resolution:** the primary connection uses a **database-API instance**
  `retail-stress-lab` (created via `database create-database-instance`). This
  path supports BOTH: UC catalog `lakebase` registered successfully, and the App
  SP connects via a federated role created with
  `database create-database-instance-role <instance> <sp-uuid> --identity-type SERVICE_PRINCIPAL`
  plus schema grants. The App is fully live (`/api/health` healthy).
- The Autoscaling project was deleted after the test and nothing from it remains.
  If you create one again for the branching scenario (O), `scripts/teardown.sh`
  finds and removes it.
- **Takeaway:** for App-integrated Lakebase in this workspace, prefer the
  `database` instance model over the Autoscaling `postgres` project model.

## Sizing
- `pg_total_relation_size` includes indexes/TOAST. Calibration builds indexes
  **before** the payload top-up so the final total lands within tolerance. If you
  pass `--no-indexes`, the reported size excludes indexes.
- Compression: Postgres applies TOAST compression to wide text/jsonb. The payload
  uses mixed text + `bytea` random bytes to keep physical size realistic; exact
  bytes/row vary, so calibration is iterative (measure → top up).

## Metrics available vs not
- **client**: latency percentiles, throughput, errors, retries, conn counts, always.
- **lakebase_pg**: table/index/toast bytes, pg_stat connections, xact commit/rollback, always.
- **databricks_api** (CPU %, autoscaling CU timeline, cost): depends on which
  control-plane/system-table APIs are exposed to the App's principal. Where not
  available, metrics are tagged `not_available` rather than fabricated.

## Scale-to-zero / cold start / read replicas / branching replay
- Autoscaling supports scale-to-zero, read-only endpoints and branches. These
  scenarios (M/N/O) are implemented as opt-in and only run when the corresponding
  endpoint/branch exists and is authorized; they are **not** auto-provisioned.

## Cost
- 500 GiB ≈ **~175 $/mo** storage (Azure ~$0.35/GB-mo) + CU-hour compute during
  generation/tests. These are **configured/estimated** (`measurement_source=configured`),
  not observed billing. Full generation is multi-hour.

## Worker Job on serverless compute
- The async worker runs as a Databricks Job on serverless. Serverless ships a
  pinned base image: pinning core packages (numpy/pyyaml/databricks-sdk) in the
  job environment can fail the Python-kernel restart, so the job installs ONLY
  `psycopg[binary]` and relies on the base image for the rest.
- The base image's `databricks-sdk` may predate `w.database`, so the worker mints
  Lakebase credentials via the raw REST endpoint `POST /api/2.0/database/credentials`
  through `w.api_client.do(...)` (works on any SDK version). `WorkspaceClient()` is
  constructed with no args on the Runtime (ambient auth), with a profile only locally.

## Local tooling
- Local `psql` is v14 (client) connecting to PG16, fine for COPY/DDL used here.
- `databricks psql` is not supported for Autoscaling; direct `psql`/psycopg is used.
