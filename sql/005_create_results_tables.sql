-- =============================================================================
-- 005, Results & admin tables (via psql on `retail_stress`)
-- =============================================================================
-- Persist every run so results are queryable after the app closes. Samples are
-- aggregated by time window (not per-op by default). Every metric row carries a
-- `measurement_source` so client-side vs Lakebase-vs-API metrics never blur.
-- =============================================================================

-- ---- retail_results ----

CREATE TABLE IF NOT EXISTS retail_results.test_runs (
    run_id          TEXT PRIMARY KEY,                 -- uuid
    profile_id      TEXT NOT NULL,
    config_version  TEXT NOT NULL,
    mode            TEXT NOT NULL,                    -- smoke/validation/full/custom
    started_at      TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ,
    launched_by     TEXT NOT NULL,                    -- identity that launched it
    workspace       TEXT, project TEXT, branch TEXT, database TEXT,
    dataset_bytes   BIGINT,                           -- dataset size at test time
    concurrency     INT,
    duration_target_s INT,
    random_seed     BIGINT,
    artifact_version TEXT,                            -- git commit / build id
    driver_version  TEXT,
    runtime_version TEXT,
    status          TEXT NOT NULL DEFAULT 'INCOMPLETE', -- PASSED/WARNING/FAILED/CANCELLED/INCOMPLETE
    status_reason   TEXT,
    summary         JSONB
);

CREATE TABLE IF NOT EXISTS retail_results.test_scenarios (
    scenario_row_id BIGSERIAL PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    scenario_key    TEXT NOT NULL,                    -- A_baseline, F_hotkeys, ...
    started_at      TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ,
    concurrency     INT,
    status          TEXT,
    config          JSONB,
    UNIQUE (run_id, scenario_key)
);

-- Aggregated samples per time window (1/5/10s). NOT per-operation.
CREATE TABLE IF NOT EXISTS retail_results.test_samples (
    sample_id       BIGSERIAL PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    scenario_key    TEXT NOT NULL,
    window_start    TIMESTAMPTZ NOT NULL,
    window_seconds  INT NOT NULL,
    concurrency_requested INT,
    concurrency_observed  INT,
    ops_total       BIGINT, ops_ok BIGINT, ops_failed BIGINT,
    retries         BIGINT, timeouts BIGINT,
    throughput_ops  NUMERIC(12,2),
    throughput_tps  NUMERIC(12,2),
    lat_avg_ms      NUMERIC(12,3),
    lat_p50_ms      NUMERIC(12,3), lat_p75_ms NUMERIC(12,3), lat_p90_ms NUMERIC(12,3),
    lat_p95_ms      NUMERIC(12,3), lat_p99_ms NUMERIC(12,3), lat_p999_ms NUMERIC(12,3),
    lat_min_ms      NUMERIC(12,3), lat_max_ms NUMERIC(12,3),
    commits         BIGINT, rollbacks BIGINT, deadlocks BIGINT,
    conns_open      INT, conns_active INT, conns_failed INT,
    measurement_source TEXT NOT NULL DEFAULT 'client'
);

CREATE TABLE IF NOT EXISTS retail_results.test_operation_metrics (
    op_metric_id    BIGSERIAL PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    scenario_key    TEXT NOT NULL,
    operation       TEXT NOT NULL,                    -- point_lookup / insert_order / ...
    table_name      TEXT,
    count           BIGINT,
    lat_p50_ms      NUMERIC(12,3), lat_p95_ms NUMERIC(12,3), lat_p99_ms NUMERIC(12,3),
    lat_avg_ms      NUMERIC(12,3),
    rows_affected   BIGINT,
    measurement_source TEXT NOT NULL DEFAULT 'client'
);

CREATE TABLE IF NOT EXISTS retail_results.test_errors (
    error_id        BIGSERIAL PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    scenario_key    TEXT,
    occurred_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    sqlstate        TEXT,                             -- never contains credentials
    error_class     TEXT,                             -- timeout/deadlock/integrity/conn/other
    message_redacted TEXT,
    count           BIGINT DEFAULT 1
);

-- Resource metrics captured from Postgres or Databricks APIs (NOT client).
CREATE TABLE IF NOT EXISTS retail_results.test_resource_metrics (
    resource_metric_id BIGSERIAL PRIMARY KEY,
    run_id          TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    metric_name     TEXT NOT NULL,                    -- cpu/storage/connections/autoscaling_cu...
    metric_value    NUMERIC(20,4),
    unit            TEXT,
    measurement_source TEXT NOT NULL                  -- lakebase_pg / databricks_api / not_available
);

CREATE TABLE IF NOT EXISTS retail_results.test_query_catalog (
    query_key       TEXT PRIMARY KEY,
    query_type      TEXT NOT NULL,                    -- point/range/join/agg/write
    table_name      TEXT,
    access_pattern  TEXT,
    is_oltp         BOOLEAN NOT NULL DEFAULT TRUE,    -- false = boundary/OLAP scenario
    logical_sql     TEXT NOT NULL,
    description     TEXT
);

CREATE TABLE IF NOT EXISTS retail_results.test_comparisons (
    comparison_id   BIGSERIAL PRIMARY KEY,
    baseline_run_id TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    candidate_run_id TEXT NOT NULL REFERENCES retail_results.test_runs(run_id) ON DELETE CASCADE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    delta           JSONB,
    verdict         TEXT                              -- regression/neutral/improvement
);

-- ---- retail_admin ----

CREATE TABLE IF NOT EXISTS retail_admin.demo_config (
    key             TEXT PRIMARY KEY,
    value           JSONB NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Single-row-per-name advisory lock table: prevents two destructive loads/runs.
CREATE TABLE IF NOT EXISTS retail_admin.run_locks (
    lock_name       TEXT PRIMARY KEY,                 -- 'generation' / 'benchmark'
    holder          TEXT NOT NULL,
    run_id          TEXT,
    acquired_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS retail_admin.load_registry (
    load_id         TEXT PRIMARY KEY,
    mode            TEXT NOT NULL,
    target_bytes    BIGINT NOT NULL,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    launched_by     TEXT,
    seed            BIGINT,
    status          TEXT NOT NULL DEFAULT 'running',  -- running/done/failed/cancelled
    bytes_observed  BIGINT,
    notes           TEXT
);

-- Audit of resources this demo created (so cleanup only touches its own).
CREATE TABLE IF NOT EXISTS retail_admin.managed_resources (
    resource_id     BIGSERIAL PRIMARY KEY,
    resource_type   TEXT NOT NULL,                    -- project/branch/endpoint/catalog/app/schema
    resource_name   TEXT NOT NULL,
    created_by_demo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    tags            JSONB
);
