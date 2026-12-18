import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { getProfiles } from '../lib/api';
import { useAsync } from '../lib/hooks';
import { Card, StatTile, Badge, MeasurementBadge } from '../components/ui';
import { IconArrow, IconInfo } from '../components/icons';
import { useRunConfig, estimate } from '../lib/runConfig';
import { formatNumber, formatCompact, formatDuration } from '../lib/format';
import type { OpKind } from '../lib/types';

const OPERATIONS: { key: string; label: string; kind: OpKind; table: string }[] = [
  { key: 'point_lookup', label: 'Point lookup', kind: 'select', table: 'products / variants' },
  { key: 'range_scan', label: 'Indexed range scan', kind: 'select', table: 'orders / inventory' },
  { key: 'order_join', label: 'Order + items join', kind: 'select', table: 'orders ⋈ order_items' },
  { key: 'insert_order', label: 'Insert order', kind: 'insert', table: 'orders' },
  { key: 'insert_order_item', label: 'Insert order items', kind: 'insert', table: 'order_items' },
  { key: 'update_inventory', label: 'Update inventory', kind: 'update', table: 'inventory' },
  { key: 'update_hot_key', label: 'Update hot key', kind: 'update', table: 'benchmark_hot_keys' },
  { key: 'prune_events', label: 'Prune old events', kind: 'delete', table: 'customer_events' },
  { key: 'agg_sales_by_region', label: 'Aggregate: sales by region', kind: 'select', table: 'orders (OLAP)' },
];

const opKind: Record<OpKind, 'info' | 'success' | 'warning' | 'danger'> = {
  select: 'info',
  insert: 'success',
  update: 'warning',
  delete: 'danger',
};

