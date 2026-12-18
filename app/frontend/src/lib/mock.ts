// =============================================================================
// Mock data, aligned with the real schema (sql/003, 005) and config
// (config/default.yaml, full.yaml). Used as a graceful fallback so the UI
// renders fully even when the FastAPI backend 404s / is being built in parallel.
// Every mock metric carries a realistic measurement_source.
// =============================================================================
import type {
  Health,
  SchemaResponse,
  WorkloadProfile,
  QueryCatalogEntry,
  RunSummaryRow,
  RunDetail,
  Sample,
  RunError,
  LogEntry,
  TableInfo,
} from './types';

export const GIB = 1024 ** 3;
export const TARGET_BYTES = 536870912000; // 500 GiB

// A believable "current" dataset ~ 62% loaded.
const CURRENT_BYTES = Math.round(TARGET_BYTES * 0.622);

export const mockHealth: Health = {
  status: 'ok',
  lakebase_state: 'ready',
  workspace: 'demo (Azure · westus2)',
  project: 'Retail Lakebase Stress Lab',
  branch: 'retail-stress-main',
  database: 'retail_stress',
  dataset_bytes: CURRENT_BYTES,
  dataset_target_bytes: TARGET_BYTES,
  pg_version: 16,
  region: 'westus2',
  cloud: 'azure',
  autoscaling_cu: { min: 1.0, max: 8.0, current: 2.5 },
  workers: [
    { worker_id: 'worker-01', state: 'healthy', connections: 18, inflight_ops: 42, last_heartbeat: iso(-2) },
    { worker_id: 'worker-02', state: 'healthy', connections: 20, inflight_ops: 51, last_heartbeat: iso(-1) },
    { worker_id: 'worker-03', state: 'idle', connections: 2, inflight_ops: 0, last_heartbeat: iso(-4) },
    { worker_id: 'worker-04', state: 'healthy', connections: 15, inflight_ops: 33, last_heartbeat: iso(-3) },
  ],
  last_run: null, // filled in below
};

function iso(secondsAgo: number): string {
  return new Date(Date.now() + secondsAgo * 1000).toISOString();
}
function isoMinutes(minAgo: number): string {
  return new Date(Date.now() - minAgo * 60_000).toISOString();
}

// ---- Schema & dataset -----------------------------------------------------
function ddlFor(t: TableInfo): string {
  const cols: string[] = [];
  t.pk.forEach((c) => cols.push(`    ${c.padEnd(16)} <pk>`));
  t.fks.forEach((fk) => cols.push(`    ${fk.column.padEnd(16)} REFERENCES ${fk.references_table}(${fk.references_column})`));
  cols.push('    -- ... remaining columns fetched from /api/schema in production');
  return [
    `CREATE TABLE ${t.schema}.${t.name} (`,
    cols.join(',\n'),
    `);`,
    ``,
    `-- rows: ~${t.rows.toLocaleString()}   total: (see stats)   pk: ${t.pk.join(', ') || 'n/a'}`,
  ].join('\n');
}

function tbl(t: Partial<TableInfo> & Pick<TableInfo, 'schema' | 'name'>): TableInfo {
  const merged: TableInfo = {
    description: '',
    pk: [],
    fks: [],
    rows: 0,
    table_bytes: 0,
    index_bytes: 0,
    total_bytes: 0,
    is_functional: true,
    is_calibration: false,
    ddl: `-- DDL for ${t.schema}.${t.name} (fetched from /api/schema in production)`,
    tested_by: [],
    ...t,
  };
  if (!merged.total_bytes) merged.total_bytes = merged.table_bytes + merged.index_bytes;
  merged.ddl = ddlFor(merged);
  return merged;
}

