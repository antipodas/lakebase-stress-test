// =============================================================================
// Thin fetch client for the FastAPI backend (base path /api).
// Every call falls back to mock data when the endpoint is unreachable / 404s,
// so the UI renders fully while the backend is built in parallel.
// The active source (live | mock) is tracked so pages can surface a banner.
// =============================================================================
import type {
  Health,
  SchemaResponse,
  WorkloadProfile,
  QueryCatalogEntry,
  QueryRunResult,
  CreateRunBody,
  CreateRunResponse,
  DryRunResponse,
  RunSummaryRow,
  RunDetail,
  Sample,
  RunError,
  CompareResponse,
  LogEntry,
} from './types';
import * as mock from './mock';

const BASE = '/api';

export type DataSource = 'live' | 'mock';

const listeners = new Set<(s: DataSource) => void>();
let currentSource: DataSource = 'mock';

function setSource(s: DataSource) {
  if (s !== currentSource) {
    currentSource = s;
    listeners.forEach((l) => l(s));
  }
}

export function getDataSource(): DataSource {
  return currentSource;
}

export function onDataSourceChange(cb: (s: DataSource) => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

interface FetchOpts<T = unknown> {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
  /**
   * Shape guard. The backend is built in parallel and may return a valid 200
   * that does NOT match our contract yet. If the payload fails this predicate
   * we treat it as a miss and fall back to mock, so the UI never crashes on a
   * foreign/partial shape. Defaults to accepting any object/array.
   */
  validate?: (data: unknown) => data is T;
}

/** Core fetch with a mock fallback. Never throws for GETs, returns fallback. */
async function req<T>(path: string, fallback: () => T, opts: FetchOpts<T> = {}): Promise<T> {
  const { method = 'GET', body, signal, validate } = opts;
  try {
    const res = await fetch(`${BASE}${path}`, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal,
    });
    if (!res.ok) {
      // The backend answered, it is alive. A 404 (e.g. a run that was deleted,
      // or a not-yet-selected id) is NOT a reason to flip the whole UI to mock
      // data. Only a genuine connectivity failure (caught below) does that.
      // We stay "live" and return the fallback for this one call.
      setSource('live');
      const e = new Error(`${res.status} ${res.statusText}`);
      (e as Error & { httpStatus?: number }).httpStatus = res.status;
      throw e;
    }
    const ct = res.headers.get('content-type') ?? '';
    if (!ct.includes('application/json')) throw new Error('non-json response');
    const data = await res.json();
    if (validate && !validate(data)) throw new Error('response failed contract validation');
    setSource('live');
    return data as T;
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    // Only a network/connectivity error (TypeError from fetch) means the backend
    // is unreachable → mock. An HTTP error means it IS reachable → stay live.
    if (err instanceof TypeError) setSource('mock');
    return fallback();
  }
}

// ---- Contract guards (accept only payloads shaped like our types) ----------
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const isArr = (v: unknown): v is unknown[] => Array.isArray(v);
const vHealth = (d: unknown): d is Health => isObj(d) && Array.isArray((d as Record<string, unknown>).workers) && 'lakebase_state' in d;
const vSchema = (d: unknown): d is SchemaResponse => isObj(d) && Array.isArray((d as Record<string, unknown>).tables) && Array.isArray((d as Record<string, unknown>).schemas);
const vRunArr = (d: unknown): d is RunSummaryRow[] => isArr(d) && (d.length === 0 || (isObj(d[0]) && 'run_id' in d[0]));
const vRun = (d: unknown): d is RunDetail => isObj(d) && 'run_id' in d && Array.isArray((d as Record<string, unknown>).scenarios);
const vSamples = (d: unknown): d is Sample[] => isArr(d) && (d.length === 0 || (isObj(d[0]) && 'throughput_ops' in d[0]));

// ---- Health ---------------------------------------------------------------
export const getHealth = (signal?: AbortSignal) =>
  req<Health>('/health', () => mock.mockHealth, { signal, validate: vHealth });

// ---- Schema ---------------------------------------------------------------
export const getSchema = (signal?: AbortSignal) =>
  req<SchemaResponse>('/schema', () => mock.mockSchema, { signal, validate: vSchema });

