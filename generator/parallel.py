"""Parallel synthetic data generation.

Opt-in accelerator over the sequential ``Generator``. It loads independent
tables concurrently while strictly respecting:

  * **Foreign keys**, the DB validates ``REFERENCES`` during COPY, so a table is
    only started once every table it references has finished. Tables are grouped
    into dependency LEVELS; all tables in a level run concurrently, levels run in
    order.
  * **Determinism**, each table derives its own RNG sub-stream from
    ``DeterministicRNG(master_seed, table_name)``. Running *different* tables in
    parallel does not touch a shared RNG, so output is byte-identical to the
    sequential run for a given seed. Batches *within* a table stay sequential
    (they share that table's RNG), we never parallelize within a table.
  * **Thread safety**, psycopg connections are NOT thread-safe, so each worker
    thread opens its OWN connection. The checkpoint/calibrator objects are
    per-thread too.

Concurrency is capped by ``cfg.loader['workers']`` (falls back to 4). The
calibration payload (``benchmark_payloads``) is inherently serial (it measures
size and tops up to the target), so it runs single-threaded AFTER indexes, exactly
as in the sequential path.

This module reuses the row builders and per-table load loop from ``Generator``;
it only changes the *orchestration*.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

from stresslab.config import Config
from stresslab.db import connect
from .checkpoints import CheckpointStore
from .generator import Generator, Progress


# Dependency levels, tables in the same level have no FK between them and run
# concurrently; a level only starts once all earlier levels have finished.
# Derived from sql/003_create_tables.sql REFERENCES (masters → facts).
# `benchmark_payloads` is intentionally excluded, it is the serial calibration
# step handled separately after indexes.
DEPENDENCY_LEVELS: list[list[str]] = [
    # L0, no FK to any OTHER generated table (segments/countries are seed data;
    # categories self-references parent_id but only to already-inserted lower ids,
    # which is fine within its own sequential per-table load).
    ["brands", "regions", "suppliers", "categories", "promotions",
     "benchmark_hot_keys"],
    # L1, depend only on L0. warehouses → regions; stores → brands,regions;
    # products → brands,categories,suppliers.
    ["warehouses", "stores", "customers", "products"],
    # L2, depend on products
    ["product_variants"],
    # L3, depend on variants/stores/warehouses/customers/promotions
    ["inventory", "inventory_movements", "orders"],
    # L4, depend on orders (+ variants/products/customers/stores/regions)
    ["order_items", "payments", "shipments", "customer_events",
     "product_reviews", "store_events"],
    # L5, depend on orders AND order_items
    ["returns"],
]


class ParallelGenerator:
    """Drop-in accelerator: same ``run(...)`` contract as ``Generator`` but loads
    each dependency level concurrently. ``cfg.loader['workers']`` bounds the pool.
    """

    def __init__(self, cfg: Config, conn) -> None:
        self.cfg = cfg
        # `conn` is the caller's connection, used only for load-lifecycle
        # bookkeeping and the final serial calibration, never shared with workers.
        self.conn = conn
        self.cp = CheckpointStore(conn)
        self.workers = max(1, int(cfg.loader.get("workers", 4)))
        self.seed = cfg.master_seed
        self._progress_lock = threading.Lock()

    def _load_one_table(self, name: str, load_id: str,
                        cancel: Callable[[], bool], cb) -> None:
        """Load a single table on its own connection, resilient to mid-load
        server disconnects. Long loads against a serverless endpoint occasionally
        drop the TCP/SSL connection ("could not receive data from server");
        rather than sinking the whole level, we reconnect and RESUME from the
        table's last checkpoint (batches are checkpointed, so no data is lost or
        duplicated). Determinism holds because the per-table RNG + offset are
        re-derived from the checkpoint on resume."""
        import time as _time
        max_attempts = 6
        for attempt in range(1, max_attempts + 1):
            if cancel():
                return
            wconn = None
            try:
                wconn = connect(self.cfg)
                g = Generator(self.cfg, wconn)

                def safe_cb(p: Progress):
                    if cb:
                        with self._progress_lock:
                            cb(p)

                # Resumes from checkpoint (cp.progress → last_batch/rows_written).
                g._generate_table(name, load_id, cancel, safe_cb)
                return  # table complete
            except Exception as exc:  # noqa: BLE001, retry transient disconnects
                msg = str(exc)[:150]
                transient = any(k in msg.lower() for k in (
                    "could not receive data", "connection is closed", "ssl syscall",
                    "operation timed out", "server closed", "consuming input failed",
                    "terminating connection"))
                with self._progress_lock:
                    print(f"  [{name}] load error (attempt {attempt}/{max_attempts}): {msg}",
                          flush=True)
                if not transient or attempt == max_attempts:
                    raise
                _time.sleep(min(5 * attempt, 30))  # backoff, then reconnect+resume
            finally:
                try:
                    if wconn is not None:
                        wconn.close()
                except Exception:
                    pass

    def run(self, load_id: str | None = None, launched_by: str = "system",
            cancel: Callable[[], bool] = lambda: False,
            progress_cb: Callable[[Progress], None] | None = None,
            on_functional_complete: Callable[[], None] | None = None) -> dict:
        import uuid
        from .size_calibrator import Calibrator
        load_id = load_id or f"load-{uuid.uuid4().hex[:12]}"
        self.cp.start_load(load_id, self.cfg.mode.value, self.cfg.target_bytes,
                           launched_by, self.seed)
        calib = Calibrator(self.cfg, self.conn)
        try:
            # ---- functional tables, level by level, concurrently within a level
            for level in DEPENDENCY_LEVELS:
                if cancel():
                    self.cp.finish_load(load_id, "cancelled", self._observed(),
                                        "cancelled by user")
                    return calib.report()
                # Fan out the level; a level is a barrier (next level's FKs need it).
                errors: list[Exception] = []
                with ThreadPoolExecutor(max_workers=self.workers) as pool:
                    futs = {pool.submit(self._load_one_table, name, load_id, cancel,
                                        progress_cb): name for name in level}
                    for fut in as_completed(futs):
                        exc = fut.exception()
                        if exc is not None:
                            errors.append(exc)
                if errors:
                    # Surface the first failure; the load is not trustworthy.
                    raise errors[0]

            # ---- indexes (so calibration accounts for their size), then the
            # serial calibration payload. Resilient to disconnects: the payload
            # loop is checkpointed, so on a dropped connection we reconnect and
            # resume until it's within tolerance.
            if on_functional_complete:
                on_functional_complete()
            import time as _time
            for attempt in range(1, 7):
                if cancel():
                    break
                try:
                    seq = Generator(self.cfg, self.conn)
                    seq._generate_calibration_payload(load_id, cancel, progress_cb)
                    break  # done
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc).lower()
                    transient = any(k in msg for k in (
                        "could not receive data", "connection is closed", "ssl syscall",
                        "operation timed out", "server closed", "consuming input failed",
                        "terminating connection"))
                    print(f"  [calibration] error (attempt {attempt}/6): {str(exc)[:150]}", flush=True)
                    if not transient or attempt == 6:
                        raise
                    _time.sleep(min(5 * attempt, 30))
                    # reconnect the long-lived connection used for calibration + bookkeeping
                    try:
                        self.conn.close()
                    except Exception:
                        pass
                    self.conn = connect(self.cfg)
                    self.cp = CheckpointStore(self.conn)
                    calib = Calibrator(self.cfg, self.conn)

            obs = self._observed()
            self._finish_load_resilient(load_id, "done", obs)
        except Exception as exc:  # noqa: BLE001, record and re-raise
            try:
                self.conn.rollback()
            except Exception:
                pass
            self._finish_load_resilient(load_id, "failed", self._observed(), str(exc)[:400])
            raise
        return calib.report()

    def _finish_load_resilient(self, load_id: str, status: str, obs: int, notes: str = "") -> None:
        """Mark the load finished even if the main connection died, reconnect
        once so the registry never gets stuck in 'running' after a disconnect."""
        try:
            self.cp.finish_load(load_id, status, obs, notes)
            return
        except Exception:
            pass
        try:
            self.conn = connect(self.cfg)
            self.cp = CheckpointStore(self.conn)
            self.cp.finish_load(load_id, status, obs, notes)
        except Exception as exc:  # noqa: BLE001
            print(f"  [finish_load] could not record {status}: {str(exc)[:120]}", flush=True)

    def _observed(self) -> int:
        from .size_calibrator import dataset_size
        try:
            return dataset_size(self.conn)["total_bytes"]
        except Exception:
            try:
                self.conn.rollback()
            except Exception:
                pass
            return 0
