"""Metrics collection & aggregation for the workload engine.

Client-side latency samples are collected per operation, then aggregated into
time-windowed samples (default 5s) with percentiles. Every emitted sample/metric
carries a ``measurement_source`` so client measurements are never confused with
Lakebase-internal ones (requirement 1.4).

Percentiles use numpy on the raw latency array for the window; confidence is
expressed as inter-window variability in the analysis layer.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

import numpy as np

from stresslab.config import MeasurementSource

PERCENTILES = [50, 75, 90, 95, 99, 99.9]


@dataclass
class OpResult:
    operation: str
    table: str
    latency_ms: float
    ok: bool
    rows_affected: int = 0
    committed: bool = False
    rolled_back: bool = False
    deadlock: bool = False
    timeout: bool = False
    retried: int = 0
    sqlstate: str | None = None
    error_class: str | None = None


@dataclass
class WindowSample:
    scenario_key: str
    window_start: float
    window_seconds: int
    concurrency_requested: int
    concurrency_observed: int
    ops_total: int
    ops_ok: int
    ops_failed: int
    retries: int
    timeouts: int
    throughput_ops: float
    throughput_tps: float
    lat: dict            # {avg,p50,p75,p90,p95,p99,p999,min,max}
    commits: int
    rollbacks: int
    deadlocks: int
    conns_open: int
    conns_active: int
    conns_failed: int
    measurement_source: str = MeasurementSource.CLIENT.value


def percentiles(latencies: list[float]) -> dict:
    if not latencies:
        return {k: None for k in ["avg", "p50", "p75", "p90", "p95", "p99", "p999", "min", "max"]}
    arr = np.asarray(latencies, dtype=float)
    ps = np.percentile(arr, PERCENTILES)
    return {
        "avg": float(arr.mean()),
        "p50": float(ps[0]), "p75": float(ps[1]), "p90": float(ps[2]),
        "p95": float(ps[3]), "p99": float(ps[4]), "p999": float(ps[5]),
        "min": float(arr.min()), "max": float(arr.max()),
    }


class MetricsCollector:
    """Thread-safe collector. Workers push OpResults; a sampler thread rolls
    them into windowed samples."""

    def __init__(self, scenario_key: str, window_seconds: int = 5,
                 concurrency_requested: int = 1, detailed: bool = False) -> None:
        self.scenario_key = scenario_key
        self.window_seconds = window_seconds
        self.concurrency_requested = concurrency_requested
        self.detailed = detailed
        self._lock = threading.Lock()
        self._buf: list[OpResult] = []
        self._latencies: list[float] = []
        self._active = 0
        self._conns_open = 0
        self._conns_failed = 0
        # aggregate rollups over the whole scenario
        self.op_latencies: dict[tuple, list[float]] = defaultdict(list)
        self.op_counts: dict[tuple, int] = defaultdict(int)
        self.op_rows: dict[tuple, int] = defaultdict(int)
        self.errors: dict[tuple, int] = defaultdict(int)
        self.samples: list[WindowSample] = []
        self.detailed_ops: deque = deque(maxlen=100000) if detailed else deque(maxlen=0)
        self._window_start = time.time()

    # ---- worker-side hooks ----
    def on_conn_open(self):
        with self._lock:
            self._conns_open += 1

    def on_conn_close(self):
        with self._lock:
            self._conns_open = max(0, self._conns_open - 1)

    def on_conn_fail(self):
        with self._lock:
            self._conns_failed += 1

    def enter(self):
        with self._lock:
            self._active += 1

    def leave(self):
        with self._lock:
            self._active = max(0, self._active - 1)

    def record(self, r: OpResult):
        with self._lock:
            self._buf.append(r)
            self._latencies.append(r.latency_ms)
            key = (r.operation, r.table)
            self.op_latencies[key].append(r.latency_ms)
            self.op_counts[key] += 1
            self.op_rows[key] += r.rows_affected
            if not r.ok:
                self.errors[(r.error_class or "other", r.sqlstate or "")] += 1
            if self.detailed:
                self.detailed_ops.append(r)

    # ---- sampler-side ----
    def flush_window(self, concurrency_observed_hint: int | None = None) -> WindowSample | None:
        with self._lock:
            if not self._buf:
                # still emit an idle sample so charts show gaps honestly
                buf, lats = [], []
            else:
                buf, lats = self._buf, self._latencies
            self._buf, self._latencies = [], []
            active = self._active
            conns_open = self._conns_open
            conns_failed = self._conns_failed
        now = time.time()
        elapsed = max(now - self._window_start, 1e-6)
        self._window_start = now

        ops_total = len(buf)
        ops_ok = sum(1 for r in buf if r.ok)
        ops_failed = ops_total - ops_ok
        retries = sum(r.retried for r in buf)
        timeouts = sum(1 for r in buf if r.timeout)
        commits = sum(1 for r in buf if r.committed)
        rollbacks = sum(1 for r in buf if r.rolled_back)
        deadlocks = sum(1 for r in buf if r.deadlock)

        sample = WindowSample(
            scenario_key=self.scenario_key,
            window_start=now - elapsed,
            window_seconds=self.window_seconds,
            concurrency_requested=self.concurrency_requested,
            concurrency_observed=concurrency_observed_hint if concurrency_observed_hint is not None else active,
            ops_total=ops_total, ops_ok=ops_ok, ops_failed=ops_failed,
            retries=retries, timeouts=timeouts,
            throughput_ops=ops_total / elapsed,
            throughput_tps=commits / elapsed,
            lat=percentiles(lats),
            commits=commits, rollbacks=rollbacks, deadlocks=deadlocks,
            conns_open=conns_open, conns_active=active, conns_failed=conns_failed,
        )
        self.samples.append(sample)
        return sample

    # ---- final rollups ----
    def operation_metrics(self) -> list[dict]:
        out = []
        for (op, table), lats in self.op_latencies.items():
            p = percentiles(lats)
            out.append({
                "operation": op, "table": table, "count": self.op_counts[(op, table)],
                "lat_p50_ms": p["p50"], "lat_p95_ms": p["p95"], "lat_p99_ms": p["p99"],
                "lat_avg_ms": p["avg"], "rows_affected": self.op_rows[(op, table)],
                "measurement_source": MeasurementSource.CLIENT.value,
            })
        return out

    def error_rollup(self) -> list[dict]:
        return [{"error_class": ec, "sqlstate": ss, "count": c}
                for (ec, ss), c in self.errors.items()]

    def summary(self) -> dict:
        total = sum(self.op_counts.values())
        failed = sum(self.errors.values())
        all_lat = [l for lats in self.op_latencies.values() for l in lats]
        p = percentiles(all_lat)
        return {
            "ops_total": total, "ops_failed": failed,
            "error_rate_pct": (failed / total * 100) if total else 0.0,
            "p50_ms": p["p50"], "p95_ms": p["p95"], "p99_ms": p["p99"],
            "p999_ms": p["p999"], "avg_ms": p["avg"],
            "windows": len(self.samples),
            "measurement_source": MeasurementSource.CLIENT.value,
        }


def classify_error(exc: Exception) -> tuple[str, str, str]:
    """Return (error_class, sqlstate, redacted_message). Never leak credentials."""
    sqlstate = getattr(exc, "sqlstate", None) or ""
    name = type(exc).__name__.lower()
    msg = str(exc)
    # crude redaction of anything token/password-like
    for marker in ("password", "token", "secret", "Bearer "):
        if marker.lower() in msg.lower():
            msg = "[redacted credential-bearing message]"
            break
    if "timeout" in name or sqlstate == "57014":
        cls = "timeout"
    elif sqlstate == "40P01" or "deadlock" in msg.lower():
        cls = "deadlock"
    elif sqlstate.startswith("23"):
        cls = "integrity"
    elif sqlstate == "40001":
        cls = "serialization"
    elif "connection" in name or sqlstate.startswith("08"):
        cls = "connection"
    else:
        cls = "other"
    return cls, sqlstate, msg[:300]


def evaluate_criteria(summary: dict, criteria: dict) -> tuple[str, str]:
    """Return (status, reason): PASSED / WARNING / FAILED per success criteria."""
    reasons = []
    fail = False
    warn = False
    if summary["error_rate_pct"] > criteria.get("max_error_rate_pct", 1.0):
        fail = True
        reasons.append(f"error_rate {summary['error_rate_pct']:.2f}% > {criteria['max_error_rate_pct']}%")
    p95 = summary.get("p95_ms") or 0
    if criteria.get("max_p95_ms") and p95 > criteria["max_p95_ms"]:
        warn = True
        reasons.append(f"p95 {p95:.1f}ms > {criteria['max_p95_ms']}ms")
    p99 = summary.get("p99_ms") or 0
    if criteria.get("max_p99_ms") and p99 > criteria["max_p99_ms"]:
        warn = True
        reasons.append(f"p99 {p99:.1f}ms > {criteria['max_p99_ms']}ms")
    if fail:
        return "FAILED", "; ".join(reasons)
    if warn:
        return "WARNING", "; ".join(reasons)
    return "PASSED", "all criteria met"
