"""Run orchestrator, executes a full benchmark run (multiple scenarios) and
persists everything. Invoked by the async worker, never inside the HTTP process.

Maps the requirement scenarios A-P onto profiles + engine orchestration modes
and writes per-scenario samples/metrics/errors as they complete, so the UI can
poll partial progress.
"""
from __future__ import annotations

import platform
from typing import Callable

from stresslab.config import Config
from stresslab.db import connect
from .metrics import evaluate_criteria
from .profiles import WorkloadProfile, builtin_profiles
from .results_store import ResultsStore
from .workload_engine import WorkloadEngine


# scenario key -> (profile_id, orchestration)
SCENARIO_PLAN = {
    "A_baseline":        ("baseline", "single"),
    "B_read_heavy":      ("read_heavy", "single"),
    "C_mixed":           ("mixed_70_20_10", "single"),
    "D_write_heavy":     ("write_heavy", "single"),
    "E_checkout":        ("checkout_tx", "single"),
    "F_hot_keys":        ("hot_keys", "single"),
    "G_batch_vs_single": ("batch_vs_single", "single"),
    "H_complex_selects": ("complex_selects", "single"),
    "I_conn_churn":      ("connection_churn", "single"),
    "J_ramp":            ("mixed_70_20_10", "ramp"),
    "K_spike":           ("mixed_70_20_10", "spike"),
    "L_soak":            ("mixed_70_20_10", "single"),  # long duration set by config
}


