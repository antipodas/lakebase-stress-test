"""Operation library: op name -> executable SQL against the retail schema.

Each operation returns an OpResult with client-side latency. Operations use
parametrized SQL and honour key distribution (uniform/zipf) and hot keys.

Only curated OLTP operations here, no arbitrary destructive SQL. Deletes only
touch rows explicitly created as temporary by this benchmark.
"""
from __future__ import annotations

import random
import time

from benchmark.metrics import OpResult, classify_error


class KeyPicker:
    """Chooses entity ids with a configured distribution. Bounds come from the
    live dataset (approx row counts) so keys hit existing rows."""

    def __init__(self, bounds: dict, distribution: str = "uniform",
                 zipf_s: float = 1.2, hot_key_pct: float = 0.0, seed: int = 0) -> None:
        self.bounds = bounds            # {"products": N, "orders": N, ...}
        self.distribution = distribution
        self.zipf_s = zipf_s
        self.hot_key_pct = hot_key_pct
        self.rng = random.Random(seed)
        self.hot_pool = {k: max(1, int(v * 0.001)) for k, v in bounds.items()}  # top 0.1% are "hot"

    def pick(self, entity: str) -> int:
        n = max(1, self.bounds.get(entity, 1))
        if self.hot_key_pct and self.rng.random() < self.hot_key_pct:
            return self.rng.randint(1, self.hot_pool.get(entity, 1))
        if self.distribution == "zipf":
            # cheap zipf: sample rank via inverse power
            r = self.rng.random()
            rank = int(n ** (r ** self.zipf_s))
            return max(1, min(n, rank))
        return self.rng.randint(1, n)


# Temporary marker used so DELETE ops only remove benchmark-created rows.
TEMP_EVENT_SESSION = "benchmark-temp"


def _timed(fn):
    def wrapper(ctx, *a, **k):
        t0 = time.perf_counter()
        try:
            res = fn(ctx, *a, **k)
            res.latency_ms = (time.perf_counter() - t0) * 1000.0
            return res
        except Exception as exc:  # noqa: BLE001
            cls, sqlstate, msg = classify_error(exc)
            try:
                ctx.conn.rollback()
            except Exception:
                pass
            return OpResult(fn.__name__.replace("op_", ""), "", (time.perf_counter() - t0) * 1000.0,
                            ok=False, rolled_back=True, deadlock=(cls == "deadlock"),
                            timeout=(cls == "timeout"), sqlstate=sqlstate, error_class=cls)
    return wrapper


class OpContext:
    def __init__(self, conn, picker: KeyPicker):
        self.conn = conn
        self.picker = picker


# ---- read operations -------------------------------------------------------
@_timed
def op_point_read(ctx: OpContext):
    pid = ctx.picker.pick("products")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT product_id, name, base_price FROM retail_core.products WHERE product_id=%s", (pid,))
        cur.fetchone()
    return OpResult("point_read", "retail_core.products", 0.0, ok=True)


@_timed
def op_range_read(ctx: OpContext):
    cid = ctx.picker.pick("customers")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT order_id, order_ts, grand_total FROM retail_ops.orders "
                    "WHERE customer_id=%s ORDER BY order_ts DESC LIMIT 20", (cid,))
        cur.fetchall()
    return OpResult("range_read", "retail_ops.orders", 0.0, ok=True)


@_timed
def op_stock_lookup(ctx: OpContext):
    vid = ctx.picker.pick("product_variants")
    sid = ctx.picker.pick("stores")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT quantity, reserved FROM retail_ops.inventory "
                    "WHERE variant_id=%s AND store_id=%s LIMIT 1", (vid, sid))
        cur.fetchone()
    return OpResult("stock_lookup", "retail_ops.inventory", 0.0, ok=True)


@_timed
def op_active_promos(ctx: OpContext):
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT promotion_id FROM retail_core.promotions "
                    "WHERE is_active AND start_date<=now() AND end_date>=now() LIMIT 50")
        cur.fetchall()
    return OpResult("active_promos", "retail_core.promotions", 0.0, ok=True)


