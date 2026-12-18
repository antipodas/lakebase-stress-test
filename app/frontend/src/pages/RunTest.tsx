import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createRun, dryRun, cancelRun, getLogs, getRun, clearLock } from '../lib/api';
import { usePoll } from '../lib/hooks';
import { Card, StatTile, Badge, StatusBadge, Modal, Progress, MeasurementBadge, Empty } from '../components/ui';
import { IconRun, IconStop, IconCheck, IconAlert, IconArrow, IconRefresh } from '../components/icons';
import { useRunConfig, estimate } from '../lib/runConfig';
import { formatCompact, formatDuration, formatDateTime } from '../lib/format';
import type { DryRunResponse, RunMode, LogEntry, RunDetail } from '../lib/types';

const MODES: { id: RunMode; label: string; desc: string; danger?: boolean }[] = [
  { id: 'smoke', label: 'Smoke', desc: '~1 GiB · integrity + baseline' },
  { id: 'validation', label: 'Validation', desc: '~10 GiB · all scenarios, low concurrency' },
  { id: 'full', label: 'Full', desc: '~500 GiB · full ramp · high cost', danger: true },
  { id: 'custom', label: 'Custom', desc: 'exactly as configured in Builder' },
];

const CONFIRM_PHRASE = 'CONFIRM FULL 500GB';

const SCENARIO_PLAN = [
  { key: 'A_baseline', label: 'Baseline point lookups' },
  { key: 'B_range', label: 'Indexed range scans' },
  { key: 'C_writes', label: 'Order write path' },
  { key: 'D_mixed', label: 'Mixed OLTP' },
  { key: 'E_ramp', label: 'Concurrency ramp' },
  { key: 'F_hotkeys', label: 'Hot-key contention' },
  { key: 'G_boundary', label: 'Boundary / OLAP' },
];

type Phase = 'idle' | 'running' | 'done';

