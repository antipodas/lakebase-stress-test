"""Physical-size calibration for the 500 GiB target.

Flow (requirement 4.3):
1. Create empty schema.
2. Insert a small sample.
3. Measure avg physical bytes/row per candidate table (from pg catalog).
4. Compute cardinalities needed to hit the byte target.
5. Insert in batches, re-measuring periodically.
6. Adjust the calibration payload / remaining rows.
7. Stop within tolerance (default +/- 2%).

All size numbers come from Postgres (measurement_source=lakebase_pg), never
from client-side estimates.
"""
from __future__ import annotations

from dataclasses import dataclass

from stresslab.config import Config, bytes_to_gib


# Physical bytes/row measured from a sample. Falls back to these estimates when
# no sample exists yet (clearly a client estimate until measured).
FALLBACK_ROW_BYTES = {
    "retail_core.customers": 180,
    "retail_core.products": 320,
    "retail_core.product_variants": 140,
    "retail_ops.inventory": 90,
    "retail_ops.inventory_movements": 96,
    "retail_ops.orders": 260,
    "retail_ops.order_items": 96,
    "retail_ops.payments": 120,
    "retail_ops.shipments": 150,
    "retail_ops.returns": 110,
    "retail_ops.customer_events": 240,
    "retail_ops.product_reviews": 420,
    "retail_ops.store_events": 160,
    "retail_bench.benchmark_payloads": 2600,
}


@dataclass
class TableSize:
    table: str
    total_bytes: int
    table_bytes: int
    index_bytes: int
    toast_bytes: int
    live_rows: int

    @property
    def bytes_per_row(self) -> float:
        return self.total_bytes / self.live_rows if self.live_rows else 0.0


def measure_table(conn, qualified: str) -> TableSize:
    """Measure a table's physical size from the Postgres catalog (lakebase_pg)."""
    schema, name = qualified.split(".", 1)
    with conn.cursor() as cur:
        cur.execute(
            """SELECT pg_total_relation_size(c.oid),
                      pg_table_size(c.oid),
                      pg_indexes_size(c.oid),
                      COALESCE(pg_total_relation_size(c.reltoastrelid),0),
                      COALESCE(s.n_live_tup,0)
                 FROM pg_class c
                 JOIN pg_namespace n ON n.oid=c.relnamespace
                 LEFT JOIN pg_stat_user_tables s
                        ON s.schemaname=n.nspname AND s.relname=c.relname
                WHERE n.nspname=%s AND c.relname=%s""",
            (schema, name),
        )
        row = cur.fetchone()
    if not row:
        return TableSize(qualified, 0, 0, 0, 0, 0)
    return TableSize(qualified, *[int(x) for x in row])


def dataset_size(conn) -> dict:
    """Total physical size split into functional vs calibration (lakebase_pg)."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT
                 SUM(CASE WHEN n.nspname IN ('retail_core','retail_ops')
                          THEN pg_total_relation_size(c.oid) ELSE 0 END),
                 SUM(CASE WHEN n.nspname='retail_bench' AND c.relname='benchmark_payloads'
                          THEN pg_total_relation_size(c.oid) ELSE 0 END),
                 SUM(pg_total_relation_size(c.oid)),
                 SUM(pg_indexes_size(c.oid))
               FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname IN ('retail_core','retail_ops','retail_bench')
                AND c.relkind='r'""")
        func, calib, total, idx = cur.fetchone()
    return {
        "functional_bytes": int(func or 0),
        "calibration_bytes": int(calib or 0),
        "total_bytes": int(total or 0),
        "index_bytes": int(idx or 0),
        "measurement_source": "lakebase_pg",
    }


class Calibrator:
    def __init__(self, cfg: Config, conn) -> None:
        self.cfg = cfg
        self.conn = conn

    def within_tolerance(self, observed: int) -> bool:
        target = self.cfg.target_bytes
        return abs(observed - target) <= target * (self.cfg.tolerance_pct / 100.0)

    def remaining_bytes(self, observed: int) -> int:
        return max(0, self.cfg.target_bytes - observed)

    def calibration_rows_needed(self, remaining: int) -> int:
        """How many benchmark_payloads rows to add to close the gap."""
        row_bytes = FALLBACK_ROW_BYTES["retail_bench.benchmark_payloads"]
        measured = measure_table(self.conn, "retail_bench.benchmark_payloads")
        if measured.live_rows > 1000:
            row_bytes = measured.bytes_per_row or row_bytes
        return int(remaining / row_bytes) if row_bytes else 0

    def report(self) -> dict:
        ds = dataset_size(self.conn)
        target = self.cfg.target_bytes
        ds.update({
            "target_bytes": target,
            "target_gib": bytes_to_gib(target),
            "observed_gib": bytes_to_gib(ds["total_bytes"]),
            "delta_pct": (ds["total_bytes"] - target) / target * 100 if target else 0,
            "within_tolerance": self.within_tolerance(ds["total_bytes"]),
        })
        return ds
