-- =============================================================================
-- 007, Validation & size-report queries (via psql on `retail_stress`)
-- =============================================================================
-- Integrity checks + physical size breakdown. Size numbers here are
-- measurement_source = lakebase_pg (Postgres catalog), NOT client estimates.
-- Run with: psql ... -f 007_validation_queries.sql
-- =============================================================================

\echo '== Schema presence =='
SELECT nspname FROM pg_namespace
 WHERE nspname IN ('retail_core','retail_ops','retail_bench','retail_results','retail_admin')
 ORDER BY 1;

\echo '== Table + row counts (live estimate) =='
SELECT schemaname, relname AS table_name, n_live_tup AS approx_rows
  FROM pg_stat_user_tables
 WHERE schemaname LIKE 'retail_%'
 ORDER BY schemaname, relname;

\echo '== Size breakdown per table (table / index / toast / total) [lakebase_pg] =='
SELECT
  n.nspname AS schema,
  c.relname AS table_name,
  pg_size_pretty(pg_table_size(c.oid))            AS table_bytes,
  pg_size_pretty(pg_indexes_size(c.oid))          AS index_bytes,
  pg_size_pretty(COALESCE(pg_total_relation_size(c.reltoastrelid),0)) AS toast_bytes,
  pg_size_pretty(pg_total_relation_size(c.oid))   AS total_bytes,
  pg_total_relation_size(c.oid)                   AS total_bytes_raw
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname LIKE 'retail_%' AND c.relkind = 'r'
ORDER BY pg_total_relation_size(c.oid) DESC;

\echo '== Functional vs calibration payload (bytes) [lakebase_pg] =='
SELECT
  'functional_dataset' AS kind,
  pg_size_pretty(SUM(pg_total_relation_size(c.oid))) AS size,
  SUM(pg_total_relation_size(c.oid)) AS size_raw
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname IN ('retail_core','retail_ops') AND c.relkind='r'
UNION ALL
SELECT
  'calibration_payload',
  pg_size_pretty(pg_total_relation_size('retail_bench.benchmark_payloads')),
  pg_total_relation_size('retail_bench.benchmark_payloads');

\echo '== Total dataset size across retail schemas [lakebase_pg] =='
SELECT
  pg_size_pretty(SUM(pg_total_relation_size(c.oid))) AS total_size,
  SUM(pg_total_relation_size(c.oid))                 AS total_size_raw
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname IN ('retail_core','retail_ops','retail_bench') AND c.relkind='r';

\echo '== Referential integrity spot-checks (should all return 0) =='
SELECT 'orphan_order_items' AS check, count(*) AS violations
  FROM retail_ops.order_items oi
  LEFT JOIN retail_ops.orders o ON o.order_id = oi.order_id
 WHERE o.order_id IS NULL
UNION ALL
SELECT 'orphan_variants', count(*)
  FROM retail_core.product_variants v
  LEFT JOIN retail_core.products p ON p.product_id = v.product_id
 WHERE p.product_id IS NULL
UNION ALL
SELECT 'orphan_payments', count(*)
  FROM retail_ops.payments pm
  LEFT JOIN retail_ops.orders o ON o.order_id = pm.order_id
 WHERE o.order_id IS NULL;

\echo '== Primary key presence (every retail table must have one) =='
SELECT n.nspname AS schema, c.relname AS table_name,
       (con.conname IS NOT NULL) AS has_pk
FROM pg_class c
JOIN pg_namespace n ON n.oid=c.relnamespace
LEFT JOIN pg_constraint con ON con.conrelid=c.oid AND con.contype='p'
WHERE n.nspname LIKE 'retail_%' AND c.relkind='r'
ORDER BY has_pk, schema, table_name;