@_timed
def op_join_order_items(ctx: OpContext):
    oid = ctx.picker.pick("orders")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT o.order_id, i.variant_id, i.line_total "
                    "FROM retail_ops.orders o JOIN retail_ops.order_items i USING(order_id) "
                    "WHERE o.order_id=%s", (oid,))
        cur.fetchall()
    return OpResult("join_order_items", "retail_ops.orders", 0.0, ok=True)


@_timed
def op_range_time(ctx: OpContext):
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT order_id FROM retail_ops.orders "
                    "WHERE order_ts >= now() - interval '30 days' ORDER BY order_ts DESC LIMIT 100")
        cur.fetchall()
    return OpResult("range_time", "retail_ops.orders", 0.0, ok=True)


@_timed
def op_small_agg(ctx: OpContext):
    # BOUNDARY / non-OLTP: small bounded aggregate (marked in query catalog).
    sid = ctx.picker.pick("stores")
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT count(*), coalesce(sum(quantity),0) FROM retail_ops.inventory WHERE store_id=%s", (sid,))
        cur.fetchone()
    return OpResult("small_agg", "retail_ops.inventory", 0.0, ok=True)


@_timed
def op_read_hot(ctx: OpContext):
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT counter FROM retail_bench.benchmark_hot_keys "
                    "WHERE hot_key_id=%s", (ctx.picker.rng.randint(1, 500),))
        cur.fetchone()
    return OpResult("read_hot", "retail_bench.benchmark_hot_keys", 0.0, ok=True)


# ---- write operations ------------------------------------------------------
@_timed
def op_update_inventory(ctx: OpContext):
    iid = ctx.picker.pick("inventory")
    with ctx.conn.cursor() as cur:
        cur.execute("UPDATE retail_ops.inventory SET quantity=GREATEST(quantity-1,0), updated_at=now() "
                    "WHERE inventory_id=%s", (iid,))
        rows = cur.rowcount
    ctx.conn.commit()
    return OpResult("update_inventory", "retail_ops.inventory", 0.0, ok=True,
                    rows_affected=rows, committed=True)


@_timed
def op_update_status(ctx: OpContext):
    oid = ctx.picker.pick("orders")
    with ctx.conn.cursor() as cur:
        cur.execute("UPDATE retail_ops.orders SET status='shipped' WHERE order_id=%s", (oid,))
        rows = cur.rowcount
    ctx.conn.commit()
    return OpResult("update_status", "retail_ops.orders", 0.0, ok=True, rows_affected=rows, committed=True)


@_timed
def op_update_customer(ctx: OpContext):
    cid = ctx.picker.pick("customers")
    with ctx.conn.cursor() as cur:
        cur.execute("UPDATE retail_core.customers SET loyalty_points=loyalty_points+1 WHERE customer_id=%s", (cid,))
        rows = cur.rowcount
    ctx.conn.commit()
    return OpResult("update_customer", "retail_core.customers", 0.0, ok=True, rows_affected=rows, committed=True)


@_timed
def op_update_hot(ctx: OpContext):
    hid = ctx.picker.rng.randint(1, ctx.picker.hot_pool.get("product_variants", 1) or 1)
    with ctx.conn.cursor() as cur:
        cur.execute("UPDATE retail_bench.benchmark_hot_keys SET counter=counter+1, updated_at=now() "
                    "WHERE hot_key_id=%s", (hid,))
        rows = cur.rowcount
    ctx.conn.commit()
    return OpResult("update_hot", "retail_bench.benchmark_hot_keys", 0.0, ok=True, rows_affected=rows, committed=True)


@_timed
def op_insert_event(ctx: OpContext):
    """Insert a customer_event flagged temporary (session marker) so it can be
    safely deleted by delete_temp."""
    cid = ctx.picker.pick("customers")
    import json as _json
    with ctx.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO retail_ops.customer_events "
            "(event_id, customer_id, event_type, product_id, session_id, occurred_at, payload) "
            "VALUES ((SELECT COALESCE(MAX(event_id),0)+1+floor(random()*1e9)::bigint FROM retail_ops.customer_events), "
            "%s,'view',%s,%s,now(),%s)",
            (cid, ctx.picker.pick("products"), TEMP_EVENT_SESSION, _json.dumps({"src": "bench"})))
    ctx.conn.commit()
    return OpResult("insert_event", "retail_ops.customer_events", 0.0, ok=True, rows_affected=1, committed=True)


