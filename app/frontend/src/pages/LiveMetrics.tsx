import { useMemo, useState } from 'react';
import { getRuns, getSamples, getHealth } from '../lib/api';
import { useAsync, usePoll } from '../lib/hooks';
import { useRunConfig } from '../lib/runConfig';
import { Card, StatTile, MeasurementBadge, Empty } from '../components/ui';
import { LineChartCard, AreaChartCard, ChartFrame } from '../components/charts';
import { formatNumber, formatMs, formatBytes } from '../lib/format';
import type { Sample, Health } from '../lib/types';

export default function LiveMetrics() {
  const { data: runs } = useAsync(getRuns, []);
  const { activeRunId } = useRunConfig();
  const [selectedRun, setSelectedRun] = useState<string>('');
  const [live, setLive] = useState(true);
  // Real Lakebase capacity (Provisioned tier = fixed CU, not autoscaling).
  const { data: health } = usePoll<Health>((s) => getHealth(s), 10000, true, []);

  // Default to the run you just launched (active), then the most recent one.
  const runId = selectedRun || activeRunId || runs?.[0]?.run_id || '';
  const activeRun = runs?.find((r) => r.run_id === runId);

  const { data: samples } = usePoll<Sample[]>(
    (signal) => getSamples(runId, signal),
    2000,
    // poll while "live" toggled on; even completed runs get one fetch
    live,
    [runId]
  );

  // Build chart series (index x-axis with concise labels).
  const chart = useMemo(() => {
    const rows = (samples ?? []).map((s, i) => ({
      i: `${i * 5}s`,
      throughput: s.throughput_ops,
      tps: s.throughput_tps,
      p50: s.lat_p50_ms,
      p95: s.lat_p95_ms,
      p99: s.lat_p99_ms,
      failed: s.ops_failed,
      timeouts: s.timeouts,
      conns: s.conns_active,
      commits: s.commits,
      rollbacks: s.rollbacks,
      concurrency: s.concurrency_observed,
      cpu: s.cpu_pct !== undefined ? +s.cpu_pct.toFixed(1) : undefined,
      cu: s.autoscaling_cu !== undefined ? +s.autoscaling_cu.toFixed(2) : undefined,
      bytesW: s.bytes_written,
      storageGiB: s.storage_bytes ? +(s.storage_bytes / 1024 ** 3).toFixed(2) : undefined,
    }));
    return rows;
  }, [samples]);

  // Vertical annotations where concurrency changes.
  const annotations = useMemo(() => {
    const out: { x: string; label: string }[] = [];
    let prev = -1;
    (samples ?? []).forEach((s, i) => {
      if (s.concurrency_observed !== prev) {
        out.push({ x: `${i * 5}s`, label: `c=${s.concurrency_observed}` });
        prev = s.concurrency_observed;
      }
    });
    return out.slice(0, 8);
  }, [samples]);

  const latest = samples?.[samples.length - 1];
  const hasResource = latest?.cpu_pct !== undefined;

  return (
    <div className="page">
      <div className="page-header">
        <div className="spread wrap">
          <div>
            <h2>Live Metrics</h2>
            <p className="lead">Near-real-time telemetry for the selected run, aggregated per 5-second window. Vertical markers show where the concurrency level changed.</p>
          </div>
          <div className="hstack" style={{ gap: 10 }}>
            <select value={runId} onChange={(e) => setSelectedRun(e.target.value)} style={{ width: 220 }}>
              {(runs ?? []).map((r) => (
                <option key={r.run_id} value={r.run_id}>{r.run_id} · {r.profile_id}</option>
              ))}
            </select>
            <button className={`btn btn-sm ${live ? 'btn-primary' : ''}`} onClick={() => setLive((v) => !v)}>
              <span className={`dot ${live ? 'dot-live' : 'dot-neutral'}`} style={{ marginRight: 2 }} />
              {live ? 'Live' : 'Paused'}
            </button>
          </div>
        </div>
      </div>

      {!chart.length ? (
        <Card><Empty title="No samples yet">Select a run with recorded sample windows.</Empty></Card>
      ) : (
        <>
          {/* Headline stats */}
          <div className="grid grid-4">
            <StatTile label="Throughput" value={formatNumber(latest?.throughput_ops)} unit="ops/s" source="client" accent />
            <StatTile label="Latency p99" value={formatMs(latest?.lat_p99_ms)} sub={`p50 ${formatMs(latest?.lat_p50_ms)} · p95 ${formatMs(latest?.lat_p95_ms)}`} source="client" />
            <StatTile label="Active connections" value={formatNumber(latest?.conns_active)} sub={`observed concurrency ${latest?.concurrency_observed ?? ', '}`} source="lakebase_pg" />
            <StatTile
              label="Autoscaling"
              value={health?.capacity?.max_cu != null ? `${health.capacity.min_cu}-${health.capacity.max_cu}` : (health?.capacity?.cu ?? ', ')}
              unit="CU"
              sub={health?.capacity ? `autoscaling · ${health.capacity.state ?? 'unknown'}` : 'autoscaling tier'}
              source="databricks_api"
            />
          </div>

          <div className="grid grid-2" style={{ marginTop: 16 }}>
            <ChartFrame title="Throughput" source={<MeasurementBadge source="client" />}>
              <AreaChartCard data={chart} xKey="i" unit="ops/s" series={[{ key: 'throughput', label: 'ops/s', color: 'var(--chart-1)' }, { key: 'tps', label: 'tx/s', color: 'var(--chart-2)' }]} />
            </ChartFrame>
            <ChartFrame title="Latency percentiles" source={<MeasurementBadge source="client" />}>
              <LineChartCard
                data={chart}
                xKey="i"
                unit="ms"
                annotations={annotations}
                series={[
                  { key: 'p50', label: 'p50', color: 'var(--chart-4)' },
                  { key: 'p95', label: 'p95', color: 'var(--chart-3)' },
                  { key: 'p99', label: 'p99', color: 'var(--chart-1)' },
                ]}
              />
            </ChartFrame>
          </div>

          <div className="grid grid-2" style={{ marginTop: 16 }}>
            <ChartFrame title="Errors & timeouts" source={<MeasurementBadge source="client" />}>
              <LineChartCard data={chart} xKey="i" series={[{ key: 'failed', label: 'failed ops', color: 'var(--chart-1)' }, { key: 'timeouts', label: 'timeouts', color: 'var(--chart-3)' }]} />
            </ChartFrame>
            <ChartFrame title="Concurrency & connections" source={<MeasurementBadge source="lakebase_pg" />}>
              <LineChartCard data={chart} xKey="i" annotations={annotations} series={[{ key: 'concurrency', label: 'observed concurrency', color: 'var(--chart-2)' }, { key: 'conns', label: 'active connections', color: 'var(--chart-5)' }]} />
            </ChartFrame>
          </div>

          <div className="grid grid-2" style={{ marginTop: 16 }}>
            <ChartFrame title="Commits & rollbacks" source={<MeasurementBadge source="lakebase_pg" />}>
              <LineChartCard data={chart} xKey="i" series={[{ key: 'commits', label: 'commits', color: 'var(--chart-4)' }, { key: 'rollbacks', label: 'rollbacks', color: 'var(--chart-1)' }]} />
            </ChartFrame>
            <ChartFrame title="Bytes written" source={<MeasurementBadge source="client" />}>
              <AreaChartCard data={chart.map((r) => ({ ...r, bytesWk: r.bytesW ? +(r.bytesW / 1024).toFixed(1) : 0 }))} xKey="i" unit="KiB/win" series={[{ key: 'bytesWk', label: 'KiB written / window', color: 'var(--chart-6)' }]} />
            </ChartFrame>
          </div>

          {/* Resource metrics (only when reported) */}
          <div className="section-title">Compute & storage</div>
          {hasResource ? (
            <div className="grid grid-2">
              <ChartFrame title="CPU & autoscaling" source={<MeasurementBadge source="databricks_api" />}>
                <LineChartCard data={chart} xKey="i" series={[{ key: 'cpu', label: 'CPU %', color: 'var(--chart-1)' }, { key: 'cu', label: 'compute units', color: 'var(--chart-2)' }]} />
              </ChartFrame>
              <ChartFrame title="Storage growth" source={<MeasurementBadge source="lakebase_pg" />}>
                <AreaChartCard data={chart} xKey="i" unit="GiB" series={[{ key: 'storageGiB', label: 'dataset GiB', color: 'var(--chart-4)' }]} />
              </ChartFrame>
            </div>
          ) : (
            <Card>
              <div className="hstack" style={{ gap: 10 }}>
                <MeasurementBadge source="not_available" />
                <span className="small secondary">Compute / autoscaling / storage metrics were not reported for this run.</span>
              </div>
            </Card>
          )}

          <div className="callout callout-info" style={{ marginTop: 18 }}>
            <strong>Reading these charts.</strong> Throughput and latency percentiles are <MeasurementBadge source="client" />, 
            measured by the load driver. Connection counts, commits/rollbacks and storage come from{' '}
            <MeasurementBadge source="lakebase_pg" />. CPU and autoscaling come from <MeasurementBadge source="databricks_api" />.
            {activeRun && <> Current run size: {formatBytes(activeRun.dataset_bytes)}.</>}
          </div>
        </>
      )}
    </div>
  );
}