export const mockSchema: SchemaResponse = {
  schemas: [
    { name: 'retail_core', description: 'Master / dimensional retail entities (synthetic).' },
    { name: 'retail_ops', description: 'Operational + inventory tables (synthetic).' },
    { name: 'retail_bench', description: 'Benchmark payloads, hot keys, workload profiles.' },
    { name: 'retail_results', description: 'Test runs, aggregated samples, metrics, errors.' },
    { name: 'retail_admin', description: 'Demo config, checkpoints, locks, run control.' },
  ],
  tables: [
    // retail_core
    tbl({ schema: 'retail_core', name: 'brands', description: 'Fashion banners / concepts.', pk: ['brand_id'], rows: 240, table_bytes: 0.02 * GIB, index_bytes: 0.004 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'countries', description: 'ISO countries + currency.', pk: ['country_id'], rows: 195, table_bytes: 0.001 * GIB, index_bytes: 0.0005 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'regions', description: 'Regions grouped by macro-region.', pk: ['region_id'], fks: [{ column: 'country_id', references_table: 'retail_core.countries', references_column: 'country_id' }], rows: 1_200, table_bytes: 0.002 * GIB, index_bytes: 0.001 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'customer_segments', description: 'Customer segmentation + discount rate.', pk: ['segment_id'], rows: 24, table_bytes: 0.0004 * GIB, index_bytes: 0.0002 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'suppliers', description: 'Supplier master + reliability.', pk: ['supplier_id'], fks: [{ column: 'country_id', references_table: 'retail_core.countries', references_column: 'country_id' }], rows: 3_500, table_bytes: 0.02 * GIB, index_bytes: 0.006 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'categories', description: 'Hierarchical product categories.', pk: ['category_id'], fks: [{ column: 'parent_id', references_table: 'retail_core.categories', references_column: 'category_id' }], rows: 4_800, table_bytes: 0.01 * GIB, index_bytes: 0.005 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'warehouses', description: 'Distribution warehouses + geo.', pk: ['warehouse_id'], fks: [{ column: 'region_id', references_table: 'retail_core.regions', references_column: 'region_id' }], rows: 640, table_bytes: 0.002 * GIB, index_bytes: 0.001 * GIB, tested_by: ['select'] }),
    tbl({ schema: 'retail_core', name: 'stores', description: 'Physical + online stores.', pk: ['store_id'], fks: [{ column: 'brand_id', references_table: 'retail_core.brands', references_column: 'brand_id' }, { column: 'region_id', references_table: 'retail_core.regions', references_column: 'region_id' }], rows: 42_000, table_bytes: 0.6 * GIB, index_bytes: 0.15 * GIB, tested_by: ['select', 'update'] }),
    tbl({ schema: 'retail_core', name: 'customers', description: 'Pseudonymous synthetic customers (no PII).', pk: ['customer_id'], fks: [{ column: 'segment_id', references_table: 'retail_core.customer_segments', references_column: 'segment_id' }, { column: 'country_id', references_table: 'retail_core.countries', references_column: 'country_id' }], rows: 48_000_000, table_bytes: 9.2 * GIB, index_bytes: 3.1 * GIB, tested_by: ['select', 'insert', 'update'] }),
    tbl({ schema: 'retail_core', name: 'products', description: 'Product master.', pk: ['product_id'], fks: [{ column: 'brand_id', references_table: 'retail_core.brands', references_column: 'brand_id' }, { column: 'category_id', references_table: 'retail_core.categories', references_column: 'category_id' }, { column: 'supplier_id', references_table: 'retail_core.suppliers', references_column: 'supplier_id' }], rows: 2_400_000, table_bytes: 2.3 * GIB, index_bytes: 0.8 * GIB, tested_by: ['select', 'update'] }),
    tbl({ schema: 'retail_core', name: 'product_variants', description: 'SKU-level variants (size/color).', pk: ['variant_id'], fks: [{ column: 'product_id', references_table: 'retail_core.products', references_column: 'product_id' }], rows: 14_500_000, table_bytes: 3.1 * GIB, index_bytes: 1.4 * GIB, tested_by: ['select', 'update'] }),
    tbl({ schema: 'retail_core', name: 'promotions', description: 'Promotions + rules.', pk: ['promotion_id'], rows: 8_200, table_bytes: 0.03 * GIB, index_bytes: 0.008 * GIB, tested_by: ['select'] }),
    // retail_ops
    tbl({ schema: 'retail_ops', name: 'inventory', description: 'Per-location stock levels.', pk: ['inventory_id'], fks: [{ column: 'variant_id', references_table: 'retail_core.product_variants', references_column: 'variant_id' }, { column: 'store_id', references_table: 'retail_core.stores', references_column: 'store_id' }, { column: 'warehouse_id', references_table: 'retail_core.warehouses', references_column: 'warehouse_id' }], rows: 96_000_000, table_bytes: 42 * GIB, index_bytes: 18 * GIB, tested_by: ['select', 'update'] }),
    tbl({ schema: 'retail_ops', name: 'inventory_movements', description: 'Stock movement ledger.', pk: ['movement_id'], fks: [{ column: 'variant_id', references_table: 'retail_core.product_variants', references_column: 'variant_id' }], rows: 180_000_000, table_bytes: 24 * GIB, index_bytes: 9 * GIB, tested_by: ['select', 'insert'] }),
    tbl({ schema: 'retail_ops', name: 'orders', description: 'Customer orders (multi-channel).', pk: ['order_id'], fks: [{ column: 'customer_id', references_table: 'retail_core.customers', references_column: 'customer_id' }, { column: 'store_id', references_table: 'retail_core.stores', references_column: 'store_id' }, { column: 'promotion_id', references_table: 'retail_core.promotions', references_column: 'promotion_id' }], rows: 320_000_000, table_bytes: 78 * GIB, index_bytes: 34 * GIB, tested_by: ['select', 'insert', 'update'] }),
    tbl({ schema: 'retail_ops', name: 'order_items', description: 'Order line items.', pk: ['order_item_id'], fks: [{ column: 'order_id', references_table: 'retail_ops.orders', references_column: 'order_id' }, { column: 'variant_id', references_table: 'retail_core.product_variants', references_column: 'variant_id' }], rows: 880_000_000, table_bytes: 62 * GIB, index_bytes: 28 * GIB, tested_by: ['select', 'insert'] }),
    tbl({ schema: 'retail_ops', name: 'payments', description: 'Order payments + auth status.', pk: ['payment_id'], fks: [{ column: 'order_id', references_table: 'retail_ops.orders', references_column: 'order_id' }], rows: 330_000_000, table_bytes: 26 * GIB, index_bytes: 11 * GIB, tested_by: ['select', 'insert'] }),
    tbl({ schema: 'retail_ops', name: 'shipments', description: 'Order shipments + tracking.', pk: ['shipment_id'], fks: [{ column: 'order_id', references_table: 'retail_ops.orders', references_column: 'order_id' }, { column: 'dest_region_id', references_table: 'retail_core.regions', references_column: 'region_id' }], rows: 300_000_000, table_bytes: 22 * GIB, index_bytes: 9 * GIB, tested_by: ['select', 'update'] }),
    tbl({ schema: 'retail_ops', name: 'returns', description: 'Return requests.', pk: ['return_id'], fks: [{ column: 'order_id', references_table: 'retail_ops.orders', references_column: 'order_id' }, { column: 'order_item_id', references_table: 'retail_ops.order_items', references_column: 'order_item_id' }], rows: 42_000_000, table_bytes: 4.2 * GIB, index_bytes: 1.6 * GIB, tested_by: ['select', 'insert'] }),
    tbl({ schema: 'retail_ops', name: 'customer_events', description: 'Behavioral events (view/cart/search).', pk: ['event_id'], fks: [{ column: 'customer_id', references_table: 'retail_core.customers', references_column: 'customer_id' }], rows: 1_200_000_000, table_bytes: 96 * GIB, index_bytes: 14 * GIB, tested_by: ['select', 'insert', 'delete'] }),
    tbl({ schema: 'retail_ops', name: 'product_reviews', description: 'Synthetic product reviews.', pk: ['review_id'], fks: [{ column: 'product_id', references_table: 'retail_core.products', references_column: 'product_id' }, { column: 'customer_id', references_table: 'retail_core.customers', references_column: 'customer_id' }], rows: 68_000_000, table_bytes: 12 * GIB, index_bytes: 4 * GIB, tested_by: ['select', 'insert'] }),
    tbl({ schema: 'retail_ops', name: 'store_events', description: 'Store operational events.', pk: ['store_event_id'], fks: [{ column: 'store_id', references_table: 'retail_core.stores', references_column: 'store_id' }], rows: 24_000_000, table_bytes: 3.6 * GIB, index_bytes: 1.1 * GIB, tested_by: ['select', 'insert'] }),
    // retail_bench (calibration)
    tbl({ schema: 'retail_bench', name: 'benchmark_payloads', description: 'Wide calibration rows to tune physical size toward the 500 GiB target.', pk: ['payload_id'], rows: 38_000_000, table_bytes: 30 * GIB, index_bytes: 1.2 * GIB, is_functional: false, is_calibration: true, tested_by: [] }),
    tbl({ schema: 'retail_bench', name: 'benchmark_hot_keys', description: 'Deliberately hot keys for contention scenarios.', pk: ['hot_key_id'], rows: 1_000, table_bytes: 0.001 * GIB, index_bytes: 0.0005 * GIB, is_functional: false, is_calibration: false, tested_by: ['update'] }),
    tbl({ schema: 'retail_bench', name: 'benchmark_workload_profiles', description: 'Versioned declarative workload profiles.', pk: ['profile_id'], rows: 12, table_bytes: 0.0006 * GIB, index_bytes: 0.0003 * GIB, is_functional: false, tested_by: ['select'] }),
    tbl({ schema: 'retail_bench', name: 'benchmark_checkpoints', description: 'Resumable load progress checkpoints.', pk: ['checkpoint_id'], rows: 4_800, table_bytes: 0.002 * GIB, index_bytes: 0.001 * GIB, is_functional: false, tested_by: [] }),
  ],
  dataset: {
    functional_bytes: Math.round(CURRENT_BYTES * 0.9),
    calibration_bytes: Math.round(CURRENT_BYTES * 0.1),
    total_bytes: CURRENT_BYTES,
    target_bytes: TARGET_BYTES,
    seed: 42,
    time_window: { start: '2021-01-01', end: '2025-12-31' },
    created_at: isoMinutes(60 * 26),
  },
};

