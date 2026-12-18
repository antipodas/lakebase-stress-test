// =============================================================================
// Shared TypeScript types, mirror the FastAPI /api contract.
// =============================================================================

export type MeasurementSource =
  | 'client'
  | 'lakebase_pg'
  | 'databricks_api'
  | 'configured'
  | 'not_available';

export type RunMode = 'dry_run' | 'smoke' | 'validation' | 'full' | 'custom';

export type RunStatus =
  | 'PASSED'
  | 'WARNING'
  | 'FAILED'
  | 'CANCELLED'
  | 'INCOMPLETE'
  | 'RUNNING';

export type LakebaseState =
  | 'ready'
  | 'scaling'
  | 'idle'
  | 'scaled_to_zero'
  | 'generating'
  | 'error'
  | 'unknown';

export type WorkerState = 'healthy' | 'degraded' | 'offline' | 'idle';

// ---- /api/health ----------------------------------------------------------
export interface Worker {
  worker_id: string;
  state: WorkerState;
  connections: number;
  last_heartbeat: string;
  inflight_ops?: number;
}

export interface Health {
  status: string;
  lakebase_state: LakebaseState;
  workspace: string;
  project: string;
  branch: string;
  database: string;
  dataset_bytes: number;
  dataset_target_bytes: number;
  last_run: RunSummaryRow | null;
  workers: Worker[];
  // Optional extras the backend may surface
  autoscaling_cu?: { min: number; max: number; current: number };
  // Lakebase capacity. Autoscaling tier reports min_cu/max_cu; provisioned reports cu.
  capacity?: {
    tier?: string;
    min_cu?: number | null; max_cu?: number | null;
    capacity?: string | null; cu?: number | null;
    state: string | null; source: string;
  };
  tier?: string;
  pg_version?: number;
  region?: string;
  cloud?: string;
}

// ---- /api/schema ----------------------------------------------------------
export interface SchemaInfo {
  name: string;
  description: string;
}

export interface ForeignKey {
  column: string;
  references_table: string;
  references_column: string;
}

export type OpKind = 'select' | 'insert' | 'update' | 'delete';

export interface TableInfo {
  schema: string;
  name: string;
  description: string;
  pk: string[];
  fks: ForeignKey[];
  rows: number;
  table_bytes: number;
  index_bytes: number;
  total_bytes: number;
  is_functional: boolean;
  is_calibration: boolean;
  ddl: string;
  // which write/read ops exercise this table (for the "tested by" column)
  tested_by?: OpKind[];
}

export interface DatasetInfo {
  functional_bytes: number;
  calibration_bytes: number;
  total_bytes: number;
  target_bytes: number;
  seed: number;
  time_window: { start: string; end: string };
  created_at: string;
}

export interface SchemaResponse {
  schemas: SchemaInfo[];
  tables: TableInfo[];
  dataset: DatasetInfo;
}

// ---- /api/profiles --------------------------------------------------------
export interface WorkloadProfile {
  profile_id: string;
  version: number;
  description: string;
  definition: ProfileDefinition;
}

export interface ProfileDefinition {
  rw_mix?: { read: number; write: number };
  operations?: string[];
  tables?: string[];
  concurrency?: number;
  hot_key_pct?: number;
  key_distribution?: 'uniform' | 'zipf';
  [k: string]: unknown;
}

// ---- /api/queries ---------------------------------------------------------
export interface QueryCatalogEntry {
  query_key: string;
  query_type: string; // point/range/join/agg/write
  table_name: string;
  is_oltp: boolean;
  logical_sql: string;
  description: string;
}

export interface QueryRunResult {
  rows: Record<string, unknown>[];
  elapsed_ms: number;
  measurement_source: MeasurementSource;
}

// ---- Run config -----------------------------------------------------------
export interface SuccessCriteria {
  max_error_rate_pct: number;
  max_p95_ms: number;
  max_p99_ms: number;
  min_throughput_ops: number;
  max_timeouts: number;
}

export interface RunConfig {
  concurrency: number;
  duration_s: number;
  operations: number;
  batch_size: number;
  pool_size: number;
  hot_key_pct: number;
  key_distribution: 'uniform' | 'zipf';
  rw_mix: { read: number; write: number };
  timeout_ms: number;
  retries: number;
  trace_level: 'off' | 'errors' | 'sampled' | 'full';
  target_branch: string;
  success_criteria: SuccessCriteria;
}

export interface CreateRunBody {
  mode: RunMode;
  profile_id: string;
  config: RunConfig;
}

export interface CreateRunResponse {
  run_id: string;
}

export interface DryRunResponse {
  plan: {
    estimated_ops: number;
    estimated_duration_s: number;
    resources: string[];
    warnings: string[];
  };
}

// ---- Runs -----------------------------------------------------------------
export interface RunSummary {
  throughput_ops?: number;
  lat_p50_ms?: number;
  lat_p95_ms?: number;
  lat_p99_ms?: number;
  error_rate_pct?: number;
  total_ops?: number;
  timeouts?: number;
  [k: string]: unknown;
}

export interface RunSummaryRow {
  run_id: string;
  profile_id: string;
  mode: RunMode;
  started_at: string;
  finished_at: string | null;
  status: RunStatus;
  status_reason?: string;
  concurrency: number;
  dataset_bytes: number;
  // null for INCOMPLETE runs (no headline metrics yet).
  summary: RunSummary | null;
}

export interface RunScenario {
  scenario_key: string;
  started_at: string;
  finished_at: string | null;
  concurrency: number;
  status: RunStatus;
  description?: string;
  progress_pct?: number;
}

export interface RunDetail extends RunSummaryRow {
  workspace?: string;
  project?: string;
  branch?: string;
  database?: string;
  duration_target_s?: number;
  random_seed?: number;
  config?: RunConfig;
  scenarios: RunScenario[];
}

export interface Sample {
  scenario_key: string;
  window_start: string;
  window_seconds: number;
  concurrency_observed: number;
  throughput_ops: number;
  throughput_tps: number;
  lat_p50_ms: number;
  lat_p95_ms: number;
  lat_p99_ms: number;
  ops_failed: number;
  timeouts: number;
  conns_active: number;
  commits: number;
  rollbacks: number;
  measurement_source: MeasurementSource;
  // optional resource metrics
  cpu_pct?: number;
  storage_bytes?: number;
  autoscaling_cu?: number;
  bytes_written?: number;
}

export interface RunError {
  sqlstate: string;
  error_class: string;
  message_redacted: string;
  count: number;
}

export interface CompareResponse {
  delta: Record<string, { baseline: number; candidate: number; delta_pct: number }>;
  verdict: 'regression' | 'neutral' | 'improvement';
}

// ---- Logs -----------------------------------------------------------------
export type LogLevel = 'debug' | 'info' | 'warn' | 'error';
export interface LogEntry {
  ts: string;
  level: LogLevel;
  scenario: string;
  message: string;
}
