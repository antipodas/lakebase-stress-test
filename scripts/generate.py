"""Generate the synthetic dataset for a given mode, with calibration + size report.

Applies indexes (004) AFTER load for speed, records dataset metadata, and prints
the physical size breakdown (measurement_source=lakebase_pg).

Usage:
    python scripts/generate.py --mode smoke_test [--profile demo]
    python scripts/generate.py --mode validation_test
    python scripts/generate.py --mode full_test --confirm "CONFIRM FULL 500GB"
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stresslab.config import RunMode, load_config, human_bytes  # noqa: E402
from stresslab.db import connect, get_conn_info  # noqa: E402

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def apply_indexes(cfg):
    import subprocess, os
    ci = get_conn_info(cfg, database=cfg.database)
    env = {**os.environ, "PGPASSWORD": ci.token}
    print("→ applying indexes (004)")
    p = subprocess.run(["psql", ci.dsn(cfg.database), "-v", "ON_ERROR_STOP=1",
                        "-f", str(SQL_DIR / "004_create_indexes.sql")],
                       capture_output=True, text=True, env=env)
    if p.returncode != 0:
        print(f"  ! index apply error: {p.stderr[:300]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=[m.value for m in RunMode if m != RunMode.DRY_RUN])
    ap.add_argument("--profile", default=None)
    ap.add_argument("--confirm", default=None, help="confirmation phrase for full_test")
    ap.add_argument("--no-indexes", action="store_true")
    ap.add_argument("--parallel", action="store_true",
                    help="load independent tables concurrently (uses loader.workers); "
                         "deterministic and FK-safe. Much faster for large datasets.")
    ap.add_argument("--target-gib", type=float, default=None,
                    help="override the dataset size target (GiB), e.g. 50")
    ap.add_argument("--delete-first", action="store_true",
                    help="TRUNCATE all functional/bench data + clear checkpoints before generating")
    ap.add_argument("--workers", type=int, default=None,
                    help="override loader.workers (parallel concurrency), e.g. 8 when scaled to CU_8")
    ap.add_argument("--load-id", default=None,
                    help="resume a previous load by its load_id (continues from its "
                         "table checkpoints instead of starting fresh)")
    args = ap.parse_args()

    cfg = load_config(RunMode(args.mode))
    if args.profile:
        cfg.raw["databricks"]["profile"] = args.profile

    # Optional size override, the generator scales cardinalities from target_bytes,
    # so this is all that's needed to hit a custom size (e.g. 50 GiB).
    if args.target_gib is not None:
        cfg.raw["dataset"]["target_bytes"] = int(args.target_gib * 1024**3)
        cfg.raw["dataset"]["target_gib"] = args.target_gib
    if args.workers is not None:
        cfg.raw["loader"]["workers"] = args.workers

    if args.mode == "full_test":
        want = cfg.get("modes", "full_test", "confirmation_phrase")
        if args.confirm != want:
            print(f"FULL 500 GiB requires --confirm '{want}'. Aborting (safety).")
            print(f"Estimated: {human_bytes(cfg.target_bytes)} target, multi-hour, ~175$/mo storage.")
            sys.exit(3)

    from generator.generator import Generator  # noqa: E402
    from generator.size_calibrator import dataset_size  # noqa: E402

    conn = connect(cfg)

    if args.delete_first:
        # Wipe all generated data so we start clean. CASCADE + RESTART IDENTITY
        # so serial PKs reset. Order doesn't matter with CASCADE. Then clear the
        # checkpoint/registry rows so the generator doesn't try to "resume".
        gen_tables = [
            "retail_bench.benchmark_payloads", "retail_bench.benchmark_hot_keys",
            "retail_ops.returns", "retail_ops.store_events", "retail_ops.product_reviews",
            "retail_ops.customer_events", "retail_ops.shipments", "retail_ops.payments",
            "retail_ops.order_items", "retail_ops.orders", "retail_ops.inventory_movements",
            "retail_ops.inventory", "retail_core.promotions", "retail_core.product_variants",
            "retail_core.products", "retail_core.customers", "retail_core.stores",
            "retail_core.warehouses", "retail_core.categories", "retail_core.suppliers",
            "retail_core.regions", "retail_core.brands",
        ]
        print(f"→ deleting existing data ({len(gen_tables)} tables) …")
        with conn.cursor() as cur:
            cur.execute("TRUNCATE " + ", ".join(gen_tables) + " RESTART IDENTITY CASCADE")
            cur.execute("DELETE FROM retail_bench.benchmark_checkpoints")
            cur.execute("DELETE FROM retail_admin.load_registry")
        conn.commit()
        print("  data cleared.")

    mode_label = "parallel" if args.parallel else "sequential"
    print(f"== Generate mode={args.mode} target={human_bytes(cfg.target_bytes)} "
          f"seed={cfg.master_seed} loader={mode_label} ==")
    t0 = time.time()
    if args.parallel:
        from generator.parallel import ParallelGenerator  # noqa: E402
        gen = ParallelGenerator(cfg, conn)
        print(f"  parallel loader: up to {gen.workers} tables concurrently per FK level")
    else:
        gen = Generator(cfg, conn)

    def progress(p):
        if p.batch % 20 == 0 or "complete" in p.message or "calibrat" in p.message:
            print(f"  {p.table:28s} batch={p.batch:5d} rows={p.rows_written:>12,} "
                  f"observed={human_bytes(p.total_bytes_observed)} {p.message}")

    load_id = args.load_id or f"load-{args.mode}-{int(t0)}"
    if args.load_id:
        print(f"  resuming load_id={load_id} (continues from table checkpoints)")
    # Build indexes AFTER functional data but BEFORE calibration payload, so the
    # calibrator measures index size too and the final total lands in tolerance.
    hook = None
    if not args.no_indexes:
        def hook():
            print("→ building indexes before calibration (so size accounts for them)")
            apply_indexes(cfg)
    report = gen.run(load_id=load_id, launched_by="cli", progress_cb=progress,
                     on_functional_complete=hook)

    # record dataset metadata for the app
    ds = dataset_size(conn)
    with conn.cursor() as cur:
        cur.execute("INSERT INTO retail_admin.demo_config (key,value) VALUES ('dataset_meta',%s) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                    (json.dumps({"seed": cfg.master_seed, "mode": args.mode,
                                 "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "time_window": cfg.dataset["time_window"],
                                 "functional_bytes": ds["functional_bytes"],
                                 "calibration_bytes": ds["calibration_bytes"],
                                 "total_bytes": ds["total_bytes"],
                                 "target_bytes": cfg.target_bytes}),))
    conn.commit()

    print("\n== Size report (measurement_source=lakebase_pg) ==")
    print(f"  functional : {human_bytes(report['functional_bytes'])}")
    print(f"  calibration: {human_bytes(report['calibration_bytes'])}")
    print(f"  total      : {human_bytes(report['total_bytes'])}")
    print(f"  target     : {human_bytes(report['target_bytes'])}  "
          f"delta={report['delta_pct']:+.2f}%  within_tolerance={report['within_tolerance']}")
    print(f"  elapsed    : {time.time()-t0:.1f}s")
    conn.close()


if __name__ == "__main__":
    main()
