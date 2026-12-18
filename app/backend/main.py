"""FastAPI control plane for Retail Performance Lab.

The HTTP process NEVER runs long loads/benchmarks. It:
  - validates config and returns dry-run plans
  - enqueues generation/benchmark jobs (writes a job spec; a Databricks Job or
    worker process executes them)
  - serves schema/dataset/results/metrics for the UI to poll
  - enforces double-run locks and the full-test confirmation phrase

Auth: on Databricks Apps the identity is provided by the platform; the launcher
identity is read from the X-Forwarded headers when present, else the CLI user.
"""
from __future__ import annotations

import json
import os
import time
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from stresslab.config import RunMode, load_config
from stresslab.db import connect
from benchmark.profiles import builtin_profiles, WorkloadProfile
from benchmark.results_store import ResultsStore
from benchmark.runner import SCENARIO_PLAN, runtime_info

app = FastAPI(title="Retail Performance Lab API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Config is loaded per-request-mode; default identity for read endpoints.
_BASE_CFG = load_config(RunMode.DRY_RUN)


def _identity(request: Request) -> str:
    return (request.headers.get("x-forwarded-email")
            or request.headers.get("x-forwarded-user")
            or os.environ.get("STRESSLAB_USER", "app-user"))


def _conn(mode: str = "dry_run"):
    return connect(load_config(_norm_mode(mode)))


# Frontend uses short mode names; internal RunMode uses *_test. Map both ways.
_MODE_ALIASES = {
    "smoke": RunMode.SMOKE, "smoke_test": RunMode.SMOKE,
    "validation": RunMode.VALIDATION, "validation_test": RunMode.VALIDATION,
    "full": RunMode.FULL, "full_test": RunMode.FULL,
    "dry_run": RunMode.DRY_RUN, "custom": RunMode.SMOKE,
}


def _norm_mode(mode: str) -> RunMode:
    return _MODE_ALIASES.get(mode, RunMode.SMOKE)


# ---------------------------------------------------------------- models -----
class RunConfig(BaseModel):
    concurrency: int = 10
    duration_s: int | None = 60
    operations: int | None = None
    batch_size: int = 1
    pool_size: int = 20
    hot_key_pct: float = 0.0
    key_distribution: str = "uniform"
    rw_mix: dict = {}
    timeout_ms: int = 30000
    retries: int = 2
    trace_level: str = "aggregate"
    target_branch: str | None = None
    success_criteria: dict = {}


class RunRequest(BaseModel):
    mode: str = "smoke_test"
    profile_id: str = "baseline"
    scenario_keys: list[str] | None = None
    config: RunConfig | None = None
    confirmation_phrase: str | None = None


# -------------------------------------------------------------- version -----
# The deployed frontend's bundle hash (from build/assets/index-*.js). The UI
# polls this and hard-reloads itself if its own baked-in hash differs, so a
# redeploy never leaves a stale cached bundle running in the browser.
def _bundle_hash() -> str:
    try:
        for cand in ("build", "dist"):
            adir = os.path.join(os.path.dirname(__file__), "..", "frontend", cand, "assets")
            if os.path.isdir(adir):
                for f in os.listdir(adir):
                    if f.startswith("index-") and f.endswith(".js"):
                        return f
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


_BUNDLE_HASH = _bundle_hash()


@app.get("/api/version")
def version():
    return {"bundle": _BUNDLE_HASH}


_CAPACITY_CU = {"CU_1": 1, "CU_2": 2, "CU_4": 4, "CU_8": 8}


def _instance_capacity(cfg) -> dict:
    """Read the Lakebase endpoint's AUTOSCALING capacity from the Databricks API
    (measurement_source=databricks_api). This instance autoscales, so we report
    the min/max CU range and the current state. Returns e.g.
    {"min_cu": 4, "max_cu": 8, "state": "ACTIVE", "tier": "autoscaling", ...}.
    Best-effort: on any failure returns a not_available marker rather than raising.
    """
    lb = cfg.lakebase
    try:
        from databricks.sdk import WorkspaceClient
        in_app = bool(os.environ.get("DATABRICKS_CLIENT_ID") or os.environ.get("LAKEBASE_HOST"))
        w = WorkspaceClient() if in_app else WorkspaceClient(profile=cfg.profile)
        if lb.get("tier") == "autoscaling":
            ep = (f"projects/{lb['project_id']}/branches/{lb['branch_id']}"
                  f"/endpoints/{lb.get('primary_endpoint_id', 'primary')}")
            resp = w.api_client.do("GET", f"/api/2.0/postgres/{ep}")
            st = (resp or {}).get("status", {}) or {}
            return {"tier": "autoscaling",
                    "min_cu": st.get("autoscaling_limit_min_cu"),
                    "max_cu": st.get("autoscaling_limit_max_cu"),
                    "state": st.get("current_state"),
                    "source": "databricks_api"}
        # Provisioned fallback (fixed capacity).
        inst = lb.get("instance_name")
        resp = w.api_client.do("GET", f"/api/2.0/database/instances/{inst}")
        cap = resp.get("capacity")
        return {"tier": "provisioned", "capacity": cap, "cu": _CAPACITY_CU.get(cap),
                "state": resp.get("state"), "source": "databricks_api"}
    except Exception as exc:  # noqa: BLE001
        return {"tier": lb.get("tier"), "state": None,
                "source": "not_available", "error": str(exc)[:120]}


# ---------------------------------------------------------------- health -----
@app.get("/api/health")
def health(request: Request):
    cfg = _BASE_CFG
    out = {
        "status": "unknown", "app_name": cfg.get("meta", "app_name"),
        "lakebase_state": "unknown",
        "workspace": cfg.profile, "project": cfg.project_id,
        "branch": cfg.branch_id, "database": cfg.database,
        "region": cfg.region, "cloud": cfg.cloud,
        "pg_version": cfg.lakebase.get("pg_version", 16),
        "autoscaling_cu": {"min": cfg.lakebase["autoscaling_min_cu"],
                           "max": cfg.lakebase["autoscaling_max_cu"], "current": 0},
        # This Lakebase instance is the PROVISIONED tier (fixed capacity, CU_1),
        # not Autoscaling, so there is no min/max CU range, just a fixed size.
        # Report the real capacity from the Databricks API so the UI shows it
        # instead of a blank ", CU".
        "capacity": _instance_capacity(cfg),
        "tier": "provisioned",
        "dataset_bytes": 0,
        "dataset_target_bytes": load_config(RunMode.FULL).target_bytes,
        "last_run": None, "workers": [],
    }
    try:
        conn = connect(cfg)
        store = ResultsStore(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname LIKE 'retail_%'")
            out["dataset_bytes"] = int(cur.fetchone()[0] or 0)
            cur.execute("SELECT count(*) FROM pg_stat_activity WHERE state='active'")
            active = int(cur.fetchone()[0] or 0)
        runs = store.list_runs(1)
        out["last_run"] = runs[0] if runs else None
        # Represent the two logical workers (generation, benchmark) as an array.
        gen_lock = store.current_lock("generation")
        bench_lock = store.current_lock("benchmark")
        out["workers"] = [
            {"worker_id": "generation", "state": "healthy" if gen_lock else "idle",
             "connections": active if gen_lock else 0, "last_heartbeat": "",
             "inflight_ops": 0},
            {"worker_id": "benchmark", "state": "healthy" if bench_lock else "idle",
             "connections": active if bench_lock else 0, "last_heartbeat": "",
             "inflight_ops": 0},
        ]
        out["lakebase_state"] = "generating" if gen_lock else ("scaling" if bench_lock else "ready")
        out["status"] = "healthy"
        conn.close()
    except Exception as exc:  # noqa: BLE001
        out["status"] = "degraded"
        out["lakebase_state"] = "error"
        out["error"] = str(exc)[:200]
        # Surface the connection error to the app logs (visible via `apps logs`)
        # so a broken Lakebase connection is diagnosable without the JSON body.
        try:
            import traceback as _tb
            print(f"[health] lakebase connect FAILED: {str(exc)[:300]}", flush=True)
            print(_tb.format_exc()[:600], flush=True)
        except Exception:
            pass
    return out


# ---------------------------------------------------------------- schema -----
@app.get("/api/schema")
def schema():
    try:
        conn = connect(_BASE_CFG)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"cannot connect: {exc}")
    schemas = [
        {"name": "retail_core", "description": "Master/dimensional entities"},
        {"name": "retail_ops", "description": "Operational + inventory"},
        {"name": "retail_bench", "description": "Benchmark payloads, hot keys, profiles"},
        {"name": "retail_results", "description": "Runs, samples, metrics, errors"},
        {"name": "retail_admin", "description": "Config, checkpoints, locks, control"},
    ]
    with conn.cursor() as cur:
        cur.execute("""
            SELECT n.nspname, c.relname,
                   pg_table_size(c.oid), pg_indexes_size(c.oid), pg_total_relation_size(c.oid),
                   COALESCE(s.n_live_tup,0),
                   obj_description(c.oid),
                   (SELECT string_agg(a.attname, ',') FROM pg_index i
                      JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum = ANY(i.indkey)
                     WHERE i.indrelid=c.oid AND i.indisprimary) AS pk
              FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              LEFT JOIN pg_stat_user_tables s ON s.schemaname=n.nspname AND s.relname=c.relname
             WHERE n.nspname LIKE 'retail_%%' AND c.relkind='r'
             ORDER BY n.nspname, c.relname""")
        # which op kinds exercise each table (for the "tested by" column)
        tested = {
            "products": ["select"], "product_variants": ["select"],
            "inventory": ["select", "update"], "orders": ["select", "insert", "update"],
            "order_items": ["select", "insert"], "payments": ["insert"],
            "customer_events": ["insert", "delete"], "customers": ["select", "update"],
            "promotions": ["select"], "benchmark_hot_keys": ["select", "update"],
        }
        tables = []
        for r in cur.fetchall():
            pk_cols = (r[7].split(",") if r[7] else [])
            tables.append({
                "schema": r[0], "name": r[1], "table_bytes": int(r[2]),
                "index_bytes": int(r[3]), "total_bytes": int(r[4]), "rows": int(r[5]),
                "description": r[6] or "", "pk": pk_cols,
                "is_functional": r[0] in ("retail_core", "retail_ops"),
                "is_calibration": (r[0] == "retail_bench" and r[1] == "benchmark_payloads"),
                "tested_by": tested.get(r[1], []),
                "ddl": "",  # filled below
                "measurement_source": "lakebase_pg",
            })
        # FKs, shaped as {column, references_table, references_column}
        cur.execute("""
            SELECT con.conrelid::regclass::text AS from_tbl,
                   con.confrelid::regclass::text AS to_tbl,
                   (SELECT a.attname FROM pg_attribute a WHERE a.attrelid=con.conrelid AND a.attnum=con.conkey[1]) AS col,
                   (SELECT a.attname FROM pg_attribute a WHERE a.attrelid=con.confrelid AND a.attnum=con.confkey[1]) AS refcol
              FROM pg_constraint con WHERE con.contype='f'
               AND con.connamespace IN (SELECT oid FROM pg_namespace WHERE nspname LIKE 'retail_%%')""")
        fk_rows = [{"from": r[0], "col": r[2], "references_table": r[1],
                    "references_column": r[3]} for r in cur.fetchall()]
        # dataset summary (frontend expects seed + time_window under `dataset`)
        from generator.size_calibrator import dataset_size
        ds = dataset_size(conn)
        ds["target_bytes"] = load_config(RunMode.FULL).target_bytes
        ds["seed"] = _BASE_CFG.master_seed
        ds["time_window"] = _BASE_CFG.dataset["time_window"]
        ds["created_at"] = ""
        with conn.cursor() as c2:
            c2.execute("SELECT value FROM retail_admin.demo_config WHERE key='dataset_meta'")
            m = c2.fetchone()
        if m:
            ds.update(m[0])
        # Reconstruct a CREATE TABLE per table (columns + types) for the detail
        # drawer in Schema & Dataset. Kept simple (columns + nullability).
        cur2 = conn.cursor()
        cur2.execute("""
            SELECT table_schema, table_name, column_name, data_type, is_nullable,
                   character_maximum_length, numeric_precision, numeric_scale
              FROM information_schema.columns
             WHERE table_schema LIKE 'retail_%%'
             ORDER BY table_schema, table_name, ordinal_position""")
        ddl_cols: dict = {}
        for r in cur2.fetchall():
            key = (r[0], r[1])
            typ = r[3]
            if r[3] in ("character varying", "character") and r[5]:
                typ = f"{r[3]}({r[5]})"
            elif r[3] == "numeric" and r[6]:
                typ = f"numeric({r[6]},{r[7] or 0})"
            nn = "" if r[4] == "YES" else " NOT NULL"
            ddl_cols.setdefault(key, []).append(f"    {r[2]} {typ}{nn}")
        cur2.close()
    conn.close()
    for t in tables:
        qualified_suffix = f".{t['name']}"
        t["fks"] = [{"column": f["col"], "references_table": f["references_table"],
                     "references_column": f["references_column"]}
                    for f in fk_rows if f["from"].endswith(qualified_suffix) or f["from"] == t["name"]]
        cols = ddl_cols.get((t["schema"], t["name"]), [])
        pk = f",\n    PRIMARY KEY ({', '.join(t['pk'])})" if t.get("pk") else ""
        t["ddl"] = (f"CREATE TABLE {t['schema']}.{t['name']} (\n"
                    + ",\n".join(cols) + pk + "\n);") if cols else ""
    return {"schemas": schemas, "tables": tables, "dataset": ds}


def _rw_mix_from(op_mix: dict) -> dict:
    """Derive a read/write split (percent) from an operation mix for the UI."""
    read_ops = ("point_read", "range_read", "stock_lookup", "active_promos",
                "join_order_items", "range_time", "small_agg", "read_hot",
                "select", "maintenance")
    r = sum(w for op, w in op_mix.items() if op in read_ops)
    total = sum(op_mix.values()) or 1.0
    read_pct = round(r / total * 100)
    return {"read": read_pct, "write": 100 - read_pct}


@app.get("/api/profiles")
def profiles():
    """Profiles shaped for the UI: {profile_id, version, description, definition{…}}."""
    out = []
    for p in builtin_profiles().values():
        out.append({
            "profile_id": p.profile_id,
            "version": p.version,
            "description": p.description,
            "definition": {
                "rw_mix": _rw_mix_from(p.op_mix),
                "op_mix": p.op_mix,
                "operations": list(p.op_mix.keys()),
                "concurrency": p.concurrency,
                "duration_s": p.duration_s,
                "pool_size": p.pool_size,
                "hot_key_pct": round(p.hot_key_pct * 100),
                "key_distribution": p.key_distribution,
                "success_criteria": p.success_criteria,
            },
        })
    return out


@app.get("/api/queries")
def queries():
    conn = connect(_BASE_CFG)
    with conn.cursor() as cur:
        cur.execute("SELECT query_key, query_type, table_name, is_oltp, logical_sql, description "
                    "FROM retail_results.test_query_catalog ORDER BY is_oltp DESC, query_key")
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    conn.close()
    return rows


# --------------------------------------------------------------- runs --------
@app.post("/api/runs/dry_run")
def dry_run(req: RunRequest):
    """Validate config and return an execution plan. Creates nothing."""
    cfg = load_config(_norm_mode(req.mode))
    profs = builtin_profiles()
    profile = profs.get(req.profile_id, profs["baseline"])
    conc = req.config.concurrency if req.config else profile.concurrency
    dur = req.config.duration_s if req.config else profile.duration_s
    est_ops = int(conc * (dur or 60) * 50)  # rough 50 ops/s/worker estimate (client estimate)
    warnings = []
    if conc > cfg.benchmark["max_pool_size"]:
        warnings.append(f"concurrency {conc} exceeds max_pool_size {cfg.benchmark['max_pool_size']}; will be capped")
    if conc > 250:
        warnings.append("Concurrency above 250 approaches the detected connection quota.")
    if req.mode in ("full", "full_test"):
        warnings.append("Full test targets ~500 GiB and may run for multiple hours at significant cost.")
    branch = (req.config.target_branch if req.config and req.config.target_branch else cfg.branch_id)
    return {"plan": {
        "mode": req.mode, "profile_id": req.profile_id, "concurrency": conc,
        "estimated_ops": est_ops, "estimated_duration_s": dur,
        "target_bytes": cfg.target_bytes,
        "resources": [f"branch: {branch}", "primary endpoint (read-write)",
                      f"db {cfg.database}"],
        "warnings": warnings,
        "measurement_source": "configured",
    }}


@app.post("/api/runs")
def create_run(req: RunRequest, request: Request):
    """Enqueue a benchmark run. Does NOT execute in-process."""
    if req.mode in ("full", "full_test"):
        want = load_config(RunMode.FULL).get("modes", "full_test", "confirmation_phrase")
        if req.confirmation_phrase != want:
            raise HTTPException(400, f"full_test requires confirmation_phrase == '{want}'")
    cfg = load_config(_norm_mode(req.mode))
    conn = connect(cfg)
    store = ResultsStore(conn)
    # double-run protection
    if store.current_lock("benchmark"):
        conn.close()
        raise HTTPException(409, "a benchmark is already running")

    scenario_keys = req.scenario_keys or (["A_baseline"] if req.mode in ("smoke", "smoke_test")
                                          else list(SCENARIO_PLAN.keys()))
    rt = runtime_info()
    with conn.cursor() as cur:
        cur.execute("SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname LIKE 'retail_%'")
        ds_bytes = int(cur.fetchone()[0] or 0)
    profile = builtin_profiles().get(req.profile_id)
    override = None
    if req.config and profile:
        override = {**profile.to_dict(),
                    "concurrency": req.config.concurrency, "duration_s": req.config.duration_s,
                    "operations": req.config.operations, "pool_size": req.config.pool_size,
                    "hot_key_pct": req.config.hot_key_pct, "key_distribution": req.config.key_distribution,
                    "timeout_ms": req.config.timeout_ms, "retries": req.config.retries,
                    "trace_level": req.config.trace_level,
                    "success_criteria": req.config.success_criteria or profile.success_criteria}
    run_id = store.create_run(
        profile_id=req.profile_id, config_version=cfg.get("meta", "config_version"),
        mode=req.mode, launched_by=_identity(request), workspace=cfg.profile,
        project=cfg.project_id, branch=cfg.branch_id, database=cfg.database,
        dataset_bytes=ds_bytes, concurrency=(req.config.concurrency if req.config else 1),
        duration_target_s=(req.config.duration_s if req.config else None),
        seed=cfg.master_seed, **rt)
    # enqueue job spec (worker / Databricks Job picks it up)
    spec = {"type": "benchmark", "run_id": run_id, "mode": req.mode,
            "scenario_keys": scenario_keys, "profile_override": override,
            "launched_by": _identity(request), "status": "pending", "cancel": False}
    with conn.cursor() as cur:
        cur.execute("INSERT INTO retail_admin.demo_config (key, value) VALUES (%s,%s) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                    (f"job:{run_id}", json.dumps(spec)))
    conn.commit()
    conn.close()
    _maybe_dispatch(cfg, run_id, spec)
    return {"run_id": run_id, "status": "enqueued", "scenario_keys": scenario_keys}


def _worker_job_id(cfg, in_app: bool) -> str | None:
    """The worker Job id: STRESSLAB_WORKER_JOB_ID if set, else the Job named
    STRESSLAB_WORKER_JOB_NAME (default lakebase-stress-test-worker), looked up in the workspace."""
    jid = os.environ.get("STRESSLAB_WORKER_JOB_ID")
    if jid:
        return jid
    name = os.environ.get("STRESSLAB_WORKER_JOB_NAME", "lakebase-stress-test-worker")
    try:
        from databricks.sdk import WorkspaceClient
        w = WorkspaceClient() if in_app else WorkspaceClient(profile=cfg.profile)
        for job in w.jobs.list(name=name):
            # dev-mode bundles prefix job names with "[dev <user>] "
            if (getattr(job.settings, "name", None) or "").endswith(name):
                return str(job.job_id)
    except Exception:  # noqa: BLE001
        return None
    return None


def _maybe_dispatch(cfg, job_id, spec):
    """Trigger the async worker Job (never runs the workload in the HTTP process).

    In the App: triggers the Databricks Job via the SDK using the SP's env creds.
    Locally (no Job configured): detached subprocess for dev convenience.
    Dispatch errors are recorded to the run log so failures are visible, not silent.
    """
    mode = spec.get("mode", "smoke_test")
    in_app = bool(os.environ.get("DATABRICKS_CLIENT_ID") or os.environ.get("LAKEBASE_HOST"))
    job_ref = _worker_job_id(cfg, in_app)
    if job_ref:
        try:
            from databricks.sdk import WorkspaceClient
            w = WorkspaceClient() if in_app else WorkspaceClient(profile=cfg.profile)
            # The Job declares job-level parameters (job_id, mode) that the task
            # template expands into its positional args, pass them as job_parameters.
            w.jobs.run_now(job_id=int(job_ref),
                           job_parameters={"job_id": job_id, "mode": mode})
            return
        except Exception as exc:  # noqa: BLE001, record, don't silently swallow
            try:
                conn = connect(cfg)
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO retail_admin.demo_config (key,value) VALUES (%s,%s) "
                        "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                        (f"log:{job_id}:{time.time()}",
                         json.dumps({"ts": time.time(), "level": "error", "scenario": "",
                                     "message": f"job dispatch failed: {str(exc)[:300]}"})))
                conn.commit(); conn.close()
            except Exception:
                pass
            # In the App we must NOT run the workload inline, leave it queued and
            # surface the error. Only fall back to a subprocess for local dev.
            if in_app:
                return
    if in_app:
        return
    import subprocess, sys
    subprocess.Popen([sys.executable, "-m", "app.backend.worker",
                      "--job", job_id, "--mode", mode],
                     cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))))


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str):
    conn = connect(_BASE_CFG)
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM retail_admin.demo_config WHERE key=%s", (f"job:{run_id}",))
        row = cur.fetchone()
        if row:
            spec = row[0]; spec["cancel"] = True
            cur.execute("UPDATE retail_admin.demo_config SET value=%s, updated_at=now() WHERE key=%s",
                        (json.dumps(spec), f"job:{run_id}"))
    conn.commit()
    conn.close()
    return {"status": "cancelling", "run_id": run_id}


