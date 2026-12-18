"""Scale the Provisioned Lakebase instance up (for fast generation) or down.

The instance ``retail-stress-lab`` is the PROVISIONED tier: it has a FIXED
capacity (CU_1 / CU_2 / CU_4 / CU_8), not autoscaling. Generating a large dataset
is bottlenecked on server compute, so temporarily raising capacity to CU_8 makes
generation several times faster; scale back down afterwards to save cost.

Usage:
    # inspect current capacity
    python scripts/scale_instance.py --show --profile demo

    # scale up before a big generation
    python scripts/scale_instance.py --capacity CU_8 --profile demo

    # scale back down when done
    python scripts/scale_instance.py --capacity CU_1 --profile demo

Cost note (approx, check current pricing): compute is billed per CU-hour, so CU_8
costs ~8x CU_1 PER HOUR *while it is set*. Only keep it high during generation.
This script does NOT auto-revert, scale down explicitly when the load finishes.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stresslab.config import RunMode, load_config  # noqa: E402

VALID = ["CU_1", "CU_2", "CU_4", "CU_8"]


def _client(cfg):
    from databricks.sdk import WorkspaceClient
    return WorkspaceClient(profile=cfg.profile)


def show(cfg, inst):
    w = _client(cfg)
    di = w.database.get_database_instance(name=inst)
    cap = getattr(di, "capacity", None)
    st = getattr(di, "state", None)
    print(f"instance : {inst}")
    print(f"capacity : {cap}")
    print(f"state    : {getattr(st, 'value', st)}")


def scale(cfg, inst, capacity):
    if capacity not in VALID:
        print(f"capacity must be one of {VALID}"); sys.exit(2)
    w = _client(cfg)
    di = w.database.get_database_instance(name=inst)
    current = getattr(di, "capacity", None)
    if current == capacity:
        print(f"already at {capacity}, nothing to do"); return
    print(f"scaling {inst}: {current} → {capacity} …")
    # update_database_instance takes the instance + an update mask of fields.
    from databricks.sdk.service.database import DatabaseInstance
    w.database.update_database_instance(
        name=inst,
        database_instance=DatabaseInstance(name=inst, capacity=capacity),
        update_mask="capacity",
    )
    print("requested. Re-run with --show in ~1-2 min to confirm state AVAILABLE.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=None)
    ap.add_argument("--capacity", choices=VALID, help="target capacity to set")
    ap.add_argument("--show", action="store_true", help="print current capacity and exit")
    args = ap.parse_args()

    cfg = load_config(RunMode.SMOKE)
    if args.profile:
        cfg.raw["databricks"]["profile"] = args.profile
    inst = cfg.lakebase.get("instance_name")
    if not inst:
        print("no lakebase.instance_name in config"); sys.exit(2)

    if args.show or not args.capacity:
        show(cfg, inst)
        return
    scale(cfg, inst, args.capacity)


if __name__ == "__main__":
    main()