// ---- Profiles -------------------------------------------------------------
export const mockProfiles: WorkloadProfile[] = [
  {
    profile_id: 'mixed_70_20_10',
    version: 3,
    description: 'Balanced OLTP: 70% reads, 20% inserts, 10% updates. Zipf hot keys.',
    definition: { rw_mix: { read: 70, write: 30 }, operations: ['point_lookup', 'insert_order', 'update_inventory'], concurrency: 100, hot_key_pct: 15, key_distribution: 'zipf' },
  },
  {
    profile_id: 'read_heavy_95_05',
    version: 2,
    description: 'Read-dominant catalog browsing with occasional writes.',
    definition: { rw_mix: { read: 95, write: 5 }, operations: ['point_lookup', 'range_scan'], concurrency: 250, hot_key_pct: 8, key_distribution: 'zipf' },
  },
  {
    profile_id: 'write_burst_40_60',
    version: 1,
    description: 'Write-heavy burst simulating Black Friday order intake.',
    definition: { rw_mix: { read: 40, write: 60 }, operations: ['insert_order', 'insert_order_item', 'update_inventory'], concurrency: 100, hot_key_pct: 25, key_distribution: 'zipf' },
  },
  {
    profile_id: 'hot_key_contention',
    version: 1,
    description: 'Concentrated writes on benchmark_hot_keys to measure contention & deadlocks.',
    definition: { rw_mix: { read: 20, write: 80 }, operations: ['update_hot_key'], concurrency: 50, hot_key_pct: 90, key_distribution: 'zipf' },
  },
  {
    profile_id: 'boundary_olap',
    version: 1,
    description: 'Boundary / OLAP-ish aggregations to find where Lakebase OLTP degrades.',
    definition: { rw_mix: { read: 100, write: 0 }, operations: ['agg_sales_by_region', 'join_orders_customers'], concurrency: 25, hot_key_pct: 0, key_distribution: 'uniform' },
  },
];