@app.delete("/api/runs")
def delete_all_runs(older_than_days: int | None = None):
    """Bulk-delete runs. Without a query param, deletes ALL runs. With
    ?older_than_days=N, deletes only runs older than N days (retention purge).
    The currently-active run (if any) is always preserved. Returns the count.
    """
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    try:
        deleted = store.delete_all_runs(older_than_days)
    finally:
        if not conn.closed:
            conn.close()
    return {"status": "deleted", "deleted": deleted,
            "scope": f"older_than_{older_than_days}d" if older_than_days else "all"}


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: str):
    """Delete a past run and all its persisted results.

    Cascades to scenarios/samples/metrics/errors (FK ON DELETE CASCADE) and
    removes the run's job spec + log lines from retail_admin.demo_config.
    Refuses (409) if the run is still active (holds the benchmark lock).
    """
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    try:
        deleted = store.delete_run(run_id)
    except RuntimeError as exc:
        conn.close()
        raise HTTPException(409, str(exc))
    finally:
        if not conn.closed:
            conn.close()
    if not deleted:
        raise HTTPException(404, "run not found")
    return {"status": "deleted", "run_id": run_id}


@app.post("/api/locks/{name}/clear")
def clear_lock(name: str):
    """Clear a stuck run lock (e.g. after a worker died mid-run) so a new run
    can be launched. Only 'benchmark' and 'generation' are valid lock names."""
    if name not in ("benchmark", "generation"):
        raise HTTPException(400, "unknown lock name")
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    lock = store.current_lock(name)
    store.release_lock(name); conn.close()
    return {"status": "cleared", "lock": name, "was_held_by": (lock or {}).get("run_id")}


