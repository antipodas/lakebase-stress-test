// Shared run-config state: Workload Builder writes it, Run Test reads it.
import { createContext, useContext, useMemo, useState, type ReactNode } from 'react';
import type { RunConfig, RunMode } from './types';

export const DEFAULT_CONFIG: RunConfig = {
  // "Validation" is low-concurrency by design; a modest pool warms fast and
  // avoids a long silent cold-start when the worker opens the pool.
  concurrency: 25,
  duration_s: 300,
  operations: 0, // 0 = duration-bounded
  batch_size: 50000,
  pool_size: 25,
  hot_key_pct: 15,
  key_distribution: 'zipf',
  rw_mix: { read: 70, write: 30 },
  timeout_ms: 30000,
  retries: 2,
  trace_level: 'errors',
  target_branch: 'retail-stress-main',
  success_criteria: {
    max_error_rate_pct: 1.0,
    max_p95_ms: 50,
    max_p99_ms: 150,
    min_throughput_ops: 100,
    max_timeouts: 100,
  },
};

interface Ctx {
  config: RunConfig;
  setConfig: (c: RunConfig) => void;
  patch: (p: Partial<RunConfig>) => void;
  profileId: string;
  setProfileId: (id: string) => void;
  mode: RunMode;
  setMode: (m: RunMode) => void;
  // Active run id, shared across tabs and persisted, so leaving Run Test to
  // watch Live Metrics (which unmounts Run Test) does not lose the running run.
  activeRunId: string | null;
  setActiveRunId: (id: string | null) => void;
}

const RunConfigContext = createContext<Ctx | null>(null);

const RUN_KEY = 'rpl-active-run-id';

export function RunConfigProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<RunConfig>(DEFAULT_CONFIG);
  const [profileId, setProfileId] = useState('mixed_70_20_10');
  const [mode, setMode] = useState<RunMode>('validation');
  const [activeRunId, setActiveRunIdState] = useState<string | null>(
    () => localStorage.getItem(RUN_KEY) || null
  );

  const setActiveRunId = (id: string | null) => {
    setActiveRunIdState(id);
    if (id) localStorage.setItem(RUN_KEY, id);
    else localStorage.removeItem(RUN_KEY);
  };

  const value = useMemo<Ctx>(
    () => ({
      config,
      setConfig,
      patch: (p) => setConfig((c) => ({ ...c, ...p })),
      profileId,
      setProfileId,
      mode,
      setMode,
      activeRunId,
      setActiveRunId,
    }),
    [config, profileId, mode, activeRunId]
  );

  return <RunConfigContext.Provider value={value}>{children}</RunConfigContext.Provider>;
}

export function useRunConfig(): Ctx {
  const ctx = useContext(RunConfigContext);
  if (!ctx) throw new Error('useRunConfig must be used within RunConfigProvider');
  return ctx;
}

/** Estimate ops & duration for a config (mirrors backend dry-run heuristic). */
export function estimate(config: RunConfig): { ops: number; durationS: number } {
  const durationS = config.duration_s;
  const ops = config.operations > 0 ? config.operations : Math.round(config.concurrency * durationS * 320);
  return { ops, durationS };
}
