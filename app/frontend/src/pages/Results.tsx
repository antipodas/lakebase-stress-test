import { useEffect, useMemo, useState } from 'react';
import { getRuns, getRun, getErrors, getSamples, compareRuns, exportUrl, deleteRun, deleteAllRuns } from '../lib/api';
import { useAsync } from '../lib/hooks';
import { Card, StatTile, Badge, StatusBadge, MeasurementBadge, Empty, SkeletonRows, Modal } from '../components/ui';
import { BarChartCard, LineChartCard, ChartFrame } from '../components/charts';
import { IconDownload, IconCopy, IconCheck, IconTrash } from '../components/icons';
import { formatNumber, formatMs, formatPct, formatDateTime, formatBytes, formatDuration } from '../lib/format';
import type { RunDetail, RunError, Sample, CompareResponse } from '../lib/types';

type Tab = 'summary' | 'percentiles' | 'errors' | 'compare';

export default function Results() {
  const { data: runs, refetch: refetchRuns } = useAsync(getRuns, []);
  const [runId, setRunId] = useState('');
  const [tab, setTab] = useState<Tab>('summary');
  const [candidateId, setCandidateId] = useState('');
  const [scenarioFilter, setScenarioFilter] = useState('');
  const [copied, setCopied] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<false | 'one' | 'all'>(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const activeId = runId || runs?.[0]?.run_id || '';
  const runCount = runs?.length ?? 0;

  const handleDelete = async () => {
    setDeleting(true);
    setDeleteError(null);
    try {
      if (confirmDelete === 'all') await deleteAllRuns();
      else await deleteRun(activeId);
      setConfirmDelete(false);
      // Reset selection back to the default (first remaining run) and refresh.
      setRunId('');
      setCandidateId('');
      refetchRuns();
    } catch (e) {
      setDeleteError((e as Error).message);
    } finally {
      setDeleting(false);
    }
  };

  const { data: run, loading } = useAsync<RunDetail>((s) => getRun(activeId, s), [activeId]);
  const { data: errors } = useAsync<RunError[]>((s) => getErrors(activeId, s), [activeId]);
  const { data: samples } = useAsync<Sample[]>((s) => getSamples(activeId, s), [activeId]);

  useEffect(() => {
    if (runs && !candidateId && runs.length > 1) setCandidateId(runs.find((r) => r.run_id !== activeId)?.run_id ?? '');
  }, [runs, candidateId, activeId]);

  const criteria = useMemo(() => evaluateCriteria(run), [run]);

  const percChart = useMemo(() => {
    const rows = (samples ?? [])
      .filter((s) => !scenarioFilter || s.scenario_key === scenarioFilter)
      .map((s, i) => ({ i: `${i * 5}s`, p50: s.lat_p50_ms, p95: s.lat_p95_ms, p99: s.lat_p99_ms }));
    return rows;
  }, [samples, scenarioFilter]);

  const scenarioKeys = useMemo(() => Array.from(new Set((samples ?? []).map((s) => s.scenario_key))), [samples]);

  const copyConfig = () => {
    const repro = { run_id: activeId, profile_id: run?.profile_id, mode: run?.mode, seed: run?.random_seed, config: run?.config };
    navigator.clipboard?.writeText(JSON.stringify(repro, null, 2)).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    });
  };

  return (
    <div className="page">
      <div className="page-header">
        <div className="spread wrap">
          <div>
            <h2>Results &amp; Analysis</h2>
            <p className="lead">Inspect a completed run against its success criteria, drill into percentiles and grouped errors, compare against a baseline, and export a reproducible report.</p>
          </div>
          <div className="hstack" style={{ gap: 10 }}>
            <select value={activeId} onChange={(e) => setRunId(e.target.value)} style={{ width: 240 }}>
              {(runs ?? []).map((r) => (
                <option key={r.run_id} value={r.run_id}>{r.run_id} · {r.profile_id} · {r.status}</option>
              ))}
            </select>
            <button
              className="btn btn-sm btn-danger"
              disabled={!activeId}
              onClick={() => { setDeleteError(null); setConfirmDelete('one'); }}
              title="Delete this run and all its results"
            >
              <IconTrash className="btn-icon" /> Delete
            </button>
            <button
              className="btn btn-sm btn-danger"
              disabled={runCount === 0}
              onClick={() => { setDeleteError(null); setConfirmDelete('all'); }}
              title="Delete every run and all its results"
            >
              <IconTrash className="btn-icon" /> Delete all ({runCount})
            </button>
          </div>
        </div>
      </div>

      {/* Delete confirmation */}
      {confirmDelete && (
        <Modal
          title={<span className="hstack" style={{ gap: 8, color: 'var(--danger)' }}><IconTrash width={18} height={18} /> {confirmDelete === 'all' ? 'Delete all runs' : 'Delete run'}</span>}
          onClose={() => { if (!deleting) setConfirmDelete(false); }}
          footer={
            <>
              <button className="btn" disabled={deleting} onClick={() => setConfirmDelete(false)}>Cancel</button>
              <button className="btn btn-danger" disabled={deleting} onClick={handleDelete}>
                <IconTrash className="btn-icon" /> {deleting ? 'Deleting…' : 'Delete permanently'}
              </button>
            </>
          }
        >
          {confirmDelete === 'all' ? (
            <p>
              Permanently delete <span className="strong">all {runCount} run{runCount === 1 ? '' : 's'}</span> and every
              persisted result, scenarios, sample windows, per-operation metrics, and grouped errors. An
              in-progress run (if any) is preserved. This cannot be undone.
            </p>
          ) : (
            <p>
              Permanently delete run <span className="mono strong">{activeId}</span> and all of its persisted
              results, scenarios, sample windows, per-operation metrics, and grouped errors. This cannot be undone.
            </p>
          )}
          {deleteError && (
            <div className="callout callout-danger" style={{ marginTop: 12 }}>{deleteError}</div>
          )}
        </Modal>
      )}

      {/* Verdict banner */}
      {run && (
        <Card className={criteria.verdict === 'FAILED' ? '' : ''}>
          <div className="spread wrap" style={{ gap: 16 }}>
            <div className="hstack" style={{ gap: 14 }}>
              <StatusBadge status={run.status} />
              <div>
                <div className="hstack" style={{ gap: 8 }}>
                  <span className="mono strong" style={{ fontSize: 15 }}>{run.run_id}</span>
                  <Badge kind="neutral">{run.mode}</Badge>
                  <span className="mono tiny muted">{run.profile_id}</span>
                </div>
                <div className="tiny muted" style={{ marginTop: 3 }}>
                  {formatDateTime(run.started_at)} → {formatDateTime(run.finished_at)} · concurrency {run.concurrency} · {formatBytes(run.dataset_bytes)}
                  {run.status_reason && <> · {run.status_reason}</>}
                </div>
              </div>
            </div>
            <div className="hstack wrap" style={{ gap: 8 }}>
              <button className="btn btn-sm" onClick={copyConfig}>
                {copied ? <IconCheck className="btn-icon" /> : <IconCopy className="btn-icon" />} {copied ? 'Copied' : 'Copy config'}
              </button>
              <a className="btn btn-sm" href={exportUrl(run.run_id, 'csv')} download><IconDownload className="btn-icon" /> CSV</a>
              <a className="btn btn-sm" href={exportUrl(run.run_id, 'json')} download><IconDownload className="btn-icon" /> JSON</a>
              <a className="btn btn-sm" href={exportUrl(run.run_id, 'md')} download><IconDownload className="btn-icon" /> Report</a>
            </div>
          </div>
        </Card>
      )}

      {/* Tabs */}
      <div className="tab-scroller" style={{ marginTop: 20 }}>
        {(['summary', 'percentiles', 'errors', 'compare'] as Tab[]).map((t) => (
          <button key={t} className={`subtab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)}>
            {t === 'summary' ? 'Summary & criteria' : t === 'percentiles' ? 'Percentiles' : t === 'errors' ? `Errors${errors?.length ? ` (${errors.length})` : ''}` : 'Compare'}
          </button>
        ))}
      </div>

      {loading && <SkeletonRows rows={4} height={80} />}

      {!loading && tab === 'summary' && run && (
        <>
          <div className="grid grid-4">
            <StatTile label="Throughput" value={formatNumber(run.summary?.throughput_ops)} unit="ops/s" source="client" accent />
            <StatTile label="p95 latency" value={formatMs(run.summary?.lat_p95_ms)} source="client" />
            <StatTile label="p99 latency" value={formatMs(run.summary?.lat_p99_ms)} source="client" />
            <StatTile label="Error rate" value={formatPct(run.summary?.error_rate_pct)} sub={`${formatNumber(run.summary?.timeouts)} timeouts`} source="client" />
          </div>

          <div className="section-title">Success criteria</div>
          <Card pad={false}>
            <div className="table-wrap" style={{ border: 'none' }}>
              <table className="data">
                <thead><tr><th>Criterion</th><th className="num">Threshold <MeasurementBadge source="configured" /></th><th className="num">Observed <MeasurementBadge source="client" /></th><th>Result</th></tr></thead>
                <tbody>
                  {criteria.checks.map((c) => (
                    <tr key={c.label}>
                      <td className="strong">{c.label}</td>
                      <td className="num muted">{c.threshold}</td>
                      <td className="num strong">{c.observed}</td>
                      <td><Badge kind={c.pass ? 'success' : c.warn ? 'warning' : 'danger'}>{c.pass ? 'PASS' : c.warn ? 'WARNING' : 'FAIL'}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <div className="section-title">Scenarios</div>
          <Card pad={false}>
            <div className="table-wrap" style={{ border: 'none' }}>
              <table className="data">
                <thead><tr><th>Scenario</th><th>Description</th><th className="num">Concurrency</th><th>Status</th><th className="num">Duration</th></tr></thead>
                <tbody>
                  {run.scenarios.map((s) => (
                    <tr key={s.scenario_key}>
                      <td className="mono strong">{s.scenario_key}</td>
                      <td className="secondary">{s.description ?? ', '}</td>
                      <td className="num">{s.concurrency}</td>
                      <td><StatusBadge status={s.status} /></td>
                      <td className="num muted">{s.finished_at ? formatDuration(Math.round((new Date(s.finished_at).getTime() - new Date(s.started_at).getTime()) / 1000)) : ', '}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      {!loading && tab === 'percentiles' && (
        <>
          <div className="hstack wrap" style={{ marginBottom: 14, gap: 8 }}>
            <button className={`chip ${!scenarioFilter ? 'active' : ''}`} onClick={() => setScenarioFilter('')}>All scenarios</button>
            {scenarioKeys.map((k) => (
              <button key={k} className={`chip ${scenarioFilter === k ? 'active' : ''}`} onClick={() => setScenarioFilter(k)}>{k}</button>
            ))}
          </div>
          <ChartFrame title="Latency percentiles over time" source={<MeasurementBadge source="client" />}>
            {percChart.length ? (
              <LineChartCard data={percChart} xKey="i" unit="ms" series={[{ key: 'p50', label: 'p50', color: 'var(--chart-4)' }, { key: 'p95', label: 'p95', color: 'var(--chart-3)' }, { key: 'p99', label: 'p99', color: 'var(--chart-1)' }]} />
            ) : (
              <Empty title="No samples for this scenario" />
            )}
          </ChartFrame>
          <div className="grid grid-4" style={{ marginTop: 16 }}>
            {(['lat_p50_ms', 'lat_p95_ms', 'lat_p99_ms'] as const).map((k, idx) => {
              const vals = (samples ?? []).filter((s) => !scenarioFilter || s.scenario_key === scenarioFilter).map((s) => s[k]);
              const max = vals.length ? Math.max(...vals) : 0;
              const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
              return <StatTile key={k} label={['p50', 'p95', 'p99'][idx]} value={formatMs(avg)} sub={`peak ${formatMs(max)}`} source="client" />;
            })}
            <StatTile label="Windows" value={formatNumber((samples ?? []).filter((s) => !scenarioFilter || s.scenario_key === scenarioFilter).length)} sub="5s aggregation" source="client" />
          </div>
        </>
      )}

      {!loading && tab === 'errors' && (
        <Card title="Grouped errors" sub="by SQLSTATE / class">
          {errors?.length ? (
            <div className="table-wrap" style={{ border: 'none' }}>
              <table className="data">
                <thead><tr><th>SQLSTATE</th><th>Class</th><th>Redacted message</th><th className="num">Count</th></tr></thead>
                <tbody>
                  {[...errors].sort((a, b) => b.count - a.count).map((e, i) => (
                    <tr key={i}>
                      <td className="mono strong">{e.sqlstate}</td>
                      <td><Badge kind={e.error_class === 'timeout' || e.error_class === 'deadlock' ? 'warning' : e.error_class === 'conn' ? 'danger' : 'neutral'}>{e.error_class}</Badge></td>
                      <td className="secondary mono tiny">{e.message_redacted}</td>
                      <td className="num strong">{formatNumber(e.count)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty title="No errors recorded" >This run stayed within its error budget.</Empty>
          )}
        </Card>
      )}

      {!loading && tab === 'compare' && (
        <CompareView baseline={activeId} candidateId={candidateId} setCandidateId={setCandidateId} runs={runs ?? []} />
      )}
    </div>
  );
}

// ---- Criteria evaluation --------------------------------------------------
function evaluateCriteria(run: RunDetail | null) {
  if (!run) return { verdict: 'INCOMPLETE' as const, checks: [] };
  const sc = run.config?.success_criteria ?? { max_error_rate_pct: 1, max_p95_ms: 50, max_p99_ms: 150, min_throughput_ops: 100, max_timeouts: 100 };
  // summary can be null for INCOMPLETE runs (or transiently after a delete), 
  // default to an empty object so criteria reads never dereference null.
  const s = run.summary ?? {};
  const checks = [
    mk('Error rate', `≤ ${sc.max_error_rate_pct}%`, formatPct(s.error_rate_pct), (s.error_rate_pct ?? 0) <= sc.max_error_rate_pct, (s.error_rate_pct ?? 0) <= sc.max_error_rate_pct * 2),
    mk('p95 latency', `≤ ${sc.max_p95_ms}ms`, formatMs(s.lat_p95_ms), (s.lat_p95_ms ?? 0) <= sc.max_p95_ms, (s.lat_p95_ms ?? 0) <= sc.max_p95_ms * 1.5),
    mk('p99 latency', `≤ ${sc.max_p99_ms}ms`, formatMs(s.lat_p99_ms), (s.lat_p99_ms ?? 0) <= sc.max_p99_ms, (s.lat_p99_ms ?? 0) <= sc.max_p99_ms * 1.5),
    mk('Throughput', `≥ ${formatNumber(sc.min_throughput_ops)} ops/s`, formatNumber(s.throughput_ops), (s.throughput_ops ?? 0) >= sc.min_throughput_ops, true),
    mk('Timeouts', `≤ ${sc.max_timeouts}`, formatNumber(s.timeouts), (s.timeouts ?? 0) <= sc.max_timeouts, (s.timeouts ?? 0) <= sc.max_timeouts * 2),
  ];
  const anyFail = checks.some((c) => !c.pass && !c.warn);
  const anyWarn = checks.some((c) => c.warn && !c.pass);
  return { verdict: anyFail ? ('FAILED' as const) : anyWarn ? ('WARNING' as const) : ('PASSED' as const), checks };
}
function mk(label: string, threshold: string, observed: string, pass: boolean, warnOk: boolean) {
  return { label, threshold, observed, pass, warn: !pass && warnOk };
}

// ---- Compare --------------------------------------------------------------
function CompareView({ baseline, candidateId, setCandidateId, runs }: { baseline: string; candidateId: string; setCandidateId: (s: string) => void; runs: { run_id: string; profile_id: string }[] }) {
  const { data: cmp } = useAsync<CompareResponse>(() => compareRuns(baseline, candidateId), [baseline, candidateId]);

  const rows = cmp ? Object.entries(cmp.delta) : [];
  const chartData = rows.map(([k, v]) => ({ metric: prettyMetric(k), baseline: v.baseline, candidate: v.candidate }));

  return (
    <>
      <Card>
        <div className="hstack wrap" style={{ gap: 14 }}>
          <div className="field" style={{ maxWidth: 260 }}>
            <span className="field-label">Baseline</span>
            <input type="text" value={baseline} disabled className="mono" />
          </div>
          <div className="field" style={{ maxWidth: 260 }}>
            <span className="field-label">Candidate</span>
            <select value={candidateId} onChange={(e) => setCandidateId(e.target.value)} className="mono">
              {runs.filter((r) => r.run_id !== baseline).map((r) => (
                <option key={r.run_id} value={r.run_id}>{r.run_id} · {r.profile_id}</option>
              ))}
            </select>
          </div>
          {cmp && (
            <div style={{ marginLeft: 'auto' }}>
              <span className="field-label">Verdict</span>
              <div style={{ marginTop: 4 }}>
                <Badge kind={cmp.verdict === 'regression' ? 'danger' : cmp.verdict === 'improvement' ? 'success' : 'neutral'} dot>{cmp.verdict}</Badge>
              </div>
            </div>
          )}
        </div>
      </Card>

      {cmp && (
        <>
          <div className="section-title">Delta</div>
          <Card pad={false}>
            <div className="table-wrap" style={{ border: 'none' }}>
              <table className="data">
                <thead><tr><th>Metric <MeasurementBadge source="client" /></th><th className="num">Baseline</th><th className="num">Candidate</th><th className="num">Δ %</th></tr></thead>
                <tbody>
                  {rows.map(([k, v]) => {
                    const lowerBetter = k !== 'throughput_ops';
                    const improved = lowerBetter ? v.delta_pct < 0 : v.delta_pct > 0;
                    const worse = lowerBetter ? v.delta_pct > 5 : v.delta_pct < -5;
                    return (
                      <tr key={k}>
                        <td className="strong">{prettyMetric(k)}</td>
                        <td className="num muted">{fmtVal(k, v.baseline)}</td>
                        <td className="num strong">{fmtVal(k, v.candidate)}</td>
                        <td className="num" style={{ color: worse ? 'var(--danger)' : improved ? 'var(--success)' : 'var(--text-secondary)', fontWeight: 600 }}>
                          {v.delta_pct > 0 ? '+' : ''}{v.delta_pct}%
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
          <div style={{ marginTop: 16 }}>
            <ChartFrame title="Baseline vs candidate" source={<MeasurementBadge source="client" />}>
              <BarChartCard data={chartData} xKey="metric" series={[{ key: 'baseline', label: 'baseline', color: 'var(--chart-2)' }, { key: 'candidate', label: 'candidate', color: 'var(--chart-1)' }]} />
            </ChartFrame>
          </div>
        </>
      )}
    </>
  );
}

function prettyMetric(k: string): string {
  return ({ throughput_ops: 'Throughput', lat_p50_ms: 'p50', lat_p95_ms: 'p95', lat_p99_ms: 'p99', error_rate_pct: 'Error %' } as Record<string, string>)[k] ?? k;
}
function fmtVal(k: string, v: number): string {
  if (k === 'throughput_ops') return formatNumber(v);
  if (k === 'error_rate_pct') return formatPct(v);
  return formatMs(v);
}