@app.get("/api/runs")
def list_runs(limit: int = 100):
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    out = store.list_runs(limit); conn.close(); return out


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    r = store.get_run(run_id); conn.close()
    if not r:
        raise HTTPException(404, "run not found")
    return r


@app.get("/api/runs/{run_id}/samples")
def get_samples(run_id: str):
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    out = store.get_samples(run_id); conn.close(); return out


@app.get("/api/runs/{run_id}/errors")
def get_errors(run_id: str):
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    out = store.get_errors(run_id); conn.close(); return out


@app.get("/api/logs")
def get_logs(run_id: str, level: str | None = None, limit: int = 500):
    conn = connect(_BASE_CFG)
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM retail_admin.demo_config WHERE key LIKE %s ORDER BY updated_at DESC LIMIT %s",
                    (f"log:{run_id}:%", limit))
        logs = [r[0] for r in cur.fetchall()]
    conn.close()
    if level:
        logs = [l for l in logs if l.get("level") == level]
    return sorted(logs, key=lambda x: x.get("ts", 0))


@app.get("/api/runs/compare")
def compare(baseline: str, candidate: str):
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    b = store.get_run(baseline); c = store.get_run(candidate); conn.close()
    if not b or not c:
        raise HTTPException(404, "run not found")
    def m(run):
        s = run.get("summary") or {}
        sc = list((s.get("scenarios") or {}).values())
        return sc
    verdict = "neutral"
    return {"baseline": baseline, "candidate": candidate,
            "delta": {"baseline_status": b["status"], "candidate_status": c["status"]},
            "verdict": verdict}


