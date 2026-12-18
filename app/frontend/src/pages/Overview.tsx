import { useNavigate } from 'react-router-dom';
import { getHealth } from '../lib/api';
import { useAsync } from '../lib/hooks';
import { Card, StatTile, Badge, StatusBadge, Progress, SkeletonRows, MeasurementBadge } from '../components/ui';
import { IconRun, IconArrow, IconAlert } from '../components/icons';
import { formatBytes, formatPct, formatNumber, formatMs, timeAgo } from '../lib/format';
import type { LakebaseState, WorkerState } from '../lib/types';
import { useRunConfig } from '../lib/runConfig';

type BadgeKind = 'success' | 'warning' | 'danger' | 'neutral' | 'accent';
const stateBadge: Record<LakebaseState, { kind: BadgeKind; label: string }> = {
  ready: { kind: 'success', label: 'Ready' },
  scaling: { kind: 'accent', label: 'Scaling' },
  generating: { kind: 'accent', label: 'Generating data' },
  idle: { kind: 'neutral', label: 'Idle' },
  scaled_to_zero: { kind: 'neutral', label: 'Scaled to zero' },
  error: { kind: 'danger', label: 'Error' },
  unknown: { kind: 'neutral', label: 'Unknown' },
};
// Defensive: a live/partial API response may carry a state we don't map.
function stateOf(state?: LakebaseState): { kind: BadgeKind; label: string } {
  return (state && stateBadge[state]) || { kind: 'neutral', label: state ? String(state) : 'Unknown' };
}

const workerDot: Record<WorkerState, string> = {
  healthy: 'dot-success',
  idle: 'dot-neutral',
  degraded: 'dot-warning',
  offline: 'dot-danger',
};

