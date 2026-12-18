-- =============================================================================
-- 006, Seed reference data (via psql on `retail_stress`)
-- =============================================================================
-- Small, fixed, deterministic reference rows. Bulk dimensions (customers,
-- products, ...) are produced by the generator. These are stable enumerations.
-- Idempotent via ON CONFLICT.
-- =============================================================================

INSERT INTO retail_core.customer_segments (segment_id, name, description, discount_rate) VALUES
  (1, 'New',        'First-time or recent signup',        0.000),
  (2, 'Standard',   'Regular shopper',                    0.000),
  (3, 'Loyal',      'Repeat high-frequency shopper',      0.050),
  (4, 'VIP',        'Top-tier spender',                   0.100),
  (5, 'Lapsed',     'Previously active, now dormant',     0.000)
ON CONFLICT (segment_id) DO NOTHING;

INSERT INTO retail_core.countries (country_id, iso_code, name, currency, timezone) VALUES
  (1,'ES','Spain','EUR','Europe/Madrid'),
  (2,'FR','France','EUR','Europe/Paris'),
  (3,'DE','Germany','EUR','Europe/Berlin'),
  (4,'IT','Italy','EUR','Europe/Rome'),
  (5,'PT','Portugal','EUR','Europe/Lisbon'),
  (6,'GB','United Kingdom','GBP','Europe/London'),
  (7,'US','United States','USD','America/New_York'),
  (8,'MX','Mexico','MXN','America/Mexico_City'),
  (9,'JP','Japan','JPY','Asia/Tokyo'),
  (10,'CN','China','CNY','Asia/Shanghai')
ON CONFLICT (country_id) DO NOTHING;

-- Workload profiles (versioned declarative configs), seeded so the app has
-- ready-to-run profiles immediately. Full definitions maintained in
-- benchmark/profiles.py; this is a discoverable registry copy.
INSERT INTO retail_bench.benchmark_workload_profiles (profile_id, version, description, definition) VALUES
  ('baseline',       1, 'Single connection, mixed OLTP point ops + short checkout tx',
     '{"concurrency":1,"ops":{"point_read":0.4,"range_read":0.2,"insert":0.1,"update":0.1,"delete":0.05,"checkout":0.15}}'),
  ('read_heavy',     1, '95% selects / 5% maintenance',
     '{"ops":{"point_read":0.6,"range_read":0.25,"active_promos":0.1,"maintenance":0.05}}'),
  ('mixed_70_20_10', 1, 'Mixed retail 70 select / 20 update / 10 insert',
     '{"ops":{"select":0.7,"update":0.2,"insert":0.1}}'),
  ('write_heavy',    1, 'Order/line/inventory writes + events',
     '{"ops":{"insert_order":0.3,"insert_item":0.25,"update_inventory":0.2,"insert_event":0.15,"update_status":0.1}}'),
  ('checkout_tx',    1, 'Multi-table checkout transaction with controlled rollback rate',
     '{"rollback_rate":0.05,"stages":["select_stock","reserve","create_order","create_items","payment","update_stock"]}'),
  ('hot_keys',       1, 'Zipf contention on a small set of hot SKUs/stores',
     '{"distribution":"zipf","zipf_s":1.2,"ops":{"update_hot":0.8,"read_hot":0.2}}')
ON CONFLICT (profile_id, version) DO NOTHING;

-- Query catalog, the representative queries surfaced in the Query Explorer.
INSERT INTO retail_results.test_query_catalog (query_key, query_type, table_name, access_pattern, is_oltp, logical_sql, description) VALUES
  ('point_product',   'point', 'retail_core.products',        'PK lookup',              TRUE,
     'SELECT * FROM retail_core.products WHERE product_id = %s', 'Product point lookup by id'),
  ('point_sku',       'point', 'retail_core.product_variants','unique SKU lookup',      TRUE,
     'SELECT * FROM retail_core.product_variants WHERE sku = %s', 'Variant lookup by SKU'),
  ('stock_store_sku', 'point', 'retail_ops.inventory',        'composite idx',          TRUE,
     'SELECT quantity, reserved FROM retail_ops.inventory WHERE variant_id=%s AND store_id=%s', 'Stock by store and SKU'),
  ('stock_warehouse', 'range', 'retail_ops.inventory',        'idx range',              TRUE,
     'SELECT variant_id, quantity FROM retail_ops.inventory WHERE warehouse_id=%s ORDER BY quantity DESC LIMIT 100', 'Inventory by warehouse'),
  ('cust_orders',     'range', 'retail_ops.orders',           'customer time idx',      TRUE,
     'SELECT * FROM retail_ops.orders WHERE customer_id=%s ORDER BY order_ts DESC LIMIT 20', 'Recent orders for a customer'),
  ('orders_status',   'range', 'retail_ops.orders',           'status idx',             TRUE,
     'SELECT order_id FROM retail_ops.orders WHERE status=%s ORDER BY order_ts DESC LIMIT 50', 'Orders by status'),
  ('active_promos',   'range', 'retail_core.promotions',      'partial idx',            TRUE,
     'SELECT * FROM retail_core.promotions WHERE is_active AND start_date<=now() AND end_date>=now()', 'Active promotions'),
  ('update_inventory','write', 'retail_ops.inventory',        'PK update',              TRUE,
     'UPDATE retail_ops.inventory SET quantity=quantity-%s, updated_at=now() WHERE inventory_id=%s', 'Decrement stock'),
  ('insert_order',    'write', 'retail_ops.orders',           'append',                 TRUE,
     'INSERT INTO retail_ops.orders (...) VALUES (...)', 'Insert synthetic order'),
  ('delete_temp_event','write','retail_ops.customer_events',  'delete flagged temp',    TRUE,
     'DELETE FROM retail_ops.customer_events WHERE event_id = ANY(%s)', 'Delete rows marked temporary'),
  ('order_join_items','join',  'retail_ops.orders',           'join items',             TRUE,
     'SELECT o.order_id, i.variant_id, i.line_total FROM retail_ops.orders o JOIN retail_ops.order_items i USING(order_id) WHERE o.order_id=%s', 'Order with lines'),
  ('inv_store_product','join', 'retail_ops.inventory',        'join stores+products',   FALSE,
     'SELECT s.name, p.name, sum(inv.quantity) FROM retail_ops.inventory inv JOIN retail_core.stores s ON s.store_id=inv.store_id JOIN retail_core.product_variants v ON v.variant_id=inv.variant_id JOIN retail_core.products p ON p.product_id=v.product_id GROUP BY 1,2', 'BOUNDARY: heavy aggregate join (marked non-OLTP)')
ON CONFLICT (query_key) DO NOTHING;

INSERT INTO retail_admin.demo_config (key, value) VALUES
  ('initialized', 'true'::jsonb),
  ('naming', '{"app":"Retail Performance Lab","neutral":true}'::jsonb)
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now();