@app.get("/api/runs/{run_id}/export")
def export(run_id: str, format: str = "json"):
    conn = connect(_BASE_CFG); store = ResultsStore(conn)
    run = store.get_run(run_id); samples = store.get_samples(run_id); conn.close()
    if not run:
        raise HTTPException(404, "run not found")
    if format == "json":
        return JSONResponse({"run": run, "samples": samples})
    if format == "csv":
        import io, csv
        buf = io.StringIO(); w = csv.writer(buf)
        if samples:
            w.writerow(samples[0].keys())
            for s in samples:
                w.writerow(s.values())
        return PlainTextResponse(buf.getvalue(), media_type="text/csv")
    if format == "md":
        md = [f"# Run {run_id}", f"- Status: **{run['status']}**",
              f"- Profile: {run['profile_id']}", f"- Mode: {run['mode']}",
              f"- Launched by: {run['launched_by']}", "", "## Samples", "",
              "| window | scenario | tput | p95 | p99 | errors |", "|--|--|--|--|--|--|"]
        for s in samples[:200]:
            md.append(f"| {s['window_start']:.0f} | {s['scenario_key']} | "
                      f"{s['throughput_ops']:.0f} | {s['lat_p95_ms']} | {s['lat_p99_ms']} | {s['ops_failed']} |")
        return PlainTextResponse("\n".join(md), media_type="text/markdown")
    raise HTTPException(400, "format must be json|csv|md")