// ---- Query catalog --------------------------------------------------------
export const mockQueries: QueryCatalogEntry[] = [
  { query_key: 'point_lookup_product', query_type: 'point', table_name: 'retail_core.products', is_oltp: true, logical_sql: 'SELECT * FROM retail_core.products WHERE product_id = $1', description: 'Primary-key point lookup on products.' },
  { query_key: 'point_lookup_variant', query_type: 'point', table_name: 'retail_core.product_variants', is_oltp: true, logical_sql: 'SELECT * FROM retail_core.product_variants WHERE variant_id = $1', description: 'PK point lookup on SKU variant.' },
  { query_key: 'range_recent_orders', query_type: 'range', table_name: 'retail_ops.orders', is_oltp: true, logical_sql: 'SELECT order_id, grand_total, order_ts FROM retail_ops.orders WHERE customer_id = $1 ORDER BY order_ts DESC LIMIT 50', description: 'Recent orders for a customer (indexed range).' },
  { query_key: 'inventory_for_store', query_type: 'range', table_name: 'retail_ops.inventory', is_oltp: true, logical_sql: 'SELECT variant_id, quantity, reserved FROM retail_ops.inventory WHERE store_id = $1 AND quantity > 0', description: 'Available stock for a store.' },
  { query_key: 'join_order_detail', query_type: 'join', table_name: 'retail_ops.orders', is_oltp: true, logical_sql: 'SELECT o.order_id, oi.variant_id, oi.quantity, oi.line_total FROM retail_ops.orders o JOIN retail_ops.order_items oi ON oi.order_id = o.order_id WHERE o.order_id = $1', description: 'Order header + line items join.' },
  { query_key: 'agg_sales_by_region', query_type: 'agg', table_name: 'retail_ops.orders', is_oltp: false, logical_sql: 'SELECT r.macro_region, count(*) orders, sum(o.grand_total) revenue FROM retail_ops.orders o JOIN retail_core.stores s ON s.store_id=o.store_id JOIN retail_core.regions r ON r.region_id=s.region_id WHERE o.order_ts >= $1 GROUP BY 1', description: 'Boundary/OLAP: revenue by macro-region.' },
  { query_key: 'agg_top_products', query_type: 'agg', table_name: 'retail_ops.order_items', is_oltp: false, logical_sql: 'SELECT variant_id, sum(quantity) units FROM retail_ops.order_items GROUP BY 1 ORDER BY units DESC LIMIT 100', description: 'Boundary/OLAP: top-selling variants.' },
  { query_key: 'insert_order', query_type: 'write', table_name: 'retail_ops.orders', is_oltp: true, logical_sql: 'INSERT INTO retail_ops.orders (...) VALUES (...) RETURNING order_id', description: 'Write path, new order (controlled; disabled in Explorer).' },
];