export default function Overview() {
  const { data: health, loading } = useAsync(getHealth, []);
  const navigate = useNavigate();
  const { setMode } = useRunConfig();

  const pct = health && health.dataset_target_bytes ? (health.dataset_bytes / health.dataset_target_bytes) * 100 : 0;
  const workers = health?.workers ?? [];

  const quickAction = (mode: 'smoke' | 'validation' | 'full') => {
    setMode(mode);
    navigate('/run');
  };

  return (
    <div className="page">
      <div className="page-header">
        <h2>Lab Overview</h2>
        <p className="lead">
          A controlled environment for stress-testing Databricks Lakebase (Postgres) against a synthetic 500 GiB retail
          dataset. Launch calibrated workloads, watch live telemetry, and evaluate results against explicit success criteria.
        </p>
      </div>

      {/* Identity + state */}
      <div className="grid grid-4">
        <StatTile label="Lakebase state" value={<Badge kind={stateOf(health?.lakebase_state).kind} dot>{health ? stateOf(health.lakebase_state).label : ', '}</Badge>} sub={health ? `PostgreSQL ${health.pg_version ?? ', '} · ${health.cloud ?? ''} · ${health.region ?? ''}` : ''} source="databricks_api" />
        <StatTile
          label="Dataset size"
          value={health ? formatBytes(health.dataset_bytes) : ', '}
          sub={health ? `${formatPct(pct, 1)} of ${formatBytes(health.dataset_target_bytes, 0)} target` : ''}
          source="lakebase_pg"
        />
        <StatTile
          label="Autoscaling"
          value={health?.capacity?.max_cu != null ? `${health.capacity.min_cu}-${health.capacity.max_cu}` : (health?.capacity?.cu ?? ', ')}
          unit="CU"
          sub={health?.capacity ? `autoscaling · ${health.capacity.state ?? 'unknown'}` : 'autoscaling tier'}
          source="databricks_api"
        />
        <StatTile
          label="Workers online"
          value={health ? `${workers.filter((w) => w.state !== 'offline').length} / ${workers.length}` : ', '}
          sub={health ? `${workers.reduce((s, w) => s + (w.connections ?? 0), 0)} connections` : ''}
          source="client"
        />
      </div>

      <div className="section-title">Environment</div>
      <div className="grid grid-2">
        <Card title="Connection identity">
          {loading || !health ? (
            <SkeletonRows rows={4} height={22} />
          ) : (
            <dl className="kv">
              <dt>Workspace</dt>
              <dd>{health.workspace}</dd>
              <dt>Project</dt>
              <dd>{health.project}</dd>
              <dt>Branch</dt>
              <dd className="mono">{health.branch}</dd>
              <dt>Database</dt>
              <dd className="mono">{health.database}</dd>
            </dl>
          )}
        </Card>

        <Card title="Dataset progress" sub="toward 500 GiB target" action={<MeasurementBadge source="lakebase_pg" />}>
          {loading || !health ? (
            <SkeletonRows rows={2} height={22} />
          ) : (
            <>
              <div className="spread" style={{ marginBottom: 8 }}>
                <span className="strong" style={{ fontSize: 15, fontWeight: 600 }}>{formatBytes(health.dataset_bytes)}</span>
                <span className="muted small">of {formatBytes(health.dataset_target_bytes, 0)}</span>
              </div>
              <Progress value={pct} large kind={pct >= 98 ? 'success' : undefined} />
              <div className="spread" style={{ marginTop: 10 }}>
                <span className="tiny muted">{formatPct(pct, 1)} loaded</span>
                <span className="tiny muted">{formatBytes(health.dataset_target_bytes - health.dataset_bytes, 0)} remaining</span>
              </div>
            </>
          )}
        </Card>
      </div>

      <div className="section-title">Worker health</div>
      <Card pad={false}>
        <div className="table-wrap" style={{ border: 'none' }}>
          <table className="data">
            <thead>
              <tr>
                <th>Worker</th>
                <th>State</th>
                <th className="num">Connections</th>
                <th className="num">In-flight ops</th>
                <th className="num">Last heartbeat</th>
              </tr>
            </thead>
            <tbody>
              {(health?.workers ?? []).map((w) => (
                <tr key={w.worker_id}>
                  <td className="strong mono">{w.worker_id}</td>
                  <td>
                    <span className="hstack" style={{ gap: 7 }}>
                      <span className={`dot ${workerDot[w.state]}`} />
                      {w.state}
                    </span>
                  </td>
                  <td className="num">{formatNumber(w.connections)}</td>
                  <td className="num">{formatNumber(w.inflight_ops ?? 0)}</td>
                  <td className="num muted">{timeAgo(w.last_heartbeat)}</td>
                </tr>
              ))}
              {!health?.workers?.length && (
                <tr><td colSpan={5} className="muted" style={{ textAlign: 'center', padding: 24 }}>No workers reported.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <div className="section-title">Last run</div>
      {health?.last_run ? (
        <Card>
          <div className="spread wrap" style={{ gap: 16 }}>
            <div>
              <div className="hstack" style={{ gap: 10 }}>
                <span className="mono strong" style={{ fontSize: 15, fontWeight: 600 }}>{health.last_run.run_id}</span>
                <StatusBadge status={health.last_run.status} />
                <Badge kind="neutral">{health.last_run.mode}</Badge>
              </div>
              <div className="tiny muted" style={{ marginTop: 4 }}>
                profile {health.last_run.profile_id} · concurrency {health.last_run.concurrency} · {timeAgo(health.last_run.started_at)}
              </div>
            </div>
            <div className="hstack" style={{ gap: 22 }}>
              <MiniStat label="Throughput" value={`${formatNumber(health.last_run.summary?.throughput_ops)} ops/s`} />
              <MiniStat label="p95" value={formatMs(health.last_run.summary?.lat_p95_ms)} />
              <MiniStat label="p99" value={formatMs(health.last_run.summary?.lat_p99_ms)} />
              <MiniStat label="Errors" value={formatPct(health.last_run.summary?.error_rate_pct)} />
              <button className="btn btn-sm" onClick={() => navigate('/results')}>
                View analysis <IconArrow className="btn-icon" />
              </button>
            </div>
          </div>
        </Card>
      ) : (
        <Card><div className="muted small">No completed runs yet.</div></Card>
      )}

      <div className="section-title">Quick actions</div>
      <div className="grid grid-3">
        <ActionCard
          title="Smoke test"
          desc="~1 GiB slice, integrity + baseline. Finishes in under a minute."
          cost="Negligible cost"
          onClick={() => quickAction('smoke')}
          tone="neutral"
        />
        <ActionCard
          title="Validation test"
          desc="~10 GiB, all scenarios at low concurrency. A few minutes."
          cost="Low cost"
          onClick={() => quickAction('validation')}
          tone="info"
        />
        <ActionCard
          title="Full test"
          desc="~500 GiB soak across the full concurrency ramp."
          cost="High cost · multi-hour"
          warn
          onClick={() => quickAction('full')}
          tone="danger"
        />
      </div>
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ textAlign: 'right' }}>
      <div className="tiny muted" style={{ textTransform: 'uppercase', letterSpacing: '0.05em' }}>{label}</div>
      <div style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>{value}</div>
    </div>
  );
}

function ActionCard({
  title,
  desc,
  cost,
  onClick,
  warn,
  tone,
}: {
  title: string;
  desc: string;
  cost: string;
  onClick: () => void;
  warn?: boolean;
  tone: 'neutral' | 'info' | 'danger';
}) {
  return (
    <div className="card card-pad" style={warn ? { borderColor: 'var(--danger)' } : undefined}>
      <div className="spread" style={{ marginBottom: 8 }}>
        <h3 style={{ fontSize: 15 }}>{title}</h3>
        {warn && (
          <Badge kind="danger">
            <IconAlert width={12} height={12} /> confirm required
          </Badge>
        )}
      </div>
      <p className="small secondary" style={{ marginBottom: 12, minHeight: 40 }}>{desc}</p>
      <div className={`callout ${warn ? 'callout-danger' : tone === 'info' ? 'callout-info' : ''}`} style={{ padding: '7px 12px', marginBottom: 14, fontSize: 12 }}>
        {warn && <IconAlert width={13} height={13} style={{ verticalAlign: '-2px', marginRight: 5 }} />}
        {cost}
      </div>
      <button className={`btn btn-block ${warn ? 'btn-danger' : 'btn-primary'}`} onClick={onClick}>
        <IconRun className="btn-icon" /> Configure & launch
      </button>
    </div>
  );
}