# Per-query default params, resolved from LIVE data so types + existence are
# correct (so timings are real hits, not misses). Order matches the %s in SQL.
def _auto_params(conn, query_key: str) -> list:
    def one(sql):
        with conn.cursor() as cur:
            cur.execute(sql)
            r = cur.fetchone()
            return r[0] if r else None
    if query_key == "point_product":
        return [one("SELECT product_id FROM retail_core.products LIMIT 1")]
    if query_key == "point_sku":
        return [one("SELECT sku FROM retail_core.product_variants LIMIT 1")]
    if query_key == "stock_store_sku":
        with conn.cursor() as cur:
            cur.execute("SELECT variant_id, store_id FROM retail_ops.inventory WHERE store_id IS NOT NULL LIMIT 1")
            r = cur.fetchone()
            return list(r) if r else [1, 1]
    if query_key == "stock_warehouse":
        return [one("SELECT warehouse_id FROM retail_ops.inventory WHERE warehouse_id IS NOT NULL LIMIT 1")]
    if query_key in ("cust_orders",):
        return [one("SELECT customer_id FROM retail_ops.orders WHERE customer_id IS NOT NULL LIMIT 1")]
    if query_key == "orders_status":
        return [one("SELECT status FROM retail_ops.orders LIMIT 1")]
    if query_key == "order_join_items":
        return [one("SELECT order_id FROM retail_ops.order_items LIMIT 1")]
    return []