export default function RunTest() {
  const { config, profileId, mode, setMode, patch, activeRunId, setActiveRunId } = useRunConfig();
  const navigate = useNavigate();

  const [plan, setPlan] = useState<DryRunResponse['plan'] | null>(null);
  const [validating, setValidating] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmText, setConfirmText] = useState('');
  // The run we're displaying. Seeded from the persisted active run so leaving to
  // Live Metrics and returning keeps showing it. `activeRunId` (context,
  // persisted) marks a run as still in-flight; `runId` here is what we render.
  const [runId, setRunIdLocal] = useState<string | null>(activeRunId);
  // Setting the run marks it active (persisted) AND displays it.
  const setRunId = (id: string | null) => { setActiveRunId(id); setRunIdLocal(id); };
  // Recover the phase from a persisted run: if there is an active run id when we
  // mount, resume in the "running" view until the backend reports terminal.
  const [phase, setPhase] = useState<Phase>(activeRunId ? 'running' : 'idle');
  const [elapsed, setElapsed] = useState(0);
  const [logLevel, setLogLevel] = useState<string>('');
  const [scenarioIdx, setScenarioIdx] = useState(0);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [lockHeld, setLockHeld] = useState(false);
  const [launching, setLaunching] = useState(false);

  const est = estimate(config);

  // Pre-flight checklist
  const preflight = [
    { ok: config.pool_size >= config.concurrency / 8, label: 'Pool size adequate for concurrency', detail: `${config.pool_size} conns / ${config.concurrency} workers` },
    { ok: config.target_branch !== 'production' && !!config.target_branch, label: 'Target is a working branch (not production)', detail: config.target_branch },
    { ok: config.timeout_ms >= 1000, label: 'Statement timeout ≥ 1s', detail: `${config.timeout_ms} ms` },
    { ok: config.duration_s > 0 || config.operations > 0, label: 'Run has a bound (duration or ops)', detail: config.operations > 0 ? `${formatCompact(config.operations)} ops` : `${config.duration_s}s` },
    { ok: config.success_criteria.max_p99_ms > 0, label: 'Success criteria defined', detail: `p99 ≤ ${config.success_criteria.max_p99_ms}ms` },
  ];
  const preflightPass = preflight.every((p) => p.ok);

  const handleValidate = async () => {
    setValidating(true);
    const res = await dryRun({ mode, profile_id: profileId, config });
    setPlan(res.plan);
    setValidating(false);
  };

  const startRun = async () => {
    setLaunching(true);
    setLaunchError(null);
    setLockHeld(false);
    try {
      const res = await createRun({ mode, profile_id: profileId, config });
      setRunId(res.run_id);
      setPhase('running');
      setElapsed(0);
      setScenarioIdx(0);
    } catch (e) {
      const status = (e as Error & { status?: number }).status;
      // 409 = a benchmark lock is already held (often a crashed prior run).
      // Offer to clear it so the test can be relaunched.
      if (status === 409) setLockHeld(true);
      setLaunchError((e as Error).message);
    } finally {
      setLaunching(false);
    }
  };

  const clearLockAndRetry = async () => {
    await clearLock('benchmark');
    setLockHeld(false);
    setLaunchError(null);
    await startRun();
  };

  // Reset the panel back to the launch controls so a new run can be started.
  // Without this, the completed view has no path back to "Launch", which is
  // why a finished run could not be relaunched.
  const resetToIdle = () => {
    setPhase('idle');
    setRunId(null);
    setElapsed(0);
    setScenarioIdx(0);
    setLaunchError(null);
    setLockHeld(false);
  };

  const requestLaunch = () => {
    if (mode === 'full') setConfirmOpen(true);
    else startRun();
  };

  // Elapsed ticker while running (client-side wall clock).
  useEffect(() => {
    if (phase !== 'running') return;
    const iv = setInterval(() => setElapsed((e) => e + 1), 1000);
    return () => clearInterval(iv);
  }, [phase]);

  // Poll the REAL run while running: reflect live scenario states + detect the
  // real terminal status (worker dispatched to a Job, this is not simulated).
  const { data: liveRun } = usePoll<RunDetail>(
    (signal) => getRun(runId as string, signal),
    2500,
    phase === 'running' && !!runId,
    [runId]
  );
  useEffect(() => {
    if (!liveRun) return;
    const terminal = ['PASSED', 'WARNING', 'FAILED', 'CANCELLED'];
    if (terminal.includes(liveRun.status)) {
      setPhase('done');
      // The run is finished, clear the *persisted* active marker so a later
      // visit doesn't resume a completed run, but keep showing it locally in the
      // done view. (The result also stays in Results & Analysis.)
      if (activeRunId) setActiveRunId(null);
    }
    const done = (liveRun.scenarios || []).filter((s) => s.finished_at).length;
    setScenarioIdx(done);
  }, [liveRun]);

  const { data: logs } = usePoll<LogEntry[]>(
    (signal) => getLogs(runId ?? undefined, logLevel || undefined, signal),
    2000,
    phase === 'running',
    [runId, logLevel]
  );

  const cancel = async () => {
    if (runId) await cancelRun(runId);
    setPhase('done');
  };

  return (
    <div className="page">
      <div className="page-header">
        <div className="spread wrap">
          <div>
            <h2>Run Test</h2>
            <p className="lead">Validate the configuration, dry-run it against the server, then launch. Full tests require an explicit typed confirmation.</p>
          </div>
          <button className="btn btn-sm" onClick={() => navigate('/builder')}>Edit workload</button>
        </div>
      </div>

      {/* Mode selector */}
      <div className="section-title">Mode</div>
      <div className="grid grid-4">
        {MODES.map((m) => (
          <button
            key={m.id}
            className="card card-pad"
            style={{
              textAlign: 'left',
              cursor: 'pointer',
              border: mode === m.id ? `1px solid ${m.danger ? 'var(--danger)' : 'var(--accent)'}` : undefined,
              background: mode === m.id ? (m.danger ? 'var(--danger-soft)' : 'var(--accent-soft)') : undefined,
            }}
            onClick={() => { setMode(m.id); setPlan(null); }}
          >
            <div className="spread" style={{ marginBottom: 5 }}>
              <span className="strong">{m.label}</span>
              {m.danger && <IconAlert width={14} height={14} style={{ color: 'var(--danger)' }} />}
            </div>
            <span className="tiny secondary">{m.desc}</span>
          </button>
        ))}
      </div>

      {mode === 'full' && (
        <div className="callout callout-danger" style={{ marginTop: 14 }}>
          <strong><IconAlert width={14} height={14} style={{ verticalAlign: '-2px', marginRight: 5 }} />Full test warning.</strong> This targets ~500 GiB across
          the full concurrency ramp, expect a <strong>multi-hour</strong> run at <strong>significant compute cost</strong>. You will be asked to type
          “{CONFIRM_PHRASE}” before it starts.
        </div>
      )}

      {phase === 'idle' && (
        <>
          {/* Config summary + dry run */}
          <div className="grid grid-2" style={{ marginTop: 20, alignItems: 'start' }}>
            <Card title="Configuration summary" sub={`profile ${profileId}`}>
              <dl className="kv">
                <dt>Concurrency</dt><dd>{config.concurrency}</dd>
                <dt>Read / write</dt><dd>{config.rw_mix?.read ?? ', '} / {config.rw_mix?.write ?? ', '}</dd>
                <dt>Duration</dt><dd>{config.duration_s ? formatDuration(config.duration_s) : 'op-bounded'}</dd>
                <dt>Operations</dt><dd>{config.operations ? formatCompact(config.operations) : 'time-bounded'}</dd>
                <dt>Pool size</dt><dd>{config.pool_size}</dd>
                <dt>Hot-key %</dt><dd>{config.hot_key_pct}%</dd>
                <dt>Key distribution</dt><dd>{config.key_distribution}</dd>
                <dt>Timeout / retries</dt><dd>{config.timeout_ms}ms · {config.retries}</dd>
                <dt>Target branch</dt><dd className="mono">{config.target_branch}</dd>
              </dl>
            </Card>

            <Card title="Pre-flight checklist">
              <div className="vstack" style={{ gap: 8 }}>
                {preflight.map((p, i) => (
                  <div key={i} className="spread" style={{ padding: '4px 0' }}>
                    <span className="hstack" style={{ gap: 9 }}>
                      <span className={`dot ${p.ok ? 'dot-success' : 'dot-warning'}`} />
                      <span className="small">{p.label}</span>
                    </span>
                    <span className="tiny muted mono">{p.detail}</span>
                  </div>
                ))}
              </div>
              {!preflightPass && (
                <div className="callout callout-warning" style={{ marginTop: 12 }}>
                  Some checks warn. You can still launch, but review pool sizing / bounds first.
                </div>
              )}
            </Card>
          </div>

          {/* Dry run result */}
          <div className="section-title">Dry run</div>
          <Card>
            {!plan ? (
              <div className="spread wrap">
                <span className="secondary small">Estimate: {formatCompact(est.ops)} operations over {formatDuration(est.durationS)}. Run a server-side dry run to see the plan and warnings.</span>
                <button className="btn" onClick={handleValidate} disabled={validating}>
                  {validating ? 'Validating…' : 'Validate & dry run'}
                </button>
              </div>
            ) : (
              <>
                <div className="grid grid-3">
                  <StatTile label={<span className="hstack" style={{ gap: 5 }}>Estimated ops <MeasurementBadge source="configured" /></span>} value={formatCompact(plan.estimated_ops)} />
                  <StatTile label="Estimated duration" value={formatDuration(plan.estimated_duration_s)} />
                  <StatTile label="Warnings" value={plan.warnings.length} accent={plan.warnings.length > 0} />
                </div>
                <div className="divider" />
                <div className="grid grid-2">
                  <div>
                    <div className="field-label" style={{ marginBottom: 8 }}>Resources touched</div>
                    <div className="vstack" style={{ gap: 6 }}>
                      {plan.resources.map((r, i) => (
                        <div key={i} className="hstack small secondary" style={{ gap: 8 }}><span className="dot dot-neutral" />{r}</div>
                      ))}
                    </div>
                  </div>
                  <div>
                    <div className="field-label" style={{ marginBottom: 8 }}>Warnings</div>
                    {plan.warnings.length ? (
                      <div className="vstack" style={{ gap: 8 }}>
                        {plan.warnings.map((w, i) => (
                          <div key={i} className="callout callout-warning" style={{ padding: '8px 12px' }}>{w}</div>
                        ))}
                      </div>
                    ) : (
                      <div className="callout" style={{ borderLeftColor: 'var(--success)' }}><IconCheck width={13} height={13} style={{ verticalAlign: '-2px', marginRight: 5, color: 'var(--success)' }} />No warnings, plan looks clean.</div>
                    )}
                  </div>
                </div>
              </>
            )}
          </Card>

          {/* Duration control, each scenario runs for this long, so the total
              run ≈ duration × number of scenarios. Longer = more to watch live. */}
          <div className="section-title">Duration per scenario</div>
          <Card>
            <div className="spread wrap" style={{ gap: 14 }}>
              <span className="secondary small">
                Each scenario runs for this long. With {mode === 'smoke' ? '1' : SCENARIO_PLAN.length} scenario{mode === 'smoke' ? '' : 's'}, the whole run takes about{' '}
                <strong>{formatDuration((config.duration_s || 60) * (mode === 'smoke' ? 1 : SCENARIO_PLAN.length))}</strong>.
              </span>
              <div className="hstack wrap" style={{ gap: 8 }}>
                {[
                  { label: '2 min', s: 120 },
                  { label: '5 min', s: 300 },
                  { label: '15 min', s: 900 },
                  { label: '30 min', s: 1800 },
                  { label: '60 min', s: 3600 },
                ].map((d) => (
                  <button
                    key={d.s}
                    className={`chip ${config.duration_s === d.s ? 'active' : ''}`}
                    onClick={() => patch({ duration_s: d.s, operations: 0 })}
                  >
                    {d.label}
                  </button>
                ))}
              </div>
            </div>
          </Card>

          {/* Launch bar */}
          <div className="section-title">Launch</div>
          <Card>
            <div className="spread wrap" style={{ gap: 14 }}>
              <span className="secondary small">
                Launch a <strong>{MODES.find((m) => m.id === mode)?.label}</strong> run on branch <span className="mono">{config.target_branch}</span> with profile <span className="mono">{profileId}</span>.
              </span>
              <button className={`btn ${mode === 'full' ? 'btn-danger' : 'btn-primary'}`} onClick={requestLaunch} disabled={launching}>
                <IconRun className="btn-icon" /> {launching ? 'Launching…' : mode === 'full' ? 'Launch full test…' : 'Launch run'}
              </button>
            </div>
            {launchError && (
              <div className={`callout ${lockHeld ? 'callout-warning' : 'callout-danger'}`} style={{ marginTop: 12 }}>
                <div className="spread wrap" style={{ gap: 10 }}>
                  <span className="small">
                    {lockHeld
                      ? 'A benchmark run is already registered as active. If a previous run crashed, its lock may be stuck, clear it to relaunch.'
                      : `Launch failed: ${launchError}`}
                  </span>
                  {lockHeld && (
                    <button className="btn btn-sm" onClick={clearLockAndRetry}>
                      <IconRefresh className="btn-icon" /> Clear lock &amp; retry
                    </button>
                  )}
                </div>
              </div>
            )}
          </Card>
        </>
      )}

      {/* Running / done view */}
      {phase !== 'idle' && (
        <>
          <div className="section-title" style={{ marginTop: 22 }}>
            <span className="spread">
              <span className="hstack" style={{ gap: 10 }}>
                {phase === 'running' && <span className="dot dot-live" />}
                Run <span className="mono" style={{ color: 'var(--text)' }}>{runId}</span>
                {phase === 'done' && <StatusBadge status={liveRun?.status ?? 'PASSED'} />}
              </span>
            </span>
          </div>

          <div className="grid grid-4">
            <StatTile label="Phase" value={phase === 'running' ? 'Running' : 'Completed'} />
            <StatTile label="Elapsed" value={formatDuration(elapsed)} source="client" />
            <StatTile label="Scenario" value={(() => {
              const total = liveRun?.scenarios?.length || SCENARIO_PLAN.length;
              const doneN = liveRun?.scenarios ? liveRun.scenarios.filter((s) => s.finished_at).length : scenarioIdx;
              return `${Math.min(phase === 'done' ? total : doneN + 1, total)} / ${total}`;
            })()} />
            <StatTile label="Actions" value={
              phase === 'running' ? (
                <div className="hstack" style={{ gap: 8 }}>
                  <button className="btn btn-sm btn-primary" onClick={() => navigate('/live')}>Watch live <IconArrow className="btn-icon" /></button>
                  <button className="btn btn-danger btn-sm" onClick={cancel}><IconStop className="btn-icon" /> Cancel</button>
                </div>
              ) : (
                <div className="hstack" style={{ gap: 8 }}>
                  <button className="btn btn-sm btn-primary" onClick={resetToIdle}><IconRun className="btn-icon" /> Run again</button>
                  <button className="btn btn-sm" onClick={() => navigate('/live')}>Live metrics <IconArrow className="btn-icon" /></button>
                </div>
              )
            } />
          </div>

          <div className="grid grid-2" style={{ marginTop: 16, alignItems: 'start' }}>
            <Card title="Per-scenario progress" sub="live from the worker run">
              <div className="vstack" style={{ gap: 12 }}>
                {(() => {
                  // Prefer the REAL scenarios reported by the run; fall back to
                  // the planned list before the first status arrives (cold start).
                  const live = liveRun?.scenarios || [];
                  const list = live.length
                    ? live.map((s) => ({ key: s.scenario_key, label: '', status: s.status, finished: !!s.finished_at }))
                    : SCENARIO_PLAN.map((s, i) => ({
                        key: s.key, label: s.label,
                        status: null as string | null,
                        finished: i < scenarioIdx || phase === 'done',
                      }));
                  return list.map((s, i) => {
                    const active = !s.finished && (i === scenarioIdx);
                    const state = s.finished ? 'done' : active ? 'active' : 'pending';
                    return (
                      <div key={s.key + i}>
                        <div className="spread" style={{ marginBottom: 5 }}>
                          <span className="hstack small" style={{ gap: 8 }}>
                            <span className={`dot ${state === 'done' ? 'dot-success' : state === 'active' ? 'dot-live' : 'dot-neutral'}`} />
                            <span className="mono tiny muted">{s.key}</span> {s.label}
                          </span>
                          {state === 'done' && <Badge kind={s.status === 'FAILED' ? 'danger' : s.status === 'WARNING' ? 'warning' : 'success'}>{s.status || 'done'}</Badge>}
                          {state === 'active' && <Badge kind="accent">running</Badge>}
                          {state === 'pending' && <span className="tiny muted">{runId && !liveRun?.scenarios?.length ? 'worker starting…' : 'queued'}</span>}
                        </div>
                        <Progress value={state === 'done' ? 100 : state === 'active' ? 40 + (elapsed % 6) * 9 : 0} kind={state === 'done' ? 'success' : undefined} />
                      </div>
                    );
                  });
                })()}
              </div>
            </Card>

            <Card
              title="Logs"
              sub={phase === 'running' ? 'polling · 2s' : 'final'}
              action={
                <select value={logLevel} onChange={(e) => setLogLevel(e.target.value)} style={{ width: 130 }}>
                  <option value="">All levels</option>
                  <option value="error">Errors</option>
                  <option value="warn">Warnings</option>
                  <option value="info">Info</option>
                  <option value="debug">Debug</option>
                </select>
              }
            >
              <div style={{ maxHeight: 320, overflowY: 'auto', fontFamily: 'var(--font-mono)', fontSize: 11.5 }}>
                {(logs ?? []).length ? (
                  (logs ?? []).map((l, i) => (
                    <div key={i} className="hstack" style={{ gap: 8, padding: '3px 0', borderBottom: '1px solid var(--border)' }}>
                      <span className="muted" style={{ minWidth: 62 }}>{formatDateTime(l.ts).split(', ')[1] ?? formatDateTime(l.ts)}</span>
                      <LogLevel level={l.level} />
                      <span className="muted" style={{ minWidth: 78 }}>{l.scenario}</span>
                      <span className="secondary">{l.message}</span>
                    </div>
                  ))
                ) : (
                  <Empty title="No log lines">Waiting for the first sample window.</Empty>
                )}
              </div>
            </Card>
          </div>
        </>
      )}

      {/* Full-test confirmation modal */}
      {confirmOpen && (
        <Modal
          title={<span className="hstack" style={{ gap: 8, color: 'var(--danger)' }}><IconAlert width={18} height={18} /> Confirm full 500 GiB test</span>}
          onClose={() => { setConfirmOpen(false); setConfirmText(''); }}
          footer={
            <>
              <button className="btn" onClick={() => { setConfirmOpen(false); setConfirmText(''); }}>Cancel</button>
              <button
                className="btn btn-danger"
                disabled={confirmText.trim() !== CONFIRM_PHRASE}
                onClick={() => { setConfirmOpen(false); setConfirmText(''); startRun(); }}
              >
                <IconRun className="btn-icon" /> Launch full test
              </button>
            </>
          }
        >
          <p>You are about to launch a <strong>full 500 GiB soak test</strong> on branch <span className="mono">{config.target_branch}</span>. This will run for potentially several hours and incur significant compute cost.</p>
          <div className="callout callout-danger" style={{ margin: '14px 0' }}>
            Type <strong>{CONFIRM_PHRASE}</strong> exactly to enable the launch button.
          </div>
          <input
            type="text"
            autoFocus
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            placeholder={CONFIRM_PHRASE}
            className="mono"
            style={{ letterSpacing: '0.03em' }}
          />
        </Modal>
      )}
    </div>
  );
}

function LogLevel({ level }: { level: LogEntry['level'] }) {
  const map: Record<LogEntry['level'], { c: string; label: string }> = {
    error: { c: 'var(--danger)', label: 'ERR ' },
    warn: { c: 'var(--warning)', label: 'WARN' },
    info: { c: 'var(--info)', label: 'INFO' },
    debug: { c: 'var(--text-muted)', label: 'DBG ' },
  };
  return <span style={{ color: map[level].c, fontWeight: 700, minWidth: 34 }}>{map[level].label}</span>;
}
