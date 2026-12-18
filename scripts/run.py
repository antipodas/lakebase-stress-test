"""Dry-run / plan printer and local benchmark launcher.

    python scripts/run.py --mode dry_run --profile-id baseline
    python scripts/run.py --mode smoke_test --profile-id baseline --run
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stresslab.config import RunMode, load_config, human_bytes  # noqa: E402
from benchmark.profiles import builtin_profiles  # noqa: E402
from benchmark.runner import SCENARIO_PLAN  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="dry_run")
    ap.add_argument("--profile-id", default="baseline")
    ap.add_argument("--scenarios", nargs="*", default=None)
    ap.add_argument("--run", action="store_true", help="actually execute (else just plan)")
    ap.add_argument("--profile", default=None)
    args = ap.parse_args()

    cfg = load_config(RunMode(args.mode) if args.mode in [m.value for m in RunMode] else RunMode.DRY_RUN)
    if args.profile:
        cfg.raw["databricks"]["profile"] = args.profile
    profs = builtin_profiles()
    profile = profs.get(args.profile_id, profs["baseline"])
    scenarios = args.scenarios or list(SCENARIO_PLAN.keys())

    print(f"== PLAN (mode={args.mode}) ==")
    print(f"  target dataset : {human_bytes(cfg.target_bytes)} (tol {cfg.tolerance_pct}%)")
    print(f"  project/branch : {cfg.project_id} / {cfg.branch_id}  db={cfg.database}")
    print(f"  profile        : {profile.profile_id} conc={profile.concurrency} dur={profile.duration_s}s")
    print(f"  scenarios      : {', '.join(scenarios)}")
    print(f"  ramp levels    : {cfg.benchmark['ramp_levels']} (cap {cfg.benchmark['max_pool_size']})")
    print(f"  budget         : max_dur={cfg.benchmark['budget']['max_duration_seconds']}s "
          f"max_ops={cfg.benchmark['budget']['max_operations']:,}")

    if args.mode == "dry_run" or not args.run:
        print("\n(dry run, no resources created, no data inserted, no benchmark executed)")
        return

    from stresslab.db import connect  # noqa: E402
    from benchmark.results_store import ResultsStore  # noqa: E402
    from benchmark.runner import BenchmarkRunner, runtime_info  # noqa: E402
    conn = connect(cfg); store = ResultsStore(conn)
    rt = runtime_info()
    run_id = store.create_run(profile_id=profile.profile_id, config_version=cfg.get("meta","config_version"),
                              mode=args.mode, launched_by="cli", workspace=cfg.profile,
                              project=cfg.project_id, branch=cfg.branch_id, database=cfg.database,
                              dataset_bytes=None, concurrency=profile.concurrency,
                              duration_target_s=profile.duration_s, seed=cfg.master_seed, **rt)
    conn.close()
    print(f"\n→ executing run {run_id}")
    runner = BenchmarkRunner(cfg, log_sink=lambda l, m: print(f"  [{l}] {m}"))
    result = runner.run(run_id, scenarios, launched_by="cli")
    print(f"\n== RESULT: {result['status']} ==")


if __name__ == "__main__":
    main()
