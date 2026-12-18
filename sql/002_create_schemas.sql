-- =============================================================================
-- 002, Postgres schemas (run via psql against database `retail_stress`)
-- =============================================================================
-- Five logical schemas separating domain, ops, benchmark, results and admin.
-- Idempotent: safe to re-run.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS retail_core;     -- master / dimensional entities
CREATE SCHEMA IF NOT EXISTS retail_ops;      -- operational + inventory
CREATE SCHEMA IF NOT EXISTS retail_bench;    -- benchmark payloads, hot keys, profiles
CREATE SCHEMA IF NOT EXISTS retail_results;  -- runs, samples, metrics, errors
CREATE SCHEMA IF NOT EXISTS retail_admin;    -- config, checkpoints, locks, control

COMMENT ON SCHEMA retail_core    IS 'Master/dimensional retail entities (synthetic).';
COMMENT ON SCHEMA retail_ops     IS 'Operational + inventory tables (synthetic).';
COMMENT ON SCHEMA retail_bench   IS 'Benchmark payloads, hot keys, workload profiles.';
COMMENT ON SCHEMA retail_results IS 'Test runs, aggregated samples, metrics, errors.';
COMMENT ON SCHEMA retail_admin   IS 'Demo config, checkpoints, locks, run control.';
