"""Declarative workload profiles.

A profile fully describes a workload: operation mix, tables, key distribution,
concurrency, duration, batch/pool sizing, timeouts/retries, target branch and
success criteria. Profiles are versioned and mirrored into
``retail_bench.benchmark_workload_profiles``.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class WorkloadProfile:
    profile_id: str
    version: int
    description: str
    # operation -> weight (need not sum to 1; normalised at runtime)
    op_mix: dict
    tables: list[str] = field(default_factory=list)
    concurrency: int = 1
    duration_s: int | None = 60
    operations: int | None = None
    batch_size: int = 1
    pool_size: int = 20
    hot_key_pct: float = 0.0
    key_distribution: str = "uniform"      # uniform | zipf
    rw_mix: dict = field(default_factory=dict)  # {"read":0.7,"write":0.3}
    timeout_ms: int = 30000
    retries: int = 2
    trace_level: str = "aggregate"         # aggregate | detailed
    target_branch: str | None = None
    success_criteria: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_CRITERIA = {
    "max_error_rate_pct": 1.0, "max_p95_ms": 50, "max_p99_ms": 150,
    "min_throughput_ops": 100, "max_timeouts": 100,
    "max_error_growth_pct_per_level": 200, "max_recovery_seconds": 30,
}


def builtin_profiles() -> dict[str, WorkloadProfile]:
    """The predefined profiles surfaced in the app's Workload Builder."""
    p: dict[str, WorkloadProfile] = {}

    p["baseline"] = WorkloadProfile(
        "baseline", 1, "Single connection OLTP baseline: point/range reads, single-row CRUD, short checkout tx.",
        op_mix={"point_read": 0.35, "range_read": 0.20, "insert_row": 0.10,
                "update_row": 0.10, "delete_temp": 0.05, "checkout_tx": 0.20},
        concurrency=1, duration_s=60, pool_size=1,
        success_criteria=dict(DEFAULT_CRITERIA))

    p["read_heavy"] = WorkloadProfile(
        "read_heavy", 1, "95% selects / 5% maintenance. Point lookups, stock, recent orders, active promos.",
        op_mix={"point_read": 0.45, "range_read": 0.30, "stock_lookup": 0.15,
                "active_promos": 0.05, "maintenance": 0.05},
        concurrency=25, duration_s=120, pool_size=25,
        success_criteria=dict(DEFAULT_CRITERIA))

    for name, mix in {
        "mixed_70_20_10": {"select": 0.70, "update": 0.20, "insert": 0.10},
        "mixed_80_15_05": {"select": 0.80, "update": 0.15, "insert": 0.05},
        "mixed_50_30_20": {"select": 0.50, "update": 0.30, "insert": 0.20},
        "mixed_40_30_30": {"select": 0.40, "update": 0.30, "insert": 0.30},
    }.items():
        p[name] = WorkloadProfile(
            name, 1, f"Mixed retail traffic {name.split('_',1)[1].replace('_','/')}.",
            op_mix=mix, concurrency=50, duration_s=120, pool_size=50,
            success_criteria=dict(DEFAULT_CRITERIA))

    p["write_heavy"] = WorkloadProfile(
        "write_heavy", 1, "Order/line/inventory writes, event inserts, status/profile updates, staged deletes.",
        op_mix={"insert_order": 0.25, "insert_item": 0.20, "update_inventory": 0.20,
                "update_status": 0.10, "insert_event": 0.15, "update_customer": 0.05,
                "delete_temp": 0.05},
        concurrency=50, duration_s=120, pool_size=50,
        success_criteria={**DEFAULT_CRITERIA, "max_p95_ms": 80})

    p["checkout_tx"] = WorkloadProfile(
        "checkout_tx", 1, "Multi-table checkout transaction with reservation and controlled rollback rate.",
        op_mix={"checkout_tx": 1.0}, concurrency=50, duration_s=120, pool_size=50,
        success_criteria={**DEFAULT_CRITERIA, "max_p95_ms": 120})

    p["hot_keys"] = WorkloadProfile(
        "hot_keys", 1, "Zipf contention on a small set of hot SKUs/stores. Measures lock waits & retries.",
        op_mix={"update_hot": 0.7, "read_hot": 0.3},
        concurrency=100, duration_s=120, pool_size=100,
        hot_key_pct=0.9, key_distribution="zipf",
        success_criteria={**DEFAULT_CRITERIA, "max_error_rate_pct": 5.0})

    p["connection_churn"] = WorkloadProfile(
        "connection_churn", 1, "Open/close a connection per operation vs persistent pool.",
        op_mix={"point_read": 1.0}, concurrency=25, duration_s=90, pool_size=1,
        success_criteria=dict(DEFAULT_CRITERIA))

    p["batch_vs_single"] = WorkloadProfile(
        "batch_vs_single", 1, "Compare single-row, multi-row INSERT, COPY, batch update/delete.",
        op_mix={"single_insert": 0.25, "multirow_insert": 0.25, "copy_insert": 0.25, "batch_update": 0.25},
        concurrency=10, duration_s=90, pool_size=10, batch_size=500,
        success_criteria=dict(DEFAULT_CRITERIA))

    p["complex_selects"] = WorkloadProfile(
        "complex_selects", 1, "Indexed/composite lookups, joins, time ranges, limited sort, small aggregates. Marks boundary OLAP.",
        op_mix={"join_order_items": 0.3, "range_time": 0.3, "point_read": 0.2, "small_agg": 0.2},
        concurrency=25, duration_s=120, pool_size=25,
        success_criteria={**DEFAULT_CRITERIA, "max_p95_ms": 200})

    return p