// ---- Runs -----------------------------------------------------------------
const scenarioKeys = [
  { key: 'A_baseline', label: 'Baseline point lookups' },
  { key: 'B_range', label: 'Indexed range scans' },
  { key: 'C_writes', label: 'Order write path' },
  { key: 'D_mixed', label: 'Mixed OLTP' },
  { key: 'E_ramp', label: 'Concurrency ramp' },
  { key: 'F_hotkeys', label: 'Hot-key contention' },
  { key: 'G_boundary', label: 'Boundary / OLAP' },
];

export const mockRuns: RunSummaryRow[] = [
  { run_id: 'run_2f8a41', profile_id: 'mixed_70_20_10', mode: 'validation', started_at: isoMinutes(240), finished_at: isoMinutes(228), status: 'PASSED', concurrency: 100, dataset_bytes: Math.round(TARGET_BYTES * 0.02), summary: { throughput_ops: 12840, lat_p50_ms: 3.1, lat_p95_ms: 18.4, lat_p99_ms: 41.2, error_rate_pct: 0.04, total_ops: 9_200_000, timeouts: 3 } },
  { run_id: 'run_7c1b90', profile_id: 'read_heavy_95_05', mode: 'validation', started_at: isoMinutes(180), finished_at: isoMinutes(171), status: 'PASSED', concurrency: 250, dataset_bytes: Math.round(TARGET_BYTES * 0.02), summary: { throughput_ops: 31200, lat_p50_ms: 2.2, lat_p95_ms: 11.9, lat_p99_ms: 28.7, error_rate_pct: 0.01, total_ops: 16_800_000, timeouts: 0 } },
  { run_id: 'run_9d4e02', profile_id: 'write_burst_40_60', mode: 'full', started_at: isoMinutes(150), finished_at: isoMinutes(96), status: 'WARNING', status_reason: 'p99 exceeded 150ms threshold during ramp to 500', concurrency: 500, dataset_bytes: CURRENT_BYTES, summary: { throughput_ops: 18400, lat_p50_ms: 6.8, lat_p95_ms: 62.1, lat_p99_ms: 188.4, error_rate_pct: 0.42, total_ops: 58_400_000, timeouts: 41 } },
  { run_id: 'run_a11c73', profile_id: 'hot_key_contention', mode: 'validation', started_at: isoMinutes(90), finished_at: isoMinutes(84), status: 'FAILED', status_reason: 'deadlock rate + error rate exceeded criteria under contention', concurrency: 50, dataset_bytes: Math.round(TARGET_BYTES * 0.02), summary: { throughput_ops: 2100, lat_p50_ms: 9.2, lat_p95_ms: 140.0, lat_p99_ms: 420.0, error_rate_pct: 3.8, total_ops: 640_000, timeouts: 88 } },
  { run_id: 'run_c93f18', profile_id: 'mixed_70_20_10', mode: 'smoke', started_at: isoMinutes(30), finished_at: isoMinutes(29), status: 'PASSED', concurrency: 10, dataset_bytes: Math.round(1 * GIB), summary: { throughput_ops: 4200, lat_p50_ms: 1.9, lat_p95_ms: 8.1, lat_p99_ms: 19.4, error_rate_pct: 0.0, total_ops: 240_000, timeouts: 0 } },
];

