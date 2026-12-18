"""Deterministic synthetic retail data generator.

Produces rows table-by-table from the master seed, loads them via Postgres
COPY in bounded batches with checkpoints, backpressure and resume. It calibrates
physical size against the byte target and tops up with clearly-labelled
calibration payload only when needed.

Loading method: COPY (fastest + reproducible). Multi-row INSERT and parametrized
INSERT paths exist in the benchmark engine for method comparison (scenario G).

Usage (module):
    from generator.generator import Generator
    gen = Generator(cfg, conn)
    gen.run(load_id="...", launched_by="...", cancel=lambda: False, progress_cb=...)
"""
from __future__ import annotations

import datetime as dt
import io
import json
import uuid
from dataclasses import dataclass
from typing import Callable, Iterator

import numpy as np

from stresslab.config import Config
from .checkpoints import CheckpointStore
from .data_profiles import (Cardinalities, DeterministicRNG, SeasonalClock,
                            VOCAB, ZipfSelector, null_mask, variable_text)
from .size_calibrator import Calibrator, dataset_size


# Order matters: masters before facts (FK dependencies).
GENERATION_ORDER = [
    "brands", "regions", "suppliers", "categories", "warehouses", "stores",
    "customers", "products", "product_variants", "promotions",
    "inventory", "inventory_movements", "orders", "order_items", "payments",
    "shipments", "returns", "customer_events", "product_reviews", "store_events",
    "benchmark_hot_keys",
    # calibration payload last, sized to close the gap
    "benchmark_payloads",
]

QUALIFIED = {
    "brands": "retail_core.brands", "regions": "retail_core.regions",
    "suppliers": "retail_core.suppliers", "categories": "retail_core.categories",
    "warehouses": "retail_core.warehouses", "stores": "retail_core.stores",
    "customers": "retail_core.customers", "products": "retail_core.products",
    "product_variants": "retail_core.product_variants",
    "promotions": "retail_core.promotions",
    "inventory": "retail_ops.inventory",
    "inventory_movements": "retail_ops.inventory_movements",
    "orders": "retail_ops.orders", "order_items": "retail_ops.order_items",
    "payments": "retail_ops.payments", "shipments": "retail_ops.shipments",
    "returns": "retail_ops.returns", "customer_events": "retail_ops.customer_events",
    "product_reviews": "retail_ops.product_reviews",
    "store_events": "retail_ops.store_events",
    "benchmark_hot_keys": "retail_bench.benchmark_hot_keys",
    "benchmark_payloads": "retail_bench.benchmark_payloads",
}


@dataclass
class Progress:
    table: str
    batch: int
    rows_written: int
    total_bytes_observed: int
    within_tolerance: bool
    message: str = ""


def _copy_rows(conn, qualified: str, columns: list[str], rows: Iterator[tuple]) -> int:
    """COPY a batch of rows into a table. Returns rows written."""
    n = 0
    cols = ", ".join(columns)
    with conn.cursor() as cur:
        with cur.copy(f"COPY {qualified} ({cols}) FROM STDIN") as cp:
            for r in rows:
                cp.write_row(r)
                n += 1
    return n