# ---- controlled query runner (no arbitrary destructive SQL) ----
@app.post("/api/queries/{query_key}/run")
def run_query(query_key: str, body: dict):
    conn = connect(_BASE_CFG)
    with conn.cursor() as cur:
        cur.execute("SELECT logical_sql, is_oltp FROM retail_results.test_query_catalog WHERE query_key=%s",
                    (query_key,))
        row = cur.fetchone()
    if not row:
        conn.close(); raise HTTPException(404, "unknown query_key")
    sql = row[0]
    forbidden = ("DROP", "TRUNCATE", "ALTER", "GRANT", "REVOKE", "DELETE", "UPDATE", "INSERT")
    # Only curated read queries are runnable from this endpoint by default.
    if any(k in sql.upper() for k in forbidden):
        conn.close()
        raise HTTPException(403, "this query is not runnable from the explorer (write/DDL blocked)")
    # Param-aware: use caller params if the count matches the placeholders, else
    # resolve sensible params from live data so the timing is a real hit.
    n_placeholders = sql.count("%s")
    params = body.get("params") or []
    if len(params) != n_placeholders:
        params = _auto_params(conn, query_key)[:n_placeholders]
    t0 = time.perf_counter()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params if n_placeholders else None)
            rows = cur.fetchmany(100)
            cols = [d[0] for d in cur.description] if cur.description else []
        elapsed = (time.perf_counter() - t0) * 1000
        result = [dict(zip(cols, r)) for r in rows]
    except Exception as exc:  # noqa: BLE001
        conn.close(); raise HTTPException(400, f"query failed: {str(exc)[:200]}")
    conn.close()
    # Timing is a real server-side execute+fetch round-trip against live Lakebase.
    return {"rows": result, "elapsed_ms": round(elapsed, 2),
            "params_used": [str(p) for p in params], "measurement_source": "client"}


