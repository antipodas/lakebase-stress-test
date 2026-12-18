"""Async worker, executes long-running generation and benchmark jobs OUTSIDE
the HTTP process (requirement: the app must not run 500 GiB loads in-request).

Design: jobs are rows in ``retail_admin.load_registry`` (loads) and
``retail_results.test_runs`` (benchmarks). The backend enqueues a job by writing
a job spec into ``retail_admin.demo_config`` under key ``job:<id>`` and the
worker claims and runs it. Cancellation is a flag in the same row.

The worker can run:
  - standalone loop:  python -m app.backend.worker --loop
  - one-shot:         python -m app.backend.worker --job <job_id>

On Databricks this is deployed as a Job (see resources/jobs.yaml); the app
triggers the Job via the SDK instead of relying on a resident loop.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

# When run as a Databricks Job (spark_python_task = app/backend/worker.py), the
# repo root is not on sys.path. Add it so `stresslab`/`generator`/`benchmark`
# import cleanly both locally and on the Job. Serverless runs the file via
# exec() where `__file__` is undefined, so fall back to searching cwd upward for
# the repo markers.
def _find_repo_root() -> str:
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        return os.path.dirname(os.path.dirname(here))
    except NameError:
        pass
    cur = os.getcwd()
    for _ in range(8):
        if os.path.isdir(os.path.join(cur, "stresslab")) and os.path.isdir(os.path.join(cur, "config")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.getcwd()

_REPO_ROOT = _find_repo_root()
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from stresslab.config import Config, RunMode, load_config
from stresslab.db import connect
from generator.generator import Generator
from generator.size_calibrator import Calibrator, dataset_size
from benchmark.results_store import ResultsStore
from benchmark.runner import BenchmarkRunner, runtime_info
from benchmark.profiles import builtin_profiles, WorkloadProfile


def _log(conn, job_id, level, message, scenario=""):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO retail_admin.demo_config (key, value) VALUES (%s,%s) "
            "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
            (f"log:{job_id}:{time.time()}",
             json.dumps({"ts": time.time(), "level": level, "scenario": scenario, "message": message[:500]})))
    conn.commit()


def _job_cancelled(conn, job_id) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM retail_admin.demo_config WHERE key=%s", (f"job:{job_id}",))
        row = cur.fetchone()
    return bool(row and row[0].get("cancel"))


def run_generation_job(cfg: Config, job_id: str, launched_by: str,
                       parallel: bool = False) -> dict:
    conn = connect(cfg)
    store = ResultsStore(conn)
    # Double-run protection: only one generation at a time.
    if not store.acquire_lock("generation", launched_by, job_id):
        conn.close()
        return {"status": "rejected", "reason": "another generation is running"}
    try:
        if parallel:
            from generator.parallel import ParallelGenerator
            gen = ParallelGenerator(cfg, conn)
            _log(conn, job_id, "info",
                 f"generation start (PARALLEL, {gen.workers} workers): "
                 f"target={cfg.target_bytes} bytes, seed={cfg.master_seed}")
        else:
            gen = Generator(cfg, conn)
            _log(conn, job_id, "info", f"generation start: target={cfg.target_bytes} bytes, seed={cfg.master_seed}")

        def progress(p):
            _log(conn, job_id, "info",
                 f"{p.table} batch {p.batch} rows={p.rows_written} "
                 f"observed={p.total_bytes_observed/1024**3:.2f}GiB tol={p.within_tolerance}")

        report = gen.run(load_id=job_id, launched_by=launched_by,
                         cancel=lambda: _job_cancelled(conn, job_id),
                         progress_cb=progress)
        _log(conn, job_id, "info", f"generation done: {json.dumps(report)}")
        return {"status": "done", "report": report}
    except Exception as exc:  # noqa: BLE001
        _log(conn, job_id, "error", f"generation failed: {exc}\n{traceback.format_exc()[:800]}")
        return {"status": "failed", "reason": str(exc)[:400]}
    finally:
        store.release_lock("generation")
        conn.close()


def run_benchmark_job(cfg: Config, run_id: str, scenario_keys: list[str],
                      profile_override: dict | None, launched_by: str) -> dict:
    print(f"[worker] benchmark job start run_id={run_id} scenarios={scenario_keys}", flush=True)
    conn = connect(cfg)
    store = ResultsStore(conn)
    # Immediate, visible feedback so the UI shows real progress from t=0 instead
    # of a silent gap during serverless cold-start + pool warm-up.
    _log(conn, run_id, "info", f"worker started · {len(scenario_keys)} scenario(s) queued")
    # Lock TTL must outlast the whole run: duration_s runs PER scenario, so the
    # ceiling is duration_s × scenario_count (+ generous slack). Otherwise a long
    # live-monitored run would outlive its own lock and be reaped as "expired".
    per_scenario = int((profile_override or {}).get("duration_s") or 120)
    n_scenarios = max(1, len(scenario_keys))
    lock_ttl = per_scenario * n_scenarios + 900
    if not store.acquire_lock("benchmark", launched_by, run_id, ttl_seconds=lock_ttl):
        _log(conn, run_id, "error", "another benchmark is already running, aborting")
        store.finish_run(run_id, "FAILED", "another benchmark is running", {})
        conn.close()
        return {"status": "rejected", "reason": "another benchmark is running"}
    import threading
    # psycopg connections are NOT thread-safe. The engine runs many worker
    # threads that log through `conn`, and the cancel-watcher polls the DB, all
    # concurrently. Sharing one connection corrupts the wire protocol (observed
    # as "Exception in thread watch" and intermittent hangs). So: guard the
    # shared logging connection with a lock, and give the watcher its OWN
    # connection.
    log_lock = threading.Lock()
    def _safe_log(level, message):
        try:
            with log_lock:
                _log(conn, run_id, level, message)
        except Exception:
            pass
    try:
        _safe_log("info", "lock acquired · preparing workload engine")
        prof = WorkloadProfile(**profile_override) if profile_override else None
        runner = BenchmarkRunner(cfg, log_sink=_safe_log)
        stop_watch = threading.Event()
        def watch():
            wconn = None
            try:
                wconn = connect(cfg)
                while not stop_watch.is_set():
                    time.sleep(2)
                    try:
                        if _job_cancelled(wconn, run_id):
                            runner.cancel(); break
                    except Exception:
                        # The watcher's connection died, reconnect so a cancel
                        # request is still honoured (silently ignoring would make
                        # Cancel stop working mid-run).
                        try:
                            if wconn is not None:
                                wconn.close()
                        except Exception:
                            pass
                        try:
                            wconn = connect(cfg)
                        except Exception:
                            pass
            finally:
                if wconn is not None:
                    try: wconn.close()
                    except Exception: pass
        threading.Thread(target=watch, daemon=True).start()
        try:
            result = runner.run(run_id, scenario_keys, profile_override=prof, launched_by=launched_by)
        finally:
            stop_watch.set()
        return result
    except Exception as exc:  # noqa: BLE001
        _safe_log("error", f"benchmark failed: {exc}")
        try:
            store.finish_run(run_id, "FAILED", str(exc)[:400], {})
        except Exception:
            pass
        return {"status": "failed", "reason": str(exc)[:400]}
    finally:
        # Release the benchmark lock, reconnecting once if the primary connection
        # died, otherwise a crashed run would hold the lock until its TTL and
        # block new runs. (current_lock() also reaps expired locks as a backstop.)
        try:
            store.release_lock("benchmark")
        except Exception:
            try:
                c2 = connect(cfg)
                ResultsStore(c2).release_lock("benchmark")
                c2.close()
            except Exception:
                pass  # TTL expiry + current_lock() reaping will clear it
        try:
            conn.close()
        except Exception:
            pass


def claim_and_run(job_id: str, mode: str):
    """Entry point for a one-shot job (as launched by a Databricks Job)."""
    cfg = load_config(RunMode(mode) if mode in [m.value for m in RunMode] else RunMode.SMOKE)
    conn = connect(cfg)
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM retail_admin.demo_config WHERE key=%s", (f"job:{job_id}",))
        row = cur.fetchone()
    conn.close()
    if not row:
        print(f"job {job_id} not found"); return
    spec = row[0]
    launched_by = spec.get("launched_by", "worker")
    if spec["type"] == "generation":
        # spec may request the parallel loader (opt-in) for large datasets.
        print(run_generation_job(cfg, job_id, launched_by,
                                 parallel=bool(spec.get("parallel", False))))
    else:
        print(run_benchmark_job(cfg, spec["run_id"], spec["scenario_keys"],
                                spec.get("profile_override"), launched_by))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", help="run a single job id and exit")
    ap.add_argument("--mode", default="smoke_test")
    ap.add_argument("--loop", action="store_true", help="poll for jobs continuously")
    args = ap.parse_args()
    if args.job:
        claim_and_run(args.job, args.mode)
    elif args.loop:
        print("worker loop mode, polling demo_config for pending jobs")
        # left intentionally simple: on Databricks use Jobs; local dev can poll.
        cfg = load_config(RunMode(args.mode))
        while True:
            conn = connect(cfg)
            with conn.cursor() as cur:
                cur.execute("SELECT key, value FROM retail_admin.demo_config "
                            "WHERE key LIKE 'job:%%' AND (value->>'status') = 'pending' LIMIT 1")
                row = cur.fetchone()
            conn.close()
            if row:
                job_id = row[0].split(":", 1)[1]
                claim_and_run(job_id, row[1].get("mode", args.mode))
            time.sleep(3)


if __name__ == "__main__":
    main()
