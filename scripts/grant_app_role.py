#!/usr/bin/env python3
"""Grant the App's service principal the schema privileges the lab needs.

The Lakebase database resource gives the App's Postgres role CONNECT on the database.
The lab's tables live in five schemas (retail_core, retail_ops, retail_bench,
retail_results, retail_admin), so the role also needs USAGE/CREATE on them and DML on
their tables. The role name is the service principal's application (client) id.

Usage:
    python scripts/grant_app_role.py <sp-application-id> [--profile demo]
Idempotent: re-running re-applies the same GRANTs.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stresslab.config import RunMode, load_config  # noqa: E402
from stresslab.db import connect  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sp_client_id")
    ap.add_argument("--profile", default=None)
    args = ap.parse_args()

    cfg = load_config(RunMode.DRY_RUN)
    if args.profile:
        cfg.raw["databricks"]["profile"] = args.profile
    role = '"' + args.sp_client_id.replace('"', '') + '"'
    schemas = [cfg.schemas[k] for k in ("core", "ops", "bench", "results", "admin")]

    conn = connect(cfg)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            for s in schemas:
                cur.execute(f"GRANT USAGE, CREATE ON SCHEMA {s} TO {role}")
                cur.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA {s} TO {role}")
                cur.execute(f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA {s} TO {role}")
                # Tables created later (by the worker or the App) get the same grants.
                cur.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO {role}")
                cur.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {role}")
                print(f"granted on {s}")
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print(f"grant failed: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print("✓ schema grants applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