export default function WorkloadBuilder() {
  const { data: profiles } = useAsync(getProfiles, []);
  const { config, patch, profileId, setProfileId } = useRunConfig();
  const navigate = useNavigate();
  const [activeOps, setActiveOps] = useState<Set<string>>(new Set(OPERATIONS.map((o) => o.key)));

  const toggleOp = (key: string) =>
    setActiveOps((prev) => {
      const next = new Set(prev);
      next.has(key) ? next.delete(key) : next.add(key);
      return next;
    });

  const est = estimate(config);
  const readPct = config.rw_mix?.read ?? 70;

  const applyProfile = (id: string) => {
    setProfileId(id);
    const p = profiles?.find((x) => x.profile_id === id);
    if (p?.definition) {
      const d = p.definition;
      patch({
        rw_mix: d.rw_mix ?? config.rw_mix,
        concurrency: d.concurrency ?? config.concurrency,
        hot_key_pct: d.hot_key_pct ?? config.hot_key_pct,
        key_distribution: (d.key_distribution as 'uniform' | 'zipf') ?? config.key_distribution,
        duration_s: (d as { duration_s?: number }).duration_s ?? config.duration_s,
        pool_size: (d as { pool_size?: number }).pool_size ?? config.pool_size,
      });
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <h2>Workload Builder</h2>
        <p className="lead">
          Start from a versioned profile, then tune the operation mix, concurrency, and connection behavior. The
          estimate below updates live and carries straight into Run Test.
        </p>
      </div>

      {/* Profile picker */}
      <div className="section-title">Base profile</div>
      <div className="grid grid-auto">
        {(profiles ?? []).map((p) => (
          <button
            key={p.profile_id}
            className="card card-pad"
            style={{
              textAlign: 'left',
              border: profileId === p.profile_id ? '1px solid var(--accent)' : undefined,
              background: profileId === p.profile_id ? 'var(--accent-soft)' : undefined,
              cursor: 'pointer',
            }}
            onClick={() => applyProfile(p.profile_id)}
          >
            <div className="spread" style={{ marginBottom: 6 }}>
              <span className="mono strong">{p.profile_id}</span>
              <Badge kind="neutral">v{p.version}</Badge>
            </div>
            <p className="tiny secondary" style={{ minHeight: 46 }}>{p.description}</p>
            <div className="hstack tiny muted" style={{ gap: 8 }}>
              {p.definition?.rw_mix && <span>{p.definition.rw_mix.read}r / {p.definition.rw_mix.write}w</span>}
              {p.definition?.key_distribution && <span>· {p.definition.key_distribution}</span>}
            </div>
          </button>
        ))}
      </div>

      <div className="grid grid-2" style={{ marginTop: 20, alignItems: 'start' }}>
        {/* Left: operation mix + tables */}
        <div className="vstack" style={{ gap: 16 }}>
          <Card title="Operation mix" sub="operations exercised by this workload">
            <div className="vstack" style={{ gap: 4 }}>
              {OPERATIONS.map((op) => {
                const active = activeOps.has(op.key);
                return (
                  <label key={op.key} className="spread" style={{ padding: '7px 8px', borderRadius: 6, cursor: 'pointer', background: active ? 'var(--surface-2)' : undefined }}>
                    <span className="hstack" style={{ gap: 10 }}>
                      <input type="checkbox" checked={active} onChange={() => toggleOp(op.key)} style={{ width: 'auto', accentColor: 'var(--accent)' }} />
                      <span>
                        <span className="strong small">{op.label}</span>
                        <span className="tiny muted mono" style={{ marginLeft: 8 }}>{op.table}</span>
                      </span>
                    </span>
                    <Badge kind={opKind[op.kind]}>{op.kind}</Badge>
                  </label>
                );
              })}
            </div>
          </Card>

          <Card title="Read / write mix">
            <div className="spread" style={{ marginBottom: 8 }}>
              <span className="small"><Badge kind="info">read {readPct}%</Badge></span>
              <span className="small"><Badge kind="success">write {100 - readPct}%</Badge></span>
            </div>
            <input type="range" min={0} max={100} step={5} value={readPct} onChange={(e) => patch({ rw_mix: { read: +e.target.value, write: 100 - +e.target.value } })} />
            <div className="tiny muted" style={{ marginTop: 6 }}>Slide toward writes to stress the order-intake and inventory-update paths.</div>
          </Card>
        </div>

        {/* Right: numeric config */}
        <div className="vstack" style={{ gap: 16 }}>
          <Card title="Load parameters">
            <div className="grid grid-2" style={{ gap: 14 }}>
              <NumField label="Concurrency" hint="parallel workers" value={config.concurrency} min={1} max={500} onChange={(v) => patch({ concurrency: v })} />
              <NumField label="Duration (s)" hint="0 = op-bounded" value={config.duration_s} min={0} max={14400} onChange={(v) => patch({ duration_s: v })} />
              <NumField label="Operations" hint="0 = time-bounded" value={config.operations} min={0} max={200_000_000} onChange={(v) => patch({ operations: v })} />
              <NumField label="Batch size" hint="rows per write batch" value={config.batch_size} min={1} max={100000} onChange={(v) => patch({ batch_size: v })} />
              <NumField label="Pool size" hint="connections" value={config.pool_size} min={1} max={500} onChange={(v) => patch({ pool_size: v })} />
              <NumField label="Hot-key %" hint="share on hot keys" value={config.hot_key_pct} min={0} max={100} onChange={(v) => patch({ hot_key_pct: v })} />
              <NumField label="Timeout (ms)" value={config.timeout_ms} min={100} max={120000} onChange={(v) => patch({ timeout_ms: v })} />
              <NumField label="Retries" value={config.retries} min={0} max={10} onChange={(v) => patch({ retries: v })} />
            </div>

            <div className="divider" />

            <div className="grid grid-2" style={{ gap: 14 }}>
              <div className="field">
                <span className="field-label">Key distribution</span>
                <div className="chip-group">
                  {(['uniform', 'zipf'] as const).map((k) => (
                    <button key={k} className={`chip ${config.key_distribution === k ? 'active' : ''}`} onClick={() => patch({ key_distribution: k })}>{k}</button>
                  ))}
                </div>
              </div>
              <div className="field">
                <span className="field-label">Trace detail</span>
                <select value={config.trace_level} onChange={(e) => patch({ trace_level: e.target.value as never })}>
                  <option value="off">Off</option>
                  <option value="errors">Errors only</option>
                  <option value="sampled">Sampled</option>
                  <option value="full">Full (small runs)</option>
                </select>
              </div>
            </div>

            <div className="field" style={{ marginTop: 14 }}>
              <span className="field-label">Target branch</span>
              <input type="text" value={config.target_branch} onChange={(e) => patch({ target_branch: e.target.value })} className="mono" />
              <span className="field-hint">Runs execute against this Lakebase branch (never production directly).</span>
            </div>
          </Card>

          <Card title="Success criteria" sub="a run is graded against these">
            <div className="grid grid-2" style={{ gap: 14 }}>
              <NumField label="Max error rate %" value={config.success_criteria.max_error_rate_pct} min={0} max={100} step={0.1} onChange={(v) => patch({ success_criteria: { ...config.success_criteria, max_error_rate_pct: v } })} />
              <NumField label="Max p95 (ms)" value={config.success_criteria.max_p95_ms} min={1} max={5000} onChange={(v) => patch({ success_criteria: { ...config.success_criteria, max_p95_ms: v } })} />
              <NumField label="Max p99 (ms)" value={config.success_criteria.max_p99_ms} min={1} max={5000} onChange={(v) => patch({ success_criteria: { ...config.success_criteria, max_p99_ms: v } })} />
              <NumField label="Min throughput (ops/s)" value={config.success_criteria.min_throughput_ops} min={0} max={1_000_000} onChange={(v) => patch({ success_criteria: { ...config.success_criteria, min_throughput_ops: v } })} />
            </div>
          </Card>
        </div>
      </div>

      {/* Estimate + launch */}
      <div className="section-title">Estimate</div>
      <Card>
        <div className="spread wrap" style={{ gap: 16 }}>
          <div className="hstack wrap" style={{ gap: 26 }}>
            <StatTile label={<span className="hstack" style={{ gap: 5 }}>Estimated operations <MeasurementBadge source="configured" /></span>} value={formatCompact(est.ops)} sub={formatNumber(est.ops)} />
            <StatTile label="Estimated duration" value={formatDuration(est.durationS)} sub={config.operations > 0 ? 'op-bounded' : 'time-bounded'} />
            <StatTile label="Peak concurrency" value={config.concurrency} sub={`pool ${config.pool_size} conns`} />
          </div>
          <button className="btn btn-primary" onClick={() => navigate('/run')}>
            Continue to Run Test <IconArrow className="btn-icon" />
          </button>
        </div>
        <div className="callout callout-info" style={{ marginTop: 14 }}>
          <IconInfo width={13} height={13} style={{ verticalAlign: '-2px', marginRight: 5 }} />
          This is a client-side estimate from your parameters. Run Test performs a server-side dry run before anything executes.
        </div>
      </Card>
    </div>
  );
}

function NumField({ label, hint, value, min, max, step = 1, onChange }: { label: string; hint?: string; value: number; min?: number; max?: number; step?: number; onChange: (v: number) => void }) {
  return (
    <div className="field">
      <span className="field-label">{label}</span>
      <input type="number" value={value} min={min} max={max} step={step} onChange={(e) => onChange(Number(e.target.value))} />
      {hint && <span className="field-hint">{hint}</span>}
    </div>
  );
}
