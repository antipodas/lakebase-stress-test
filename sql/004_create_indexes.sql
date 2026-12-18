-- =============================================================================
-- 004, Indexes (run AFTER bulk load for speed; via psql on `retail_stress`)
-- =============================================================================
-- Supports the OLTP access patterns exercised by the workload scenarios:
-- point lookups, SKU/store stock, customer order history, status filters,
-- time-range queries. Composite indexes match multi-column predicates.
-- Idempotent.
-- =============================================================================

-- ---- core ----
CREATE UNIQUE INDEX IF NOT EXISTS ux_variants_sku          ON retail_core.product_variants (sku);
CREATE INDEX IF NOT EXISTS ix_variants_product             ON retail_core.product_variants (product_id);
CREATE INDEX IF NOT EXISTS ix_products_brand_cat           ON retail_core.products (brand_id, category_id);
CREATE INDEX IF NOT EXISTS ix_products_active              ON retail_core.products (is_active) WHERE is_active;
CREATE INDEX IF NOT EXISTS ix_stores_region               ON retail_core.stores (region_id);
CREATE INDEX IF NOT EXISTS ix_customers_segment           ON retail_core.customers (segment_id);
CREATE INDEX IF NOT EXISTS ix_promotions_active           ON retail_core.promotions (is_active, start_date, end_date);

-- ---- ops: inventory ----
CREATE INDEX IF NOT EXISTS ix_inventory_variant_store      ON retail_ops.inventory (variant_id, store_id);
CREATE INDEX IF NOT EXISTS ix_inventory_store              ON retail_ops.inventory (store_id);
CREATE INDEX IF NOT EXISTS ix_inventory_warehouse          ON retail_ops.inventory (warehouse_id);
CREATE INDEX IF NOT EXISTS ix_invmov_variant_time          ON retail_ops.inventory_movements (variant_id, occurred_at);

-- ---- ops: orders ----
CREATE INDEX IF NOT EXISTS ix_orders_customer_ts           ON retail_ops.orders (customer_id, order_ts DESC);
CREATE INDEX IF NOT EXISTS ix_orders_store_ts              ON retail_ops.orders (store_id, order_ts DESC);
CREATE INDEX IF NOT EXISTS ix_orders_status               ON retail_ops.orders (status);
CREATE INDEX IF NOT EXISTS ix_orders_ts                   ON retail_ops.orders (order_ts);
CREATE INDEX IF NOT EXISTS ix_order_items_order            ON retail_ops.order_items (order_id);
CREATE INDEX IF NOT EXISTS ix_order_items_variant          ON retail_ops.order_items (variant_id);
CREATE INDEX IF NOT EXISTS ix_payments_order               ON retail_ops.payments (order_id);
CREATE INDEX IF NOT EXISTS ix_payments_status             ON retail_ops.payments (auth_status);

-- ---- ops: logistics ----
CREATE INDEX IF NOT EXISTS ix_shipments_order              ON retail_ops.shipments (order_id);
CREATE INDEX IF NOT EXISTS ix_shipments_status            ON retail_ops.shipments (status);
CREATE INDEX IF NOT EXISTS ix_returns_order                ON retail_ops.returns (order_id);

-- ---- ops: behaviour (event-heavy; time-partition-friendly indexes) ----
CREATE INDEX IF NOT EXISTS ix_custevents_customer_time     ON retail_ops.customer_events (customer_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_custevents_time              ON retail_ops.customer_events (occurred_at);
CREATE INDEX IF NOT EXISTS ix_reviews_product              ON retail_ops.product_reviews (product_id);
CREATE INDEX IF NOT EXISTS ix_storeevents_store_time       ON retail_ops.store_events (store_id, occurred_at DESC);

-- ---- bench ----
CREATE INDEX IF NOT EXISTS ix_payloads_bucket              ON retail_bench.benchmark_payloads (bucket);
CREATE INDEX IF NOT EXISTS ix_hotkeys_entity               ON retail_bench.benchmark_hot_keys (entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_checkpoints_load             ON retail_bench.benchmark_checkpoints (load_id, table_name);