# ---- static frontend (built assets) ----
# Vite is configured to output to `build/`; accept `dist/` too for portability.
#
# The UI is a single-page app with client-side routing (/results, /operations,
# …). A plain StaticFiles(html=True) mount serves index.html only for "/" and
# 404s every deep route, so a hard refresh on /results returned
# {"detail":"Not Found"}. We instead mount the hashed asset bundle under
# /assets and add an explicit SPA fallback: any non-/api path that isn't a real
# file returns index.html, letting the client router take over.
_FE_BASE = os.path.join(os.path.dirname(__file__), "..", "frontend")
_FRONTEND = None
for _candidate in ("build", "dist"):
    _cand_path = os.path.join(_FE_BASE, _candidate)
    if os.path.isdir(_cand_path):
        _FRONTEND = _cand_path
        break

if _FRONTEND:
    _ASSETS = os.path.join(_FRONTEND, "assets")
    if os.path.isdir(_ASSETS):
        app.mount("/assets", StaticFiles(directory=_ASSETS), name="assets")
    _INDEX = os.path.join(_FRONTEND, "index.html")

    from fastapi.responses import FileResponse

    # index.html must NEVER be cached, it is the entry point that references the
    # hashed JS bundle. If the browser caches index.html it keeps loading the OLD
    # bundle after a redeploy (which is exactly why new buttons "don't appear").
    # The hashed /assets/* files are safe to cache forever (their name changes).
    _NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                 "Pragma": "no-cache", "Expires": "0"}

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        # Never mask the API surface: unknown /api routes must still 404 as JSON.
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(404, "Not Found")
        # Serve a real static file at the repo root (favicon, manifest, etc.).
        candidate = os.path.normpath(os.path.join(_FRONTEND, full_path))
        if candidate.startswith(_FRONTEND) and os.path.isfile(candidate):
            return FileResponse(candidate)
        # Otherwise hand the client-side router index.html, uncached.
        return FileResponse(_INDEX, headers=_NO_CACHE)