@_timed
def op_delete_temp(ctx: OpContext):
    """Delete a small batch of benchmark-created temp events ONLY."""
    with ctx.conn.cursor() as cur:
        cur.execute("DELETE FROM retail_ops.customer_events WHERE ctid IN "
                    "(SELECT ctid FROM retail_ops.customer_events WHERE session_id=%s LIMIT 5)",
                    (TEMP_EVENT_SESSION,))
        rows = cur.rowcount
    ctx.conn.commit()
    return OpResult("delete_temp", "retail_ops.customer_events", 0.0, ok=True, rows_affected=rows, committed=True)


@_timed
def op_checkout_tx(ctx: OpContext, rollback_rate: float = 0.05):
    """Multi-table checkout transaction: reserve stock, create order + items,
    record payment, update stock. Controlled rollback rate for realism."""
    cid = ctx.picker.pick("customers")
    sid = ctx.picker.pick("stores")
    iid = ctx.picker.pick("inventory")
    import json as _json
    conn = ctx.conn
    prev_auto = conn.autocommit
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            # reserve stock (row lock)
            cur.execute("SELECT quantity FROM retail_ops.inventory WHERE inventory_id=%s FOR UPDATE", (iid,))
            cur.fetchone()
            # create order
            cur.execute(
                "INSERT INTO retail_ops.orders (order_id, customer_id, store_id, channel, status, order_ts, "
                "currency, subtotal, discount_total, tax_total, grand_total, metadata) VALUES "
                "((SELECT COALESCE(MAX(order_id),0)+1+floor(random()*1e9)::bigint FROM retail_ops.orders), "
                "%s,%s,'app','created',now(),'EUR',50,0,10.5,60.5,%s) RETURNING order_id",
                (cid, sid, _json.dumps({"src": "bench"})))
            oid = cur.fetchone()[0]
            # create line
            cur.execute(
                "INSERT INTO retail_ops.order_items (order_item_id, order_id, variant_id, quantity, unit_price, discount, line_total) "
                "VALUES ((SELECT COALESCE(MAX(order_item_id),0)+1+floor(random()*1e9)::bigint FROM retail_ops.order_items), "
                "%s,%s,1,50,0,50)", (oid, ctx.picker.pick("product_variants")))
            # payment
            cur.execute(
                "INSERT INTO retail_ops.payments (payment_id, order_id, method, amount, currency, auth_status, processed_at) "
                "VALUES ((SELECT COALESCE(MAX(payment_id),0)+1+floor(random()*1e9)::bigint FROM retail_ops.payments), "
                "%s,'card',60.5,'EUR','authorized',now())", (oid,))
            # update stock
            cur.execute("UPDATE retail_ops.inventory SET quantity=GREATEST(quantity-1,0) WHERE inventory_id=%s", (iid,))
        if ctx.picker.rng.random() < rollback_rate:
            conn.rollback()
            return OpResult("checkout_tx", "retail_ops.orders", 0.0, ok=True, rolled_back=True)
        conn.commit()
        return OpResult("checkout_tx", "retail_ops.orders", 0.0, ok=True, rows_affected=4, committed=True)
    finally:
        conn.autocommit = prev_auto


# Aliases used by mixed profiles (select/update/insert).
OP_TABLE = {
    "point_read": op_point_read, "range_read": op_range_read, "stock_lookup": op_stock_lookup,
    "active_promos": op_active_promos, "join_order_items": op_join_order_items,
    "range_time": op_range_time, "small_agg": op_small_agg, "read_hot": op_read_hot,
    "maintenance": op_active_promos,
    "select": op_point_read, "update": op_update_inventory, "insert": op_insert_event,
    "insert_order": op_checkout_tx, "insert_item": op_insert_event,
    "update_inventory": op_update_inventory, "update_status": op_update_status,
    "update_customer": op_update_customer, "insert_event": op_insert_event,
    "delete_temp": op_delete_temp, "insert_row": op_insert_event, "update_row": op_update_inventory,
    "checkout_tx": op_checkout_tx, "update_hot": op_update_hot,
    "single_insert": op_insert_event, "multirow_insert": op_insert_event,
    "copy_insert": op_insert_event, "batch_update": op_update_inventory,
}