// The most recent completed run drives the Overview "last run" tile.
mockHealth.last_run = mockRuns[mockRuns.length - 1];

export function mockRunDetail(runId: string): RunDetail {
  const base = mockRuns.find((r) => r.run_id === runId) ?? mockRuns[0];
  return {
    ...base,
    workspace: mockHealth.workspace,
    project: mockHealth.project,
    branch: mockHealth.branch,
    database: mockHealth.database,
    duration_target_s: 600,
    random_seed: 42,
    scenarios: scenarioKeys.map((s, i) => ({
      scenario_key: s.key,
      description: s.label,
      started_at: isoMinutes(60 - i * 6),
      finished_at: isoMinutes(56 - i * 6),
      concurrency: [1, 5, 10, 25, 50, 100, 25][i],
      status: (base.status === 'FAILED' && i >= 5 ? 'FAILED' : 'PASSED') as RunDetail['status'],
      progress_pct: 100,
    })),
  };
}

export function mockSamples(runId: string): Sample[] {
  // Deterministic-ish synthetic time series across a ramp.
  const out: Sample[] = [];
  const ramp = [1, 5, 10, 25, 50, 100, 250, 500];
  let t = 0;
  const seedBias = runId.charCodeAt(runId.length - 1) % 5;
  for (let level = 0; level < ramp.length; level++) {
    const conc = ramp[level];
    for (let w = 0; w < 6; w++) {
      const wobble = Math.sin((t + seedBias) / 2) * 0.12 + 1;
      const base = 320 * conc;
      out.push({
        scenario_key: 'E_ramp',
        window_start: new Date(Date.now() - (48 - t) * 5000).toISOString(),
        window_seconds: 5,
        concurrency_observed: conc,
        throughput_ops: Math.round(base * wobble),
        throughput_tps: Math.round(base * wobble * 0.3),
        lat_p50_ms: +(1.6 + conc * 0.01 * wobble).toFixed(2),
        lat_p95_ms: +(6 + conc * 0.09 * wobble).toFixed(2),
        lat_p99_ms: +(14 + conc * 0.32 * wobble).toFixed(2),
        ops_failed: conc > 250 ? Math.round(Math.random() * 6) : Math.round(Math.random() * 1),
        timeouts: conc > 250 ? Math.round(Math.random() * 3) : 0,
        conns_active: Math.min(conc, 500),
        commits: Math.round(base * wobble * 0.28),
        rollbacks: conc > 250 ? Math.round(Math.random() * 4) : 0,
        measurement_source: 'client',
        cpu_pct: Math.min(96, 12 + conc * 0.17 * wobble),
        storage_bytes: CURRENT_BYTES + t * 4_000_000,
        autoscaling_cu: Math.min(8, 1 + conc * 0.014),
        bytes_written: Math.round(base * wobble * 512),
      });
      t++;
    }
  }
  return out;
}

export const mockErrors: RunError[] = [
  { sqlstate: '40P01', error_class: 'deadlock', message_redacted: 'deadlock detected on retail_bench.benchmark_hot_keys', count: 62 },
  { sqlstate: '57014', error_class: 'timeout', message_redacted: 'canceling statement due to statement timeout', count: 41 },
  { sqlstate: '53300', error_class: 'conn', message_redacted: 'too many connections for role', count: 12 },
  { sqlstate: '23505', error_class: 'integrity', message_redacted: 'duplicate key value violates unique constraint', count: 4 },
];

export function mockLogs(): LogEntry[] {
  const levels: LogEntry['level'][] = ['info', 'info', 'info', 'warn', 'debug', 'error'];
  const scenarios = scenarioKeys.map((s) => s.key);
  const msgs = [
    'scenario started',
    'ramping concurrency to next level',
    'pool saturated, applying backpressure',
    'p99 latency above soft threshold',
    'connection recycled after idle timeout',
    'deadlock detected, retrying with backoff',
    'checkpoint written',
    'sample window aggregated',
  ];
  const out: LogEntry[] = [];
  for (let i = 0; i < 40; i++) {
    out.push({
      ts: new Date(Date.now() - i * 2200).toISOString(),
      level: levels[i % levels.length],
      scenario: scenarios[i % scenarios.length],
      message: msgs[i % msgs.length],
    });
  }
  return out;
}
