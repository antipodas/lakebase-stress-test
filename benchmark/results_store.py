"""Persistence for runs, scenarios, samples, metrics, errors (retail_results).

Also provides the run-lock manager (retail_admin.run_locks) that prevents two
destructive loads/benchmarks running at once, and the managed-resource audit.
"""
from __future__ import annotations

import json
import socket
import uuid
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc)


class ResultsStore:
    def __init__(self, conn) -> None:
        self.conn = conn

    # ---- run lifecycle ----
    def create_run(self, *, profile_id: str, config_version: str, mode: str,
                   launched_by: str, workspace: str, project: str, branch: str,
                   database: str, dataset_bytes: int | None, concurrency: int,
                   duration_target_s: int | None, seed: int,
                   artifact_version: str = "", driver_version: str = "",
                   runtime_version: str = "") -> str:
        run_id = f"run-{uuid.uuid4().hex[:16]}"
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO retail_results.test_runs
                   (run_id, profile_id, config_version, mode, started_at, launched_by,
                    workspace, project, branch, database, dataset_bytes, concurrency,
                    duration_target_s, random_seed, artifact_version, driver_version,
                    runtime_version, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'INCOMPLETE')""",
                (run_id, profile_id, config_version, mode, _now(), launched_by,
                 workspace, project, branch, database, dataset_bytes, concurrency,
                 duration_target_s, seed, artifact_version, driver_version, runtime_version))
        self.conn.commit()
        return run_id

    def finish_run(self, run_id: str, status: str, reason: str, summary: dict) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """UPDATE retail_results.test_runs
                     SET finished_at=%s, status=%s, status_reason=%s, summary=%s
                   WHERE run_id=%s""",
                (_now(), status, reason, json.dumps(summary), run_id))
        self.conn.commit()

    def delete_run(self, run_id: str) -> bool:
        """Delete a run and all its child rows.

        The child tables (scenarios, samples, operation metrics, errors,
        resource metrics, comparisons) all declare ``ON DELETE CASCADE`` on
        ``run_id``, so removing the ``test_runs`` row removes them too. The
        job spec and log lines we keep in ``retail_admin.demo_config`` have no
        FK, so we clean those up explicitly. Returns False if the run did not
        exist. Refuses to delete a run that still holds the benchmark lock.
        """
        with self.conn.cursor() as cur:
            lock = self.current_lock("benchmark")
            if lock and lock.get("run_id") == run_id:
                raise RuntimeError("run is still active (holds the benchmark lock)")
            cur.execute("DELETE FROM retail_results.test_runs WHERE run_id=%s", (run_id,))
            deleted = cur.rowcount
            # Orphaned control-plane rows for this run (no FK on demo_config).
            cur.execute("DELETE FROM retail_admin.demo_config WHERE key=%s OR key LIKE %s",
                        (f"job:{run_id}", f"log:{run_id}:%"))
        self.conn.commit()
        return deleted > 0

    def delete_all_runs(self, older_than_days: int | None = None) -> int:
        """Delete many runs at once. With ``older_than_days`` set, only runs that
        started before that cutoff are removed (retention purge); otherwise every
        run is removed. The active run (holding the benchmark lock) is always
        preserved. Child rows cascade; orphaned demo_config job:/log: rows are
        cleaned up too. Returns the number of runs deleted.
        """
        active = self.current_lock("benchmark")
        active_run_id = (active or {}).get("run_id")
        with self.conn.cursor() as cur:
            where = []
            params: list = []
            if older_than_days is not None:
                where.append("started_at < now() - (%s || ' days')::interval")
                params.append(older_than_days)
            if active_run_id:
                where.append("run_id <> %s")
                params.append(active_run_id)
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            cur.execute(f"SELECT run_id FROM retail_results.test_runs{clause}", params)
            run_ids = [r[0] for r in cur.fetchall()]
            if not run_ids:
                return 0
            cur.execute(f"DELETE FROM retail_results.test_runs{clause}", params)
            deleted = cur.rowcount
            # Clean the control-plane rows (no FK) for each deleted run.
            for rid in run_ids:
                cur.execute("DELETE FROM retail_admin.demo_config WHERE key=%s OR key LIKE %s",
                            (f"job:{rid}", f"log:{rid}:%"))
        self.conn.commit()
        return deleted

    def add_scenario(self, run_id: str, key: str, concurrency: int, config: dict) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO retail_results.test_scenarios
                   (run_id, scenario_key, started_at, concurrency, config)
                   VALUES (%s,%s,%s,%s,%s)
                   ON CONFLICT (run_id, scenario_key) DO NOTHING""",
                (run_id, key, _now(), concurrency, json.dumps(config)))
        self.conn.commit()

    def finish_scenario(self, run_id: str, key: str, status: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """UPDATE retail_results.test_scenarios SET finished_at=%s, status=%s
                   WHERE run_id=%s AND scenario_key=%s""", (_now(), status, run_id, key))
        self.conn.commit()

    def save_sample(self, run_id: str, s) -> None:
        lat = s.lat
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO retail_results.test_samples
                   (run_id, scenario_key, window_start, window_seconds,
                    concurrency_requested, concurrency_observed, ops_total, ops_ok,
                    ops_failed, retries, timeouts, throughput_ops, throughput_tps,
                    lat_avg_ms, lat_p50_ms, lat_p75_ms, lat_p90_ms, lat_p95_ms,
                    lat_p99_ms, lat_p999_ms, lat_min_ms, lat_max_ms, commits,
                    rollbacks, deadlocks, conns_open, conns_active, conns_failed,
                    measurement_source)
                   VALUES (%s,%s,to_timestamp(%s),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (run_id, s.scenario_key, s.window_start, s.window_seconds,
                 s.concurrency_requested, s.concurrency_observed, s.ops_total, s.ops_ok,
                 s.ops_failed, s.retries, s.timeouts, s.throughput_ops, s.throughput_tps,
                 lat["avg"], lat["p50"], lat["p75"], lat["p90"], lat["p95"],
                 lat["p99"], lat["p999"], lat["min"], lat["max"], s.commits,
                 s.rollbacks, s.deadlocks, s.conns_open, s.conns_active, s.conns_failed,
                 s.measurement_source))
        self.conn.commit()

    def save_operation_metrics(self, run_id: str, scenario_key: str, metrics: list[dict]) -> None:
        with self.conn.cursor() as cur:
            for m in metrics:
                cur.execute(
                    """INSERT INTO retail_results.test_operation_metrics
                       (run_id, scenario_key, operation, table_name, count,
                        lat_p50_ms, lat_p95_ms, lat_p99_ms, lat_avg_ms, rows_affected,
                        measurement_source)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (run_id, scenario_key, m["operation"], m["table"], m["count"],
                     m["lat_p50_ms"], m["lat_p95_ms"], m["lat_p99_ms"], m["lat_avg_ms"],
                     m["rows_affected"], m["measurement_source"]))
        self.conn.commit()

    def save_errors(self, run_id: str, scenario_key: str, errors: list[dict]) -> None:
        with self.conn.cursor() as cur:
            for e in errors:
                cur.execute(
                    """INSERT INTO retail_results.test_errors
                       (run_id, scenario_key, sqlstate, error_class, message_redacted, count)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (run_id, scenario_key, e.get("sqlstate"), e.get("error_class"),
                     e.get("error_class"), e["count"]))
        self.conn.commit()

    def save_resource_metric(self, run_id: str, name: str, value, unit: str, source: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO retail_results.test_resource_metrics
                   (run_id, metric_name, metric_value, unit, measurement_source)
                   VALUES (%s,%s,%s,%s,%s)""", (run_id, name, value, unit, source))
        self.conn.commit()

    # ---- queries for the API ----
    def list_runs(self, limit: int = 100) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                """SELECT run_id, profile_id, mode, started_at, finished_at, status,
                          status_reason, concurrency, dataset_bytes, summary
                     FROM retail_results.test_runs ORDER BY started_at DESC LIMIT %s""", (limit,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def get_run(self, run_id: str) -> dict | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM retail_results.test_runs WHERE run_id=%s", (run_id,))
            row = cur.fetchone()
            if not row:
                return None
            cols = [d[0] for d in cur.description]
            run = dict(zip(cols, row))
            cur.execute("SELECT * FROM retail_results.test_scenarios WHERE run_id=%s ORDER BY started_at", (run_id,))
            scols = [d[0] for d in cur.description]
            run["scenarios"] = [dict(zip(scols, r)) for r in cur.fetchall()]
        return run

    def get_samples(self, run_id: str) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                """SELECT scenario_key, extract(epoch from window_start) AS window_start,
                          window_seconds, concurrency_observed, throughput_ops, throughput_tps,
                          lat_p50_ms, lat_p95_ms, lat_p99_ms, ops_failed, timeouts,
                          conns_active, commits, rollbacks, measurement_source
                     FROM retail_results.test_samples WHERE run_id=%s ORDER BY window_start""", (run_id,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def get_errors(self, run_id: str) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                """SELECT sqlstate, error_class, message_redacted, sum(count) AS count
                     FROM retail_results.test_errors WHERE run_id=%s
                    GROUP BY 1,2,3 ORDER BY count DESC""", (run_id,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # ---- locks (double-run protection) ----
    def acquire_lock(self, name: str, holder: str, run_id: str, ttl_seconds: int = 7200) -> bool:
        # Single atomic statement: insert the lock, or take it over ONLY if the
        # existing one is expired (ON CONFLICT ... WHERE). This closes the race
        # where a separate DELETE-then-INSERT let two callers both clear an
        # expired lock. rowcount tells us whether we hold it.
        with self.conn.cursor() as cur:
            try:
                cur.execute(
                    """INSERT INTO retail_admin.run_locks (lock_name, holder, run_id, expires_at)
                       VALUES (%s,%s,%s, now() + (%s || ' seconds')::interval)
                       ON CONFLICT (lock_name) DO UPDATE
                         SET holder=EXCLUDED.holder, run_id=EXCLUDED.run_id,
                             acquired_at=now(), expires_at=EXCLUDED.expires_at
                       WHERE retail_admin.run_locks.expires_at < now()""",
                    (name, holder, run_id, ttl_seconds))
                acquired = cur.rowcount > 0
                self.conn.commit()
                return acquired
            except Exception:
                self.conn.rollback()
                return False

    def release_lock(self, name: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM retail_admin.run_locks WHERE lock_name=%s", (name,))
        self.conn.commit()

    def current_lock(self, name: str) -> dict | None:
        with self.conn.cursor() as cur:
            # An expired lock is not "current", a crashed worker must not block
            # relaunching forever. Reap it here so callers see a free slot.
            cur.execute("DELETE FROM retail_admin.run_locks WHERE lock_name=%s AND expires_at < now()", (name,))
            self.conn.commit()
            cur.execute("SELECT lock_name, holder, run_id, acquired_at, expires_at "
                        "FROM retail_admin.run_locks WHERE lock_name=%s", (name,))
            row = cur.fetchone()
            if not row:
                return None
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))

    def approx_bounds(self) -> dict:
        """Approximate row counts per entity for the key picker (pg_stat)."""
        mapping = {
            "products": "retail_core.products", "customers": "retail_core.customers",
            "product_variants": "retail_core.product_variants", "stores": "retail_core.stores",
            "orders": "retail_ops.orders", "inventory": "retail_ops.inventory",
        }
        out = {}
        with self.conn.cursor() as cur:
            for entity, tbl in mapping.items():
                schema, name = tbl.split(".")
                cur.execute("SELECT COALESCE(n_live_tup,1) FROM pg_stat_user_tables "
                            "WHERE schemaname=%s AND relname=%s", (schema, name))
                r = cur.fetchone()
                out[entity] = max(1, int(r[0]) if r else 1)
        return out