class BenchmarkRunner:
    def __init__(self, cfg: Config, log_sink: Callable[[str, str], None] | None = None):
        self.cfg = cfg
        self.log = log_sink or (lambda l, m: None)
        self.engine: WorkloadEngine | None = None

    def cancel(self):
        if self.engine:
            self.engine.cancel()

    def run(self, run_id: str, scenario_keys: list[str],
            profile_override: WorkloadProfile | None = None,
            launched_by: str = "system") -> dict:
        conn = connect(self.cfg)
        store = ResultsStore(conn)
        bounds = store.approx_bounds()

        def sink(sample):
            store.save_sample(run_id, sample)

        self.engine = WorkloadEngine(self.cfg, bounds, sample_sink=sink, log_sink=self.log)
        profiles = builtin_profiles()
        overall = {"scenarios": {}, "worst_status": "PASSED"}
        rank = {"PASSED": 0, "WARNING": 1, "FAILED": 2, "CANCELLED": 3}
        all_results: list = []
        final_status = "FAILED"  # overwritten on success; the finally always runs

        # Whatever happens below, the run MUST reach a terminal state, a run left
        # INCOMPLETE (worker died / a scenario hung / cleanup threw) is the "run
        # never finishes" bug. So the scenario loop is fully guarded and
        # finish_run() runs in a finally.
        try:
            for skey in scenario_keys:
                if self.engine.cancelled:
                    break
                profile_id, mode = SCENARIO_PLAN.get(skey, ("baseline", "single"))
                profile = profile_override or profiles[profile_id]
                store.add_scenario(run_id, skey, profile.concurrency, profile.to_dict())
                self.log("info", f"=== scenario {skey} ({profile_id}, {mode}) ===")

                try:
                    if mode == "ramp":
                        results = self.engine.run_ramp(profile, self.cfg.benchmark["ramp_levels"])
                    elif mode == "spike":
                        lv = self.cfg.benchmark["ramp_levels"]
                        results = self.engine.run_spike(profile, low=lv[0], high=min(lv[-1], self.cfg.benchmark["max_pool_size"]))
                    else:
                        results = [self.engine.run_profile(profile)]
                except Exception as exc:  # noqa: BLE001, one scenario must not sink the run
                    self.log("error", f"scenario {skey} failed: {str(exc)[:200]}")
                    store.finish_scenario(run_id, skey, "FAILED")
                    overall["scenarios"][skey] = {"status": "FAILED", "levels": []}
                    if rank["FAILED"] > rank[overall["worst_status"]]:
                        overall["worst_status"] = "FAILED"
                    continue

                worst = "PASSED"
                for r in results:
                    store.save_operation_metrics(run_id, r.scenario_key, r.operation_metrics)
                    store.save_errors(run_id, r.scenario_key, r.errors)
                    if rank[r.status] > rank[worst]:
                        worst = r.status
                    all_results.append(r)
                store.finish_scenario(run_id, skey, worst)
                overall["scenarios"][skey] = {"status": worst,
                                              "levels": [r.summary for r in results]}
                if rank[worst] > rank[overall["worst_status"]]:
                    overall["worst_status"] = worst

            # capture a couple of Lakebase-side resource metrics (best-effort)
            try:
                self._capture_pg_metrics(conn, store, run_id)
            except Exception as exc:  # noqa: BLE001
                self.log("warning", f"pg metric capture skipped: {str(exc)[:120]}")

            overall.update(self._headline(all_results))
            final_status = "CANCELLED" if self.engine.cancelled else overall["worst_status"]
        except Exception as exc:  # noqa: BLE001
            self.log("error", f"run failed: {str(exc)[:200]}")
            final_status = "FAILED"
            overall.setdefault("error", str(exc)[:400])
            overall.update(self._headline(all_results))
        finally:
            try:
                store.finish_run(run_id, final_status,
                                 f"{len(overall['scenarios'])} scenarios executed", overall)
            except Exception as exc:  # noqa: BLE001
                self.log("error", f"finish_run failed: {str(exc)[:150]}")
            try:
                conn.close()
            except Exception:
                pass
        return {"status": final_status, "summary": overall}

    @staticmethod
    def _headline(results: list) -> dict:
        """Aggregate flat headline metrics across scenarios for the UI cards."""
        if not results:
            return {"throughput_ops": 0, "lat_p50_ms": 0, "lat_p95_ms": 0,
                    "lat_p99_ms": 0, "error_rate_pct": 0, "total_ops": 0, "timeouts": 0}
        total_ops = sum(r.summary.get("ops_total", 0) for r in results)
        total_fail = sum(r.summary.get("ops_failed", 0) for r in results)
        # representative latency = max p95/p99 seen (worst-case). Throughput =
        # peak sustained window across all scenarios (steady-state, not the tail
        # window which may be near-empty as workers drain).
        p95 = max((r.summary.get("p95_ms") or 0) for r in results)
        p99 = max((r.summary.get("p99_ms") or 0) for r in results)
        p50 = max((r.summary.get("p50_ms") or 0) for r in results)
        all_tputs = [s.throughput_ops for r in results for s in r.samples]
        tput = max(all_tputs) if all_tputs else 0.0
        return {
            "throughput_ops": round(tput, 1), "lat_p50_ms": round(p50, 1),
            "lat_p95_ms": round(p95, 1), "lat_p99_ms": round(p99, 1),
            "error_rate_pct": round(total_fail / total_ops * 100, 3) if total_ops else 0.0,
            "total_ops": total_ops, "timeouts": 0,
        }

    def _capture_pg_metrics(self, conn, store: ResultsStore, run_id: str):
        """Resource metrics from Postgres itself (measurement_source=lakebase_pg)."""
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM pg_stat_activity")
                store.save_resource_metric(run_id, "pg_connections", cur.fetchone()[0], "count", "lakebase_pg")
                cur.execute("SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname LIKE 'retail_%'")
                store.save_resource_metric(run_id, "dataset_bytes", cur.fetchone()[0] or 0, "bytes", "lakebase_pg")
                cur.execute("SELECT sum(xact_commit), sum(xact_rollback) FROM pg_stat_database")
                cm, rb = cur.fetchone()
                store.save_resource_metric(run_id, "pg_xact_commit", cm or 0, "count", "lakebase_pg")
                store.save_resource_metric(run_id, "pg_xact_rollback", rb or 0, "count", "lakebase_pg")
        except Exception as exc:  # noqa: BLE001
            self.log("warning", f"pg metric capture failed: {exc}")


def runtime_info() -> dict:
    try:
        import psycopg
        drv = f"psycopg {psycopg.__version__}"
    except Exception:
        drv = "psycopg (unknown)"
    return {"driver_version": drv, "runtime_version": platform.python_version()}