export const refreshSchema = (signal?: AbortSignal) =>
  req<SchemaResponse>('/schema?refresh=1', () => mock.mockSchema, { signal, validate: vSchema });

// ---- Profiles / queries ---------------------------------------------------
export const getProfiles = (signal?: AbortSignal) =>
  req<WorkloadProfile[]>('/profiles', () => mock.mockProfiles, { signal });

export const getQueries = (signal?: AbortSignal) =>
  req<QueryCatalogEntry[]>('/queries', () => mock.mockQueries, { signal });

export const runQuery = (queryKey: string, params: unknown[]) =>
  req<QueryRunResult>(`/queries/${queryKey}/run`, () => mockQueryRun(queryKey), {
    method: 'POST',
    body: { params },
  });

function mockQueryRun(queryKey: string): QueryRunResult {
  const q = mock.mockQueries.find((x) => x.query_key === queryKey);
  const rows: Record<string, unknown>[] = [];
  if (q?.query_type === 'agg') {
    ['EMEA', 'APAC', 'AMER'].forEach((r, i) =>
      rows.push({ macro_region: r, orders: 4_200_000 - i * 900_000, revenue: (182_000_000 - i * 40_000_000).toFixed(2) })
    );
  } else if (q?.query_type === 'join') {
    for (let i = 0; i < 4; i++) rows.push({ order_id: 918273 + i, variant_id: 44210 + i, quantity: 1 + (i % 3), line_total: (29.9 * (1 + (i % 3))).toFixed(2) });
  } else {
    rows.push({ product_id: 100234, name: 'Tailored Wool Coat', family: 'Outerwear', season: 'AW24', base_price: '189.00', currency: 'EUR', is_active: true });
  }
  return { rows, elapsed_ms: +(1.4 + Math.random() * 6).toFixed(2), measurement_source: 'lakebase_pg' };
}

// ---- Runs -----------------------------------------------------------------
export const getRuns = (signal?: AbortSignal) =>
  req<RunSummaryRow[]>('/runs', () => mock.mockRuns, { signal, validate: vRunArr });

export const getRun = (runId: string, signal?: AbortSignal) =>
  req<RunDetail>(`/runs/${runId}`, () => mock.mockRunDetail(runId), { signal, validate: vRun });

export const getSamples = (runId: string, signal?: AbortSignal) =>
  req<Sample[]>(`/runs/${runId}/samples`, () => mock.mockSamples(runId), { signal, validate: vSamples });

export const getErrors = (runId: string, signal?: AbortSignal) =>
  req<RunError[]>(`/runs/${runId}/errors`, () => mock.mockErrors, { signal });

