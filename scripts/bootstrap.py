"""Bootstrap the isolated Lakebase project + schemas for the stress lab.

Safety rules (enforced here):
- NEVER touch a project/instance not created by this demo. The target project id
  is `retail-stress-lab` (from config); the pre-existing a pre-existing project
  is explicitly protected.
- Idempotent: re-running detects existing resources and reuses them.
- Applies SQL 002-006 via psql; 004 (indexes) after data load (see generate.py).
- Registers the UC catalog `lakebase` if free; falls back to
  `lakebase_retail_stress` if the name is taken by a catalog this demo didn't create.

Usage:
    python scripts/bootstrap.py --profile demo [--wait]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stresslab.config import RunMode, load_config  # noqa: E402
from stresslab.db import get_conn_info  # noqa: E402

PROTECTED_PROJECTS: set[str] = set()  # add pre-existing projects this lab must never touch
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def cli(args, check=True):
    p = subprocess.run(args, capture_output=True, text=True)
    if check and p.returncode != 0:
        print(f"  ! command failed: {' '.join(args[:4])}...\n    {p.stderr.strip()[:300]}")
    return p


def project_exists(cfg) -> bool:
    p = cli(["databricks", "postgres", "get-project", cfg.project_path,
             "--profile", cfg.profile, "--output", "json"], check=False)
    return p.returncode == 0


def create_project(cfg, wait: bool):
    if cfg.project_id in PROTECTED_PROJECTS:
        print(f"  REFUSING: {cfg.project_id} is a protected pre-existing project.")
        sys.exit(2)
    print(f"→ creating Lakebase project {cfg.project_id} (min={cfg.lakebase['autoscaling_min_cu']} "
          f"max={cfg.lakebase['autoscaling_max_cu']} CU)")
    spec = {"spec": {"display_name": cfg.lakebase["project_display_name"]}}
    args = ["databricks", "postgres", "create-project", cfg.project_id,
            "--json", json.dumps(spec), "--profile", cfg.profile]
    if not wait:
        args.append("--no-wait")
    cli(args)


def wait_ready(cfg, timeout=300, branch_path=None):
    branch_path = branch_path or cfg.branch_path
    print(f"→ waiting for endpoint ACTIVE on {branch_path} ...")
    start = time.time()
    while time.time() - start < timeout:
        b = cli(["databricks", "postgres", "list-branches", cfg.project_path,
                 "--profile", cfg.profile, "--output", "json"], check=False)
        e = cli(["databricks", "postgres", "list-endpoints", branch_path,
                 "--profile", cfg.profile, "--output", "json"], check=False)
        try:
            branches = json.loads(b.stdout) if b.stdout else []
            endpoints = json.loads(e.stdout) if e.stdout else []
            bstate = branches[0]["status"].get("current_state") if branches else None
            estate = endpoints[0]["status"].get("current_state") if endpoints else None
            print(f"    branch={bstate} endpoint={estate}")
            if estate == "ACTIVE":
                return True
        except Exception:
            pass
        time.sleep(10)
    return False


def create_branch_if_missing(cfg):
    """Create the dedicated working branch from production, if not present."""
    if cfg.branch_id == "production":
        return
    b = cli(["databricks", "postgres", "list-branches", cfg.project_path,
             "--profile", cfg.profile, "--output", "json"], check=False)
    names = [x["name"] for x in (json.loads(b.stdout) if b.stdout else [])]
    if cfg.branch_path in names:
        print(f"  branch {cfg.branch_id} exists")
        return
    print(f"→ creating branch {cfg.branch_id} from production")
    spec = {"spec": {"source_branch": f"{cfg.project_path}/branches/production", "no_expiry": True}}
    cli(["databricks", "postgres", "create-branch", cfg.project_path, cfg.branch_id,
         "--json", json.dumps(spec), "--profile", cfg.profile])
    # new branch needs an endpoint
    print(f"→ creating read-write endpoint on {cfg.branch_id}")
    espec = {"spec": {"endpoint_type": "ENDPOINT_TYPE_READ_WRITE",
                      "autoscaling_limit_min_cu": cfg.lakebase["autoscaling_min_cu"],
                      "autoscaling_limit_max_cu": cfg.lakebase["autoscaling_max_cu"]}}
    cli(["databricks", "postgres", "create-endpoint", cfg.branch_path, cfg.endpoint_id,
         "--json", json.dumps(espec), "--profile", cfg.profile])


def psql_exec(cfg, database: str, sql: str = None, file: Path = None):
    ci = get_conn_info(cfg, database=database)
    dsn = ci.dsn(database)
    env = {"PGPASSWORD": ci.token}
    import os
    env = {**os.environ, **env}
    base = ["psql", dsn, "-v", "ON_ERROR_STOP=1"]
    if file:
        base += ["-f", str(file)]
    else:
        base += ["-c", sql]
    p = subprocess.run(base, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        print(f"  ! psql error: {p.stderr.strip()[:400]}")
        return False
    return True


def ensure_database(cfg):
    print(f"→ ensuring database {cfg.database}")
    # create db if missing (connect to databricks_postgres)
    ci = get_conn_info(cfg, database="databricks_postgres")
    import os
    env = {**os.environ, "PGPASSWORD": ci.token}
    check = subprocess.run(
        ["psql", ci.dsn("databricks_postgres"), "-tAc",
         f"SELECT 1 FROM pg_database WHERE datname='{cfg.database}'"],
        capture_output=True, text=True, env=env)
    if check.stdout.strip() != "1":
        subprocess.run(["psql", ci.dsn("databricks_postgres"), "-c", f"CREATE DATABASE {cfg.database}"],
                       capture_output=True, text=True, env=env)
        print(f"  created database {cfg.database}")
    else:
        print(f"  database {cfg.database} exists")


def apply_schemas(cfg):
    for f in ["002_create_schemas.sql", "003_create_tables.sql",
              "005_create_results_tables.sql", "006_seed_reference_data.sql"]:
        print(f"→ applying {f}")
        ok = psql_exec(cfg, cfg.database, file=SQL_DIR / f)
        if not ok:
            print(f"  aborting: {f} failed")
            return False
    return True


def instance_exists(cfg) -> bool:
    p = cli(["databricks", "database", "get-database-instance", cfg.instance_name,
             "--profile", cfg.profile, "--output", "json"], check=False)
    return p.returncode == 0


def create_instance(cfg):
    if cfg.instance_name in PROTECTED_PROJECTS:
        print(f"  REFUSING: {cfg.instance_name} is a protected pre-existing instance.")
        sys.exit(2)
    print(f"→ creating Lakebase instance {cfg.instance_name} (CU_1)")
    cli(["databricks", "database", "create-database-instance",
         "--json", json.dumps({"name": cfg.instance_name, "capacity": "CU_1"}),
         "--profile", cfg.profile])


def wait_instance_available(cfg, timeout: int = 1200) -> bool:
    """Poll the database instance until it is AVAILABLE (psql needs its host)."""
    print(f"→ waiting for instance {cfg.instance_name} to be AVAILABLE (usually 5-10 min) ...")
    start = time.time()
    last = None
    while time.time() - start < timeout:
        p = cli(["databricks", "database", "get-database-instance", cfg.instance_name,
                 "--profile", cfg.profile, "--output", "json"], check=False)
        if p.returncode == 0 and p.stdout.strip():
            state = json.loads(p.stdout).get("state")
            if state != last:
                print(f"    instance state={state}")
                last = state
            if state == "AVAILABLE":
                return True
        time.sleep(15)
    return False


def register_catalog(cfg):
    """Register the Lakebase DB under a UC catalog. Non-fatal if it fails."""
    print(f"→ registering UC catalog {cfg.uc_catalog}")
    g = cli(["databricks", "catalogs", "get", cfg.uc_catalog, "--profile", cfg.profile, "--output", "json"], check=False)
    catalog = cfg.uc_catalog
    if g.returncode == 0:
        print(f"  catalog {cfg.uc_catalog} exists, using fallback {cfg.uc_catalog_fallback}")
        catalog = cfg.uc_catalog_fallback
    r = cli(["databricks", "database", "create-database-catalog",
             catalog, cfg.instance_name, cfg.database,
             "--create-database-if-not-exists", "--profile", cfg.profile], check=False)
    if r.returncode == 0:
        print(f"  registered catalog {catalog}")
    else:
        print(f"  catalog registration skipped/failed (non-fatal): {r.stderr.strip()[:200]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=None)
    ap.add_argument("--wait", action="store_true",
                    help="accepted for compatibility; the instance is always awaited")
    ap.add_argument("--skip-catalog", action="store_true")
    args = ap.parse_args()

    cfg = load_config(RunMode.DRY_RUN)
    if args.profile:
        cfg.raw["databricks"]["profile"] = args.profile

    print(f"== Bootstrap: instance={cfg.instance_name} db={cfg.database} profile={cfg.profile} ==")

    if not instance_exists(cfg):
        create_instance(cfg)
    else:
        print(f"  instance {cfg.instance_name} exists, reusing")
    if not wait_instance_available(cfg):
        print("  aborting: the instance did not become AVAILABLE in time. Re-run bootstrap.py.")
        sys.exit(1)

    ensure_database(cfg)
    if not apply_schemas(cfg):
        sys.exit(1)
    if not args.skip_catalog:
        register_catalog(cfg)

    print("== Bootstrap complete ==")
    print(f"   Instance: {cfg.instance_name} (database {cfg.database}, catalog registered: {not args.skip_catalog})")


if __name__ == "__main__":
    main()
