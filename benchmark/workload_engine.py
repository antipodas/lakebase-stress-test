"""Workload engine: runs declarative profiles with real concurrency.

Responsibilities:
- Spin up N worker threads, each pulling operations weighted by the profile mix.
- Honour duration/operations budgets and per-run budget caps (cost protection).
- Retries with the configured count; classify errors.
- Cancellation: cooperative via a threading.Event checked by every worker.
- A sampler thread flushes windowed samples and persists them.
- Ramp/spike/soak orchestration by re-running scenarios at concurrency levels.

Latency here is measured client-side (measurement_source=client). Resource
metrics (CPU/storage/connections) are captured separately from pg/APIs.
"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from typing import Callable

from stresslab.config import Config
from .connection_pool import LakebasePool
from .metrics import MetricsCollector, evaluate_criteria
from .profiles import WorkloadProfile
from .scenarios.operations import OP_TABLE, KeyPicker, OpContext


@dataclass
class ScenarioResult:
    scenario_key: str
    concurrency: int
    started_at: float
    finished_at: float
    summary: dict
    status: str
    status_reason: str
    samples: list
    operation_metrics: list
    errors: list


def _normalise(mix: dict) -> list[tuple[str, float]]:
    total = sum(mix.values()) or 1.0
    cum, acc = [], 0.0
    for op, w in mix.items():
        acc += w / total
        cum.append((op, acc))
    return cum


def _pick_op(cum: list[tuple[str, float]], r: float) -> str:
    for op, threshold in cum:
        if r <= threshold:
            return op
    return cum[-1][0]


class WorkloadEngine:
    def __init__(self, cfg: Config, bounds: dict,
                 sample_sink: Callable[[object], None] | None = None,
                 log_sink: Callable[[str, str], None] | None = None) -> None:
        self.cfg = cfg
        self.bounds = bounds                 # approx row counts per entity
        self.sample_sink = sample_sink or (lambda s: None)
        self.log = log_sink or (lambda level, msg: None)
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run_profile(self, profile: WorkloadProfile,
                    concurrency: int | None = None) -> ScenarioResult:
        """Run a single profile at a given concurrency for its duration/ops."""
        conc = concurrency or profile.concurrency
        scenario_key = f"{profile.profile_id}@{conc}"
        detailed = profile.trace_level == "detailed"
        mc = MetricsCollector(scenario_key, self.cfg.benchmark["sample_window_seconds"],
                              concurrency_requested=conc, detailed=detailed)
        pool = LakebasePool(self.cfg, size=max(profile.pool_size, conc), database=self.cfg.database)
        self.log("info", f"scenario {scenario_key}: warming pool ({max(profile.pool_size, conc)} conns)…")
        pool.warm(progress=lambda opened, target:
                  self.log("info", f"scenario {scenario_key}: pool ready {opened}/{target} connections"))

        cum = _normalise(profile.op_mix)
        budget = self.cfg.benchmark["budget"]
        deadline = time.time() + (profile.duration_s or 60)
        op_cap = profile.operations
        max_ops = min(op_cap or budget["max_operations"], budget["max_operations"])
        started = time.time()
        churn = (profile.profile_id == "connection_churn")

        stop = threading.Event()
        op_counter = {"n": 0}
        counter_lock = threading.Lock()

        def worker(wid: int):
            picker = KeyPicker(self.bounds, profile.key_distribution,
                               self.cfg.seed["zipf_s"], profile.hot_key_pct,
                               seed=self.cfg.master_seed + wid)
            rng = random.Random(self.cfg.master_seed + wid * 7919)
            conn = None
            if not churn:
                conn = pool.acquire()
                mc.on_conn_open()
            while not stop.is_set() and not self._cancel.is_set():
                if time.time() >= deadline:
                    break
                with counter_lock:
                    if op_counter["n"] >= max_ops:
                        break
                    op_counter["n"] += 1
                op_name = _pick_op(cum, rng.random())
                fn = OP_TABLE.get(op_name, OP_TABLE["point_read"])
                if churn:
                    conn = pool.open_ephemeral(); mc.on_conn_open()
                ctx = OpContext(conn, picker)
                mc.enter()
                attempt = 0
                while True:
                    res = fn(ctx)
                    if res.ok or attempt >= profile.retries or res.error_class in ("integrity",):
                        res.retried = attempt
                        break
                    attempt += 1
                    time.sleep(min(0.05 * attempt, 0.5))  # simple backoff
                mc.record(res)
                mc.leave()
                if churn:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    mc.on_conn_close()
            if not churn and conn is not None:
                pool.release(conn)
                mc.on_conn_close()

        def sampler():
            window = self.cfg.benchmark["sample_window_seconds"]
            while not stop.is_set() and not self._cancel.is_set() and time.time() < deadline:
                time.sleep(window)
                s = mc.flush_window()
                if s:
                    self.sample_sink(s)

        threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(conc)]
        samp = threading.Thread(target=sampler, daemon=True)
        self.log("info", f"scenario {scenario_key}: starting {conc} workers, "
                          f"duration={profile.duration_s}s, cap={max_ops}")
        for t in threads:
            t.start()
        samp.start()
        for t in threads:
            t.join(timeout=(profile.duration_s or 60) + 30)
        stop.set()
        samp.join(timeout=5)
        # final window
        final = mc.flush_window()
        if final:
            self.sample_sink(final)
        pool.close_all()

        summary = mc.summary()
        summary["pool_stats"] = pool.stats
        status, reason = evaluate_criteria(summary, profile.success_criteria)
        if self._cancel.is_set():
            status, reason = "CANCELLED", "cancelled by user"
        self.log("info", f"scenario {scenario_key}: {status}, {reason} "
                          f"(ops={summary['ops_total']}, err={summary['error_rate_pct']:.2f}%)")
        return ScenarioResult(
            scenario_key=scenario_key, concurrency=conc, started_at=started,
            finished_at=time.time(), summary=summary, status=status,
            status_reason=reason, samples=mc.samples,
            operation_metrics=mc.operation_metrics(), errors=mc.error_rollup())

    def run_ramp(self, profile: WorkloadProfile, levels: list[int]) -> list[ScenarioResult]:
        """Ramp-up/ramp-down: run the profile at each concurrency level, capped
        by the detected quota (max_pool_size)."""
        cap = self.cfg.benchmark["max_pool_size"]
        results = []
        prev_err = None
        for lvl in levels:
            if self._cancel.is_set():
                break
            lvl = min(lvl, cap)
            self.log("info", f"ramp level {lvl}")
            r = self.run_profile(profile, concurrency=lvl)
            # detect error/latency inflection point
            err = r.summary["error_rate_pct"]
            if prev_err is not None and prev_err > 0 and err > prev_err * (
                    1 + profile.success_criteria.get("max_error_growth_pct_per_level", 200) / 100):
                self.log("warning", f"error inflection at concurrency {lvl}: {prev_err:.2f}%→{err:.2f}%")
            prev_err = err
            results.append(r)
        return results

    def run_spike(self, profile: WorkloadProfile, low: int, high: int,
                  hold_s: int = 30) -> list[ScenarioResult]:
        """Low → abrupt spike → hold → abrupt drop."""
        seq = [(low, hold_s), (high, hold_s), (low, hold_s)]
        results = []
        for conc, dur in seq:
            if self._cancel.is_set():
                break
            p = WorkloadProfile(**{**profile.to_dict(), "concurrency": conc, "duration_s": dur})
            results.append(self.run_profile(p, concurrency=conc))
        return results