// Create a run. Unlike the GET helpers, a real HTTP error is thrown (not
// masked by a mock) so the UI can react, most importantly to a 409 when a
// benchmark lock is already held. Only a network failure falls back to mock.
export async function createRun(body: CreateRunBody): Promise<CreateRunResponse> {
  try {
    const res = await fetch(`${BASE}/runs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      const err = new Error((detail as { detail?: string }).detail || `${res.status} ${res.statusText}`);
      (err as Error & { status?: number }).status = res.status;
      throw err;
    }
    setSource('live');
    return (await res.json()) as CreateRunResponse;
  } catch (err) {
    if (err instanceof TypeError) {
      setSource('mock');
      return { run_id: `run_${Math.random().toString(16).slice(2, 8)}` };
    }
    throw err;
  }
}

export const dryRun = (body: CreateRunBody) =>
  req<DryRunResponse>('/runs/dry_run', () => mockDryRun(body), { method: 'POST', body });

function mockDryRun(body: CreateRunBody): DryRunResponse {
  const { concurrency, duration_s, operations } = body.config;
  const estOps = operations || Math.round(concurrency * duration_s * 320);
  const warnings: string[] = [];
  if (body.mode === 'full') warnings.push('Full test targets ~500 GiB and may run for multiple hours at significant cost.');
  if (concurrency > 250) warnings.push('Concurrency above 250 approaches the detected connection quota.');
  if (body.config.pool_size < concurrency / 4) warnings.push('Pool size is small relative to concurrency; expect connection waits.');
  return {
    plan: {
      estimated_ops: estOps,
      estimated_duration_s: duration_s,
      resources: [`branch: ${body.config.target_branch}`, 'primary endpoint (read-write)', `pool: ${body.config.pool_size} conns`],
      warnings,
    },
  };
}

export const cancelRun = (runId: string) =>
  req<{ status: string }>(`/runs/${runId}/cancel`, () => ({ status: 'CANCELLED' }), { method: 'POST' });

// Delete a past run and all its persisted results (scenarios/samples/errors).
// Throws on a real backend error (404 not found, 409 still active) so the UI
// can surface it, but falls back silently to a mock "deleted" when offline.
export async function deleteRun(runId: string): Promise<{ status: string; run_id: string }> {
  try {
    const res = await fetch(`${BASE}/runs/${runId}`, { method: 'DELETE' });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      throw new Error((detail as { detail?: string }).detail || `${res.status} ${res.statusText}`);
    }
    setSource('live');
    return (await res.json()) as { status: string; run_id: string };
  } catch (err) {
    // Network failure (backend unreachable) → treat as a mock success so the
    // sample-data UI stays usable. Real HTTP errors are re-thrown above.
    if (err instanceof TypeError) {
      setSource('mock');
      return { status: 'deleted', run_id: runId };
    }
    throw err;
  }
}

// Bulk-delete runs. No arg → delete ALL runs; olderThanDays → retention purge.
// Returns how many were deleted. Real HTTP errors are thrown; network failures
// fall back to a mock success so the sample-data UI stays usable.
export async function deleteAllRuns(olderThanDays?: number): Promise<{ status: string; deleted: number }> {
  const qs = olderThanDays != null ? `?older_than_days=${olderThanDays}` : '';
  try {
    const res = await fetch(`${BASE}/runs${qs}`, { method: 'DELETE' });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      throw new Error((detail as { detail?: string }).detail || `${res.status} ${res.statusText}`);
    }
    setSource('live');
    return (await res.json()) as { status: string; deleted: number };
  } catch (err) {
    if (err instanceof TypeError) {
      setSource('mock');
      return { status: 'deleted', deleted: 0 };
    }
    throw err;
  }
}

// Clear a stuck run lock (benchmark|generation) left by a crashed worker.
export const clearLock = (name: 'benchmark' | 'generation') =>
  req<{ status: string }>(`/locks/${name}/clear`, () => ({ status: 'cleared' }), { method: 'POST' });

export const compareRuns = (baseline: string, candidate: string) =>
  req<CompareResponse>(`/runs/compare?baseline=${baseline}&candidate=${candidate}`, () =>
    mockCompare(baseline, candidate)
  );

function mockCompare(baseline: string, candidate: string): CompareResponse {
  const b = mock.mockRuns.find((r) => r.run_id === baseline)?.summary ?? {};
  const c = mock.mockRuns.find((r) => r.run_id === candidate)?.summary ?? {};
  const keys = ['throughput_ops', 'lat_p50_ms', 'lat_p95_ms', 'lat_p99_ms', 'error_rate_pct'] as const;
  const delta: CompareResponse['delta'] = {};
  keys.forEach((k) => {
    const bv = (b[k] as number) ?? 0;
    const cv = (c[k] as number) ?? 0;
    delta[k] = { baseline: bv, candidate: cv, delta_pct: bv ? +(((cv - bv) / bv) * 100).toFixed(1) : 0 };
  });
  const p99Worse = (delta['lat_p99_ms']?.delta_pct ?? 0) > 10;
  const tpWorse = (delta['throughput_ops']?.delta_pct ?? 0) < -10;
  return { delta, verdict: p99Worse || tpWorse ? 'regression' : 'neutral' };
}

export const exportUrl = (runId: string, format: 'csv' | 'json' | 'md') =>
  `${BASE}/runs/${runId}/export?format=${format}`;

// ---- Logs -----------------------------------------------------------------
export const getLogs = (runId?: string, level?: string, signal?: AbortSignal) => {
  const qs = new URLSearchParams();
  if (runId) qs.set('run_id', runId);
  if (level) qs.set('level', level);
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return req<LogEntry[]>(`/logs${suffix}`, () => mock.mockLogs(), { signal });
};
