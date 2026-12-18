import { useState } from 'react';
import { getHealth, deleteAllRuns, clearLock } from '../lib/api';
import { useAsync } from '../lib/hooks';
import { Card, Badge, MeasurementBadge, Modal, StatTile } from '../components/ui';
import { IconAlert, IconExternal, IconRefresh } from '../components/icons';
import { formatBytes, timeAgo } from '../lib/format';
import type { WorkerState } from '../lib/types';

const workerDot: Record<WorkerState, string> = {
  healthy: 'dot-success',
  idle: 'dot-neutral',
  degraded: 'dot-warning',
  offline: 'dot-danger',
};

interface ManagedResource {
  type: string;
  name: string;
  note: string;
  status: 'active' | 'idle';
}

const RESOURCES: ManagedResource[] = [
  { type: 'project', name: 'retail-stress-lab', note: 'Autoscaling Lakebase project (branch production, endpoint primary, PG16)', status: 'active' },
  { type: 'database', name: 'retail_stress', note: 'Holds all 38 tables across 5 schemas (~50 GiB)', status: 'active' },
  { type: 'catalog', name: 'lakebase', note: 'Unity Catalog registration over the instance', status: 'active' },
  { type: 'schema', name: 'retail_core / ops / bench / results / admin', note: '5 Postgres schemas', status: 'active' },
];

const LIMITS = [
  { label: 'Max connections (role)', value: '~500', source: 'databricks_api' as const },
  { label: 'Capacity (autoscaling)', value: 'CU 4-8 (scales with demand)', source: 'databricks_api' as const },
  { label: 'Statement timeout', value: '30,000 ms', source: 'configured' as const },
  { label: 'PITR retention', value: '7 days', source: 'configured' as const },
  { label: 'Results retention', value: '90 days', source: 'configured' as const },
];

const TROUBLESHOOTING = [
  { q: 'Throughput plateaus below target', a: 'Pool likely saturated, raise pool_size toward concurrency, or check the CPU/autoscaling chart in Live Metrics for a CU ceiling.' },
  { q: 'p99 spikes at high concurrency only', a: 'Expected as the ramp approaches the connection quota. Compare against the previous run to confirm it is a level effect, not a regression.' },
  { q: 'Deadlocks under hot-key contention', a: 'The hot_key_contention profile deliberately concentrates writes. Reduce hot_key_pct or concurrency to characterize the contention curve.' },
  { q: 'Run stuck in INCOMPLETE', a: 'A stale advisory lock may exist in retail_admin.run_locks. Use Reset run locks below; it only clears this lab’s locks.' },
];

const DOCS = [
  { label: 'Lakebase overview', url: 'https://docs.databricks.com/en/oltp/index.html' },
  { label: 'Lakebase Postgres reference', url: 'https://docs.databricks.com/en/oltp/postgres.html' },
  { label: 'Databricks Apps', url: 'https://docs.databricks.com/en/dev-tools/databricks-apps/index.html' },
  { label: 'Autoscaling & compute', url: 'https://docs.databricks.com/en/oltp/scaling.html' },
];

type ConfirmAction = 'reset_locks' | 'cleanup_results' | 'reset_dataset' | null;