class Generator:
    def __init__(self, cfg: Config, conn) -> None:
        self.cfg = cfg
        self.conn = conn
        self.cp = CheckpointStore(conn)
        self.calib = Calibrator(cfg, conn)
        self.batch = int(cfg.loader["batch_rows"])
        self.seed = cfg.master_seed
        tw = cfg.dataset["time_window"]
        seas = cfg.dataset.get("seasonality", {})
        self.clock = SeasonalClock(
            start=dt.date.fromisoformat(tw["start"]),
            end=dt.date.fromisoformat(tw["end"]),
            sales_periods=seas.get("sales_periods", []),
            peak_multiplier=seas.get("peak_multiplier", 4.0),
        )
        self.null_rate = float(cfg.seed["null_rate_default"])
        self.txt_range = cfg.seed["text_size_bytes_range"]
        self.json_range = cfg.seed["jsonb_size_bytes_range"]
        self.card = self._plan_cardinalities()

    # ---- sizing plan -------------------------------------------------------
    def _plan_cardinalities(self) -> Cardinalities:
        """Scale base cardinalities so the estimated size ~ target.

        Uses fallback bytes/row for a first estimate; the calibrator refines
        during the run. Factor is derived from target vs the base full plan.
        """
        base = Cardinalities()
        from .size_calibrator import FALLBACK_ROW_BYTES
        # Estimate bytes of the base "full" plan (excluding calibration payload).
        # Fallback row bytes are heap-only; indexes add materially on top (observed
        # ~30-40% of heap on the fact tables). Inflate the estimate so functional
        # data does NOT overshoot the target once indexes are built.
        INDEX_OVERHEAD = 1.4
        est = 0
        for name in GENERATION_ORDER:
            if name == "benchmark_payloads":
                continue
            q = QUALIFIED[name]
            rows = getattr(base, name, 0)
            est += rows * FALLBACK_ROW_BYTES.get(q, 60)
        est = int(est * INDEX_OVERHEAD)
        # Aim functional data at ~70% of target so the calibration payload has
        # real headroom to converge to within tolerance (rather than overshoot).
        functional_target = int(self.cfg.target_bytes * 0.70)
        factor = functional_target / est if est else 1.0
        return base.scaled(factor)

    # ---- generation dispatch ----------------------------------------------
    def run(self, load_id: str | None = None, launched_by: str = "system",
            cancel: Callable[[], bool] = lambda: False,
            progress_cb: Callable[[Progress], None] | None = None,
            on_functional_complete: Callable[[], None] | None = None) -> dict:
        """Generate all data. ``on_functional_complete`` fires after every
        functional/domain table is loaded but BEFORE the calibration payload, 
        this is where indexes should be built, so calibration accounts for
        index size and the final total lands within tolerance (not +overhead)."""
        load_id = load_id or f"load-{uuid.uuid4().hex[:12]}"
        self.cp.start_load(load_id, self.cfg.mode.value, self.cfg.target_bytes,
                           launched_by, self.seed)
        try:
            for name in GENERATION_ORDER:
                if cancel():
                    self.cp.finish_load(load_id, "cancelled", self._observed(),
                                        "cancelled by user")
                    return self.calib.report()
                if name == "benchmark_payloads":
                    # Build indexes now so their size is included in calibration.
                    if on_functional_complete:
                        on_functional_complete()
                    self._generate_calibration_payload(load_id, cancel, progress_cb)
                else:
                    self._generate_table(name, load_id, cancel, progress_cb)
            obs = self._observed()
            self.cp.finish_load(load_id, "done", obs)
        except Exception as exc:  # noqa: BLE001, record and re-raise
            try:
                self.conn.rollback()
            except Exception:
                pass
            self.cp.finish_load(load_id, "failed", self._observed(), str(exc)[:400])
            raise
        return self.calib.report()

    def _observed(self) -> int:
        try:
            return dataset_size(self.conn)["total_bytes"]
        except Exception:
            try:
                self.conn.rollback()
            except Exception:
                pass
            return 0

    def _emit(self, cb, table, batch, rows, msg=""):
        if cb:
            obs = self._observed()
            cb(Progress(table, batch, rows, obs, self.calib.within_tolerance(obs), msg))

    def _generate_table(self, name: str, load_id: str,
                        cancel: Callable[[], bool], cb) -> None:
        total = getattr(self.card, name)
        q = QUALIFIED[name]
        prog = self.cp.progress(load_id, name)
        start_batch = prog.last_batch + 1
        done_rows = prog.rows_written
        builder = getattr(self, f"_build_{name}")
        rng = DeterministicRNG(self.seed, name)
        batch_idx = start_batch
        while done_rows < total:
            if cancel():
                return
            n = min(self.batch, total - done_rows)
            # Reseed per batch by its start offset so a RESUMED load produces
            # byte-identical rows to a clean single-pass load (determinism).
            rng.reseed_for_offset(done_rows)
            columns, rows = builder(rng, done_rows, n)
            written = _copy_rows(self.conn, q, columns, rows)
            self.conn.commit()
            done_rows += written
            self.cp.record_batch(load_id, name, batch_idx, done_rows,
                                 done_rows * 60, done_rows)
            if batch_idx % 10 == 0:
                self._emit(cb, name, batch_idx, done_rows)
            batch_idx += 1
        self._emit(cb, name, batch_idx, done_rows, "table complete")

    def _generate_calibration_payload(self, load_id, cancel, cb) -> None:
        """Top up with clearly-labelled payload until within tolerance."""
        rng = DeterministicRNG(self.seed, "benchmark_payloads")
        prog = self.cp.progress(load_id, "benchmark_payloads")
        batch_idx = prog.last_batch + 1
        written_total = prog.rows_written
        obs = self._observed()
        # Stop once we are within tolerance (from below). Shrink batches as we
        # approach the target so the final top-up doesn't overshoot.
        target = self.cfg.target_bytes
        tol_bytes = target * (self.cfg.tolerance_pct / 100.0)
        while obs < target - tol_bytes:
            if cancel():
                return
            remaining = self.calib.remaining_bytes(obs)
            need = self.calib.calibration_rows_needed(remaining)
            # cap each batch to at most half the remaining gap's worth of rows to
            # avoid overshoot; and never exceed the configured batch size.
            rows_needed = max(1, min(self.batch, need // 2 if need > 4 else need))
            rng.reseed_for_offset(written_total)  # resume-stable determinism
            columns, rows = self._build_benchmark_payloads(rng, written_total, rows_needed)
            written = _copy_rows(self.conn, "retail_bench.benchmark_payloads", columns, rows)
            self.conn.commit()
            written_total += written
            obs = self._observed()
            self.cp.record_batch(load_id, "benchmark_payloads", batch_idx,
                                 written_total, obs, written_total)
            self._emit(cb, "benchmark_payloads", batch_idx, written_total,
                       f"calibrating: {obs/1024**3:.2f} GiB")
            batch_idx += 1
            if written == 0:
                break

    # ---- per-table row builders (deterministic) ----------------------------
    # Each returns (columns, iterator-of-tuples). offset = rows already written.

    def _build_brands(self, rng, off, n):
        cols = ["brand_id", "name", "concept", "launched_year", "is_active", "attributes"]
        def gen():
            for i in range(off, off + n):
                yield (i + 1, f"Concept {i+1}", rng.py.choice(VOCAB["families"]),
                       int(rng.py.randint(1985, 2020)), True,
                       json.dumps({"tier": rng.py.choice(["premium", "mass", "value"])}))
        return cols, gen()

    def _build_regions(self, rng, off, n):
        cols = ["region_id", "country_id", "name", "macro_region"]
        def gen():
            for i in range(off, off + n):
                yield (i + 1, rng.py.randint(1, 10), f"Region {i+1}",
                       rng.py.choice(["EMEA", "APAC", "AMER"]))
        return cols, gen()

    def _build_suppliers(self, rng, off, n):
        cols = ["supplier_id", "name", "country_id", "lead_time_days", "reliability", "attributes"]
        def gen():
            for i in range(off, off + n):
                yield (i + 1, f"Supplier {i+1}", rng.py.randint(1, 10),
                       rng.py.randint(3, 60), round(rng.py.uniform(0.8, 0.999), 3),
                       json.dumps({"iso": rng.py.choice([9001, 14001])}))
        return cols, gen()

    def _build_categories(self, rng, off, n):
        cols = ["category_id", "parent_id", "name", "level", "path"]
        def gen():
            for i in range(off, off + n):
                cid = i + 1
                parent = None if cid <= 20 else rng.py.randint(1, min(cid - 1, 20))
                fam = rng.py.choice(VOCAB["families"])
                yield (cid, parent, f"{fam} {cid}", 1 if parent is None else 2,
                       f"{fam.lower()}/{cid}")
        return cols, gen()

    def _build_warehouses(self, rng, off, n):
        cols = ["warehouse_id", "code", "region_id", "name", "capacity_units", "latitude", "longitude", "is_active"]
        def gen():
            for i in range(off, off + n):
                yield (i + 1, f"WH{i+1:04d}", rng.py.randint(1, self.card.regions),
                       f"Warehouse {i+1}", rng.py.randint(100000, 5000000),
                       round(rng.py.uniform(-60, 60), 6), round(rng.py.uniform(-160, 160), 6), True)
        return cols, gen()

    def _build_stores(self, rng, off, n):
        cols = ["store_id", "code", "brand_id", "region_id", "store_type", "name",
                "opened_date", "sqm", "latitude", "longitude", "is_active", "attributes"]
        def gen():
            for i in range(off, off + n):
                sid = i + 1
                yield (sid, f"ST{sid:06d}", rng.py.randint(1, self.card.brands),
                       rng.py.randint(1, self.card.regions),
                       rng.py.choice(VOCAB["store_types"]), f"Store {sid}",
                       dt.date(rng.py.randint(1995, 2024), rng.py.randint(1, 12), rng.py.randint(1, 28)),
                       rng.py.randint(120, 4000), round(rng.py.uniform(-60, 60), 6),
                       round(rng.py.uniform(-160, 160), 6), True,
                       json.dumps({"mall": rng.py.random() < 0.4}))
        return cols, gen()

    def _build_customers(self, rng, off, n):
        cols = ["customer_id", "segment_id", "country_id", "synthetic_handle",
                "signup_date", "loyalty_points", "marketing_opt_in", "attributes"]
        seg = rng.np.integers(1, 6, size=n)
        ctry = rng.np.integers(1, 11, size=n)
        pts = rng.np.integers(0, 5000, size=n)
        opt = rng.np.random(n) < 0.6
        def gen():
            for j in range(n):
                cid = off + j + 1
                yield (cid, int(seg[j]), int(ctry[j]), f"cust_{cid:012d}",
                       dt.date(rng.py.randint(2015, 2025), rng.py.randint(1, 12), rng.py.randint(1, 28)),
                       int(pts[j]), bool(opt[j]),
                       json.dumps({"pref_channel": rng.py.choice(VOCAB["channels"])}))
        return cols, gen()

    def _build_products(self, rng, off, n):
        cols = ["product_id", "brand_id", "category_id", "supplier_id", "name",
                "family", "season", "base_price", "currency", "launch_date",
                "is_active", "description", "attributes"]
        def gen():
            for j in range(n):
                pid = off + j + 1
                fam = rng.py.choice(VOCAB["families"])
                yield (pid, rng.py.randint(1, self.card.brands),
                       rng.py.randint(1, self.card.categories),
                       rng.py.randint(1, self.card.suppliers),
                       f"{fam} Item {pid}", fam, rng.py.choice(VOCAB["seasons"]),
                       round(rng.py.uniform(5.95, 299.0), 2), "EUR",
                       dt.date(rng.py.randint(2020, 2025), rng.py.randint(1, 12), rng.py.randint(1, 28)),
                       rng.py.random() < 0.85,
                       variable_text(rng.py, self.txt_range[0], self.txt_range[1]),
                       json.dumps({"fit": rng.py.choice(["slim", "regular", "relaxed"]),
                                   "care": rng.py.choice(["machine", "hand", "dry"])}))
        return cols, gen()

    def _build_product_variants(self, rng, off, n):
        cols = ["variant_id", "product_id", "sku", "color", "size", "material",
                "weight_grams", "price_delta", "is_active"]
        def gen():
            for j in range(n):
                vid = off + j + 1
                pid = (vid % self.card.products) + 1
                yield (vid, pid, f"SKU-{vid:012d}", rng.py.choice(VOCAB["colors"]),
                       rng.py.choice(VOCAB["sizes"]), rng.py.choice(VOCAB["materials"]),
                       rng.py.randint(80, 1500), round(rng.py.uniform(-10, 30), 2),
                       rng.py.random() < 0.9)
        return cols, gen()

    def _build_promotions(self, rng, off, n):
        cols = ["promotion_id", "name", "promo_type", "value", "start_date", "end_date", "rules", "is_active"]
        def gen():
            for i in range(off, off + n):
                y = rng.py.randint(2021, 2025); m = rng.py.randint(1, 12)
                start = dt.date(y, m, 1); end = dt.date(y, m, 28)
                yield (i + 1, f"Campaign {i+1}", rng.py.choice(["percent", "fixed", "bogo"]),
                       round(rng.py.uniform(5, 50), 3), start, end,
                       json.dumps({"min_items": rng.py.randint(1, 3)}), rng.py.random() < 0.3)
        return cols, gen()

    def _build_inventory(self, rng, off, n):
        cols = ["inventory_id", "variant_id", "store_id", "warehouse_id",
                "quantity", "reserved", "reorder_point", "updated_at"]
        vids = rng.np.integers(1, self.card.product_variants + 1, size=n)
        sids = rng.np.integers(1, self.card.stores + 1, size=n)
        whs = rng.np.integers(1, self.card.warehouses + 1, size=n)
        qty = rng.np.integers(0, 500, size=n)
        def gen():
            for j in range(n):
                iid = off + j + 1
                yield (iid, int(vids[j]), int(sids[j]), int(whs[j]),
                       int(qty[j]), int(rng.py.randint(0, 20)), int(rng.py.randint(5, 50)),
                       dt.datetime.utcnow())
        return cols, gen()

    def _build_inventory_movements(self, rng, off, n):
        cols = ["movement_id", "variant_id", "from_location", "to_location",
                "movement_type", "quantity", "occurred_at", "reference"]
        vids = rng.np.integers(1, self.card.product_variants + 1, size=n)
        ts = self.clock.sample(rng.np, n)
        def gen():
            for j in range(n):
                mid = off + j + 1
                yield (mid, int(vids[j]),
                       f"warehouse:{rng.py.randint(1, self.card.warehouses)}",
                       f"store:{rng.py.randint(1, self.card.stores)}",
                       rng.py.choice(["inbound", "outbound", "transfer", "adjustment"]),
                       rng.py.randint(1, 200), dt.datetime.utcfromtimestamp(int(ts[j])),
                       f"REF{mid:010d}")
        return cols, gen()

    def _build_orders(self, rng, off, n):
        cols = ["order_id", "customer_id", "store_id", "channel", "status",
                "order_ts", "currency", "subtotal", "discount_total", "tax_total",
                "grand_total", "promotion_id", "metadata"]
        cust = ZipfSelector(self.card.customers, self.cfg.seed["zipf_s"], rng.np).pick(n) + 1
        stores = rng.np.integers(1, self.card.stores + 1, size=n)
        ts = self.clock.sample(rng.np, n)
        subtotal = np.round(rng.np.uniform(10, 500, size=n), 2)
        def gen():
            for j in range(n):
                oid = off + j + 1
                sub = float(subtotal[j]); disc = round(sub * rng.py.uniform(0, 0.3), 2)
                tax = round((sub - disc) * 0.21, 2)
                yield (oid, int(cust[j]), int(stores[j]),
                       rng.py.choice(VOCAB["channels"]), rng.py.choice(VOCAB["order_status"]),
                       dt.datetime.utcfromtimestamp(int(ts[j])), "EUR", sub, disc, tax,
                       round(sub - disc + tax, 2),
                       rng.py.randint(1, self.card.promotions) if rng.py.random() < 0.2 else None,
                       json.dumps({"device": rng.py.choice(["ios", "android", "web", "pos"])}))
        return cols, gen()

    def _build_order_items(self, rng, off, n):
        cols = ["order_item_id", "order_id", "variant_id", "quantity", "unit_price", "discount", "line_total"]
        oids = rng.np.integers(1, self.card.orders + 1, size=n)
        vids = rng.np.integers(1, self.card.product_variants + 1, size=n)
        def gen():
            for j in range(n):
                oiid = off + j + 1
                qy = rng.py.randint(1, 5); price = round(rng.py.uniform(5, 250), 2)
                disc = round(price * rng.py.uniform(0, 0.25), 2)
                yield (oiid, int(oids[j]), int(vids[j]), qy, price, disc,
                       round((price - disc) * qy, 2))
        return cols, gen()

    def _build_payments(self, rng, off, n):
        cols = ["payment_id", "order_id", "method", "amount", "currency", "auth_status", "processed_at", "provider_ref"]
        oids = rng.np.integers(1, self.card.orders + 1, size=n)
        ts = self.clock.sample(rng.np, n)
        def gen():
            for j in range(n):
                pid = off + j + 1
                yield (pid, int(oids[j]), rng.py.choice(VOCAB["pay_methods"]),
                       round(rng.py.uniform(10, 600), 2), "EUR",
                       rng.py.choice(VOCAB["pay_status"]),
                       dt.datetime.utcfromtimestamp(int(ts[j])), f"PAY{pid:012d}")
        return cols, gen()

    def _build_shipments(self, rng, off, n):
        cols = ["shipment_id", "order_id", "carrier", "tracking_number", "status", "shipped_at", "delivered_at", "dest_region_id"]
        oids = rng.np.integers(1, self.card.orders + 1, size=n)
        ts = self.clock.sample(rng.np, n)
        def gen():
            for j in range(n):
                sid = off + j + 1
                shipped = dt.datetime.utcfromtimestamp(int(ts[j]))
                delivered = shipped + dt.timedelta(days=rng.py.randint(1, 10))
                yield (sid, int(oids[j]), rng.py.choice(VOCAB["carriers"]),
                       f"TRK{sid:012d}", rng.py.choice(VOCAB["ship_status"]),
                       shipped, delivered if rng.py.random() < 0.8 else None,
                       rng.py.randint(1, self.card.regions))
        return cols, gen()

    def _build_returns(self, rng, off, n):
        cols = ["return_id", "order_id", "order_item_id", "reason", "quantity", "refund_amount", "requested_at", "status"]
        oids = rng.np.integers(1, self.card.orders + 1, size=n)
        ts = self.clock.sample(rng.np, n)
        def gen():
            for j in range(n):
                rid = off + j + 1
                yield (rid, int(oids[j]), None, rng.py.choice(VOCAB["return_reasons"]),
                       rng.py.randint(1, 3), round(rng.py.uniform(5, 200), 2),
                       dt.datetime.utcfromtimestamp(int(ts[j])),
                       rng.py.choice(["requested", "approved", "received", "refunded"]))
        return cols, gen()

    def _build_customer_events(self, rng, off, n):
        cols = ["event_id", "customer_id", "event_type", "product_id", "session_id", "occurred_at", "payload"]
        cust = ZipfSelector(self.card.customers, self.cfg.seed["zipf_s"], rng.np).pick(n) + 1
        ts = self.clock.sample(rng.np, n)
        prod = rng.np.integers(1, self.card.products + 1, size=n)
        nulls = null_mask(rng.np, n, self.null_rate)
        def gen():
            for j in range(n):
                eid = off + j + 1
                yield (eid, int(cust[j]), rng.py.choice(VOCAB["event_types"]),
                       None if nulls[j] else int(prod[j]),
                       f"sess_{rng.py.randint(0, 10**9):09d}",
                       dt.datetime.utcfromtimestamp(int(ts[j])),
                       json.dumps({"ref": rng.py.choice(["email", "organic", "ad", "direct"]),
                                   "dwell_ms": rng.py.randint(200, 60000)}))
        return cols, gen()

    def _build_product_reviews(self, rng, off, n):
        cols = ["review_id", "product_id", "customer_id", "rating", "title", "body", "created_at", "helpful_votes"]
        prod = rng.np.integers(1, self.card.products + 1, size=n)
        cust = rng.np.integers(1, self.card.customers + 1, size=n)
        rating = rng.np.integers(1, 6, size=n)
        ts = self.clock.sample(rng.np, n)
        def gen():
            for j in range(n):
                rid = off + j + 1
                yield (rid, int(prod[j]), int(cust[j]), int(rating[j]),
                       variable_text(rng.py, 10, 60),
                       variable_text(rng.py, self.txt_range[0], self.txt_range[1]),
                       dt.datetime.utcfromtimestamp(int(ts[j])), rng.py.randint(0, 500))
        return cols, gen()

    def _build_store_events(self, rng, off, n):
        cols = ["store_event_id", "store_id", "event_type", "occurred_at", "details"]
        sids = rng.np.integers(1, self.card.stores + 1, size=n)
        ts = self.clock.sample(rng.np, n)
        def gen():
            for j in range(n):
                seid = off + j + 1
                yield (seid, int(sids[j]), rng.py.choice(VOCAB["store_events"]),
                       dt.datetime.utcfromtimestamp(int(ts[j])),
                       json.dumps({"staff": rng.py.randint(1, 30)}))
        return cols, gen()

    def _build_benchmark_hot_keys(self, rng, off, n):
        cols = ["hot_key_id", "entity_type", "entity_id", "weight", "counter", "updated_at"]
        def gen():
            for i in range(off, off + n):
                yield (i + 1, rng.py.choice(["variant", "store", "product"]),
                       rng.py.randint(1, 1000), round(1.0 / (i + 1) ** self.cfg.seed["zipf_s"], 6),
                       0, dt.datetime.utcnow())
        return cols, gen()

    def _build_benchmark_payloads(self, rng, off, n):
        cols = ["payload_id", "bucket", "filler_text", "filler_jsonb", "filler_bytes", "created_at"]
        def gen():
            for i in range(off, off + n):
                # Wide, controlled rows to reach target size (LABELLED payload).
                txt = variable_text(rng.py, 400, 1200)
                blob = rng.py.randbytes(rng.py.randint(500, 1500)) if hasattr(rng.py, "randbytes") \
                    else bytes(rng.py.getrandbits(8) for _ in range(800))
                yield (i + 1, rng.py.randint(0, 100), txt,
                       json.dumps({"k": [rng.py.randint(0, 10**6) for _ in range(20)]}),
                       blob, dt.datetime.utcnow())
        return cols, gen()