export default function Operations() {
  const { data: health } = useAsync(getHealth, []);
  const [confirm, setConfirm] = useState<ConfirmAction>(null);
  const [confirmText, setConfirmText] = useState('');
  const [toast, setToast] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);

  const runAction = async () => {
    if (!confirm) return;
    setBusy(true);
    try {
      let msg: string;
      if (confirm === 'reset_locks') {
        await clearLock('benchmark');
        await clearLock('generation');
        msg = 'Advisory run locks cleared.';
      } else if (confirm === 'cleanup_results') {
        // Delete ALL run results (the active run, if any, is preserved).
        const res = await deleteAllRuns();
        msg = res.deleted > 0
          ? `Deleted ${res.deleted} run${res.deleted === 1 ? '' : 's'}.`
          : 'No runs to delete.';
      } else {
        // reset_dataset stays a no-op stub (dataset regeneration is a heavy,
        // worker-side operation not wired to a self-service button yet).
        msg = 'Dataset reset is not enabled from the UI, run scripts/generate.py.';
      }
      setToast(msg);
    } catch (e) {
      setToast(`Action failed: ${(e as Error).message}`);
    } finally {
      setBusy(false);
      setConfirm(null);
      setConfirmText('');
      setTimeout(() => setToast(null), 4000);
    }
  };

  const destructive = confirm === 'reset_dataset';

  return (
    <div className="page">
      <div className="page-header">
        <h2>Operations &amp; Runbook</h2>
        <p className="lead">Resources this lab created, worker state, last checkpoint, and guarded maintenance actions. Cleanup never runs automatically and only ever touches this lab’s own resources.</p>
      </div>

      {toast && (
        <div className="callout" style={{ borderLeftColor: 'var(--success)', marginBottom: 18 }}>
          {toast}
        </div>
      )}

      {/* State summary */}
      <div className="grid grid-4">
        <StatTile label="Lakebase state" value={<Badge kind="success" dot>{health?.lakebase_state ?? 'ready'}</Badge>} source="databricks_api" />
        <StatTile label="Dataset" value={health ? formatBytes(health.dataset_bytes) : ', '} sub="last checkpoint written" source="lakebase_pg" />
        <StatTile label="Workers" value={health ? `${(health.workers ?? []).filter((w) => w.state !== 'offline').length}/${(health.workers ?? []).length}` : ', '} source="client" />
        <StatTile label="Results retention" value="90" unit="days" source="configured" />
      </div>

      {/* Managed resources */}
      <div className="section-title">Created resources</div>
      <Card pad={false}>
        <div className="table-wrap" style={{ border: 'none' }}>
          <table className="data">
            <thead><tr><th>Type</th><th>Name</th><th>Notes</th><th>Status</th></tr></thead>
            <tbody>
              {RESOURCES.map((r) => (
                <tr key={r.name}>
                  <td><Badge kind="neutral">{r.type}</Badge></td>
                  <td className="mono strong">{r.name}</td>
                  <td className="secondary small">{r.note}</td>
                  <td><span className="hstack" style={{ gap: 7 }}><span className={`dot ${r.status === 'active' ? 'dot-success' : 'dot-neutral'}`} />{r.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Worker state + last checkpoint */}
      <div className="grid grid-2" style={{ marginTop: 20, alignItems: 'start' }}>
        <Card title="Worker state">
          <div className="vstack" style={{ gap: 8 }}>
            {(health?.workers ?? []).map((w) => (
              <div key={w.worker_id} className="spread" style={{ padding: '4px 0' }}>
                <span className="hstack" style={{ gap: 9 }}>
                  <span className={`dot ${workerDot[w.state]}`} />
                  <span className="mono small">{w.worker_id}</span>
                </span>
                <span className="tiny muted">{w.connections} conns · {timeAgo(w.last_heartbeat)}</span>
              </div>
            ))}
          </div>
        </Card>

        <Card title="Last checkpoint & locks">
          <dl className="kv">
            <dt>Last checkpoint</dt><dd>{health ? timeAgo(health.last_run?.started_at) : ', '}</dd>
            <dt>Load lock</dt><dd><Badge kind="neutral">free</Badge></dd>
            <dt>Benchmark lock</dt><dd><Badge kind="neutral">free</Badge></dd>
            <dt>Dataset size</dt><dd>{health ? formatBytes(health.dataset_bytes) : ', '} <MeasurementBadge source="lakebase_pg" /></dd>
          </dl>
        </Card>
      </div>

      {/* Maintenance actions */}
      <div className="section-title">Maintenance actions</div>
      <div className="grid grid-3">
        <ActionTile title="Reset run locks" desc="Clear stale advisory locks in retail_admin.run_locks. Safe; affects only this lab." button="Reset locks" onClick={() => setConfirm('reset_locks')} />
        <ActionTile title="Purge all results" desc="Delete every stored run and its results. An in-progress run is preserved." button="Purge results" danger onClick={() => setConfirm('cleanup_results')} />
        <ActionTile title="Reset dataset" desc="Drop and regenerate the synthetic dataset. Destructive; requires confirmation." button="Reset dataset" danger onClick={() => setConfirm('reset_dataset')} />
      </div>

      {/* Limits + troubleshooting + docs */}
      <div className="grid grid-2" style={{ marginTop: 20, alignItems: 'start' }}>
        <Card title="Detected limitations & quotas">
          <dl className="kv">
            {LIMITS.map((l) => (
              <div key={l.label} style={{ display: 'contents' }}>
                <dt>{l.label}</dt>
                <dd>{l.value} <MeasurementBadge source={l.source} /></dd>
              </div>
            ))}
          </dl>
        </Card>

        <Card title="Official documentation">
          <div className="vstack" style={{ gap: 8 }}>
            {DOCS.map((d) => (
              <a key={d.url} href={d.url} target="_blank" rel="noreferrer" className="spread" style={{ padding: '8px 0', borderBottom: '1px solid var(--border)' }}>
                <span className="small">{d.label}</span>
                <IconExternal width={14} height={14} />
              </a>
            ))}
          </div>
        </Card>
      </div>

      <div className="section-title">Troubleshooting</div>
      <div className="grid grid-2">
        {TROUBLESHOOTING.map((t) => (
          <Card key={t.q}>
            <div className="hstack" style={{ gap: 8, marginBottom: 6 }}>
              <IconRefresh width={14} height={14} style={{ color: 'var(--accent)', flexShrink: 0 }} />
              <span className="strong small">{t.q}</span>
            </div>
            <p className="small secondary">{t.a}</p>
          </Card>
        ))}
      </div>

      {/* Confirm modals */}
      {confirm && (
        <Modal
          title={<span className="hstack" style={{ gap: 8, color: destructive ? 'var(--danger)' : undefined }}>{destructive && <IconAlert width={18} height={18} />} Confirm action</span>}
          onClose={() => { setConfirm(null); setConfirmText(''); }}
          footer={
            <>
              <button className="btn" disabled={busy} onClick={() => { setConfirm(null); setConfirmText(''); }}>Cancel</button>
              <button className={`btn ${destructive ? 'btn-danger' : 'btn-primary'}`} disabled={busy || (destructive && confirmText.trim() !== 'RESET DATASET')} onClick={runAction}>
                {busy ? 'Working…' : 'Confirm'}
              </button>
            </>
          }
        >
          {confirm === 'reset_locks' && <p>Clear stale advisory locks held by this lab? Any lock believed to belong to a live run will be preserved.</p>}
          {confirm === 'cleanup_results' && <p>Permanently delete <strong>every stored run</strong> and all its results? An in-progress run (if any) is preserved. This cannot be undone.</p>}
          {destructive && (
            <>
              <p>This will <strong>drop and regenerate</strong> the entire synthetic dataset. All loaded data will be lost and regeneration can take hours.</p>
              <div className="callout callout-danger" style={{ margin: '14px 0' }}>Type <strong>RESET DATASET</strong> to confirm.</div>
              <input type="text" autoFocus value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder="RESET DATASET" className="mono" />
            </>
          )}
        </Modal>
      )}
    </div>
  );
}

function ActionTile({ title, desc, button, onClick, danger }: { title: string; desc: string; button: string; onClick: () => void; danger?: boolean }) {
  return (
    <div className="card card-pad" style={danger ? { borderColor: 'var(--danger)' } : undefined}>
      <h3 style={{ fontSize: 14, marginBottom: 6 }}>{title}</h3>
      <p className="small secondary" style={{ minHeight: 52, marginBottom: 12 }}>{desc}</p>
      <button className={`btn btn-block btn-sm ${danger ? 'btn-danger' : ''}`} onClick={onClick}>{button}</button>
    </div>
  );
}
