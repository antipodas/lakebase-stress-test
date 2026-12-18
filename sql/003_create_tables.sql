-- =============================================================================
-- 003, Domain + benchmark tables (run via psql against `retail_stress`)
-- =============================================================================
-- Realistic retail model. All data is SYNTHETIC.
-- Heavy FKs are created here but the loader may run with
-- `session_replication_role = replica` to defer FK checks during bulk COPY,
-- then re-validate in 004/007. PKs are always present.
-- Idempotent-ish: uses CREATE TABLE IF NOT EXISTS.
-- =============================================================================

-- ========================= retail_core (masters) ============================

CREATE TABLE IF NOT EXISTS retail_core.brands (
    brand_id        INT PRIMARY KEY,
    name            TEXT NOT NULL,
    concept         TEXT,                 -- fashion concept / banner (synthetic)
    launched_year   SMALLINT,
    is_active       BOOLEAN DEFAULT TRUE,
    attributes      JSONB
);

CREATE TABLE IF NOT EXISTS retail_core.countries (
    country_id      INT PRIMARY KEY,
    iso_code        CHAR(2) NOT NULL,
    name            TEXT NOT NULL,
    currency        CHAR(3) NOT NULL,
    timezone        TEXT
);

CREATE TABLE IF NOT EXISTS retail_core.regions (
    region_id       INT PRIMARY KEY,
    country_id      INT NOT NULL REFERENCES retail_core.countries(country_id),
    name            TEXT NOT NULL,
    macro_region    TEXT                  -- EMEA / APAC / AMER (synthetic)
);

CREATE TABLE IF NOT EXISTS retail_core.customer_segments (
    segment_id      INT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT,
    discount_rate   NUMERIC(4,3) DEFAULT 0
);

CREATE TABLE IF NOT EXISTS retail_core.suppliers (
    supplier_id     INT PRIMARY KEY,
    name            TEXT NOT NULL,
    country_id      INT REFERENCES retail_core.countries(country_id),
    lead_time_days  SMALLINT,
    reliability     NUMERIC(4,3),
    attributes      JSONB
);

CREATE TABLE IF NOT EXISTS retail_core.categories (
    category_id     INT PRIMARY KEY,
    parent_id       INT REFERENCES retail_core.categories(category_id),
    name            TEXT NOT NULL,
    level           SMALLINT NOT NULL,    -- hierarchy depth
    path            TEXT                  -- materialized path e.g. 'women/tops/tshirts'
);

CREATE TABLE IF NOT EXISTS retail_core.warehouses (
    warehouse_id    INT PRIMARY KEY,
    code            TEXT NOT NULL,
    region_id       INT REFERENCES retail_core.regions(region_id),
    name            TEXT NOT NULL,
    capacity_units  BIGINT,
    latitude        NUMERIC(9,6),
    longitude       NUMERIC(9,6),
    is_active       BOOLEAN DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS retail_core.stores (
    store_id        BIGINT PRIMARY KEY,
    code            TEXT NOT NULL,
    brand_id        INT REFERENCES retail_core.brands(brand_id),
    region_id       INT REFERENCES retail_core.regions(region_id),
    store_type      TEXT,                 -- flagship / outlet / standard
    name            TEXT NOT NULL,
    opened_date     DATE,
    sqm             INT,
    latitude        NUMERIC(9,6),
    longitude       NUMERIC(9,6),
    is_active       BOOLEAN DEFAULT TRUE,
    attributes      JSONB
);

CREATE TABLE IF NOT EXISTS retail_core.customers (
    customer_id     BIGINT PRIMARY KEY,
    segment_id      INT REFERENCES retail_core.customer_segments(segment_id),
    country_id      INT REFERENCES retail_core.countries(country_id),
    -- Fully synthetic pseudonymous handle; NO real PII.
    synthetic_handle TEXT NOT NULL,
    signup_date     DATE,
    loyalty_points  INT DEFAULT 0,
    marketing_opt_in BOOLEAN,
    attributes      JSONB
);

CREATE TABLE IF NOT EXISTS retail_core.products (
    product_id      BIGINT PRIMARY KEY,
    brand_id        INT REFERENCES retail_core.brands(brand_id),
    category_id     INT REFERENCES retail_core.categories(category_id),
    supplier_id     INT REFERENCES retail_core.suppliers(supplier_id),
    name            TEXT NOT NULL,
    family          TEXT,
    season          TEXT,                 -- SS25 / AW24 (synthetic)
    base_price      NUMERIC(10,2) NOT NULL,
    currency        CHAR(3) DEFAULT 'EUR',
    launch_date     DATE,
    is_active       BOOLEAN DEFAULT TRUE,
    description     TEXT,
    attributes      JSONB
);

CREATE TABLE IF NOT EXISTS retail_core.product_variants (
    variant_id      BIGINT PRIMARY KEY,
    product_id      BIGINT NOT NULL REFERENCES retail_core.products(product_id),
    sku             TEXT NOT NULL,        -- unique SKU (synthetic)
    color           TEXT,
    size            TEXT,
    material        TEXT,
    weight_grams    INT,
    price_delta     NUMERIC(8,2) DEFAULT 0,
    is_active       BOOLEAN DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS retail_core.promotions (
    promotion_id    INT PRIMARY KEY,
    name            TEXT NOT NULL,
    promo_type      TEXT,                 -- percent / fixed / bogo
    value           NUMERIC(8,3),
    start_date      DATE,
    end_date        DATE,
    rules           JSONB,
    is_active       BOOLEAN DEFAULT TRUE
);

-- ========================= retail_ops (operational) =========================

CREATE TABLE IF NOT EXISTS retail_ops.inventory (
    inventory_id    BIGINT PRIMARY KEY,
    variant_id      BIGINT NOT NULL REFERENCES retail_core.product_variants(variant_id),
    store_id        BIGINT REFERENCES retail_core.stores(store_id),
    warehouse_id    INT REFERENCES retail_core.warehouses(warehouse_id),
    quantity        INT NOT NULL DEFAULT 0,
    reserved        INT NOT NULL DEFAULT 0,
    reorder_point   INT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS retail_ops.inventory_movements (
    movement_id     BIGINT PRIMARY KEY,
    variant_id      BIGINT NOT NULL REFERENCES retail_core.product_variants(variant_id),
    from_location   TEXT,                 -- store:/warehouse: prefixed id
    to_location     TEXT,
    movement_type   TEXT NOT NULL,        -- inbound/outbound/transfer/adjustment
    quantity        INT NOT NULL,
    occurred_at     TIMESTAMPTZ NOT NULL,
    reference       TEXT
);

CREATE TABLE IF NOT EXISTS retail_ops.orders (
    order_id        BIGINT PRIMARY KEY,
    customer_id     BIGINT REFERENCES retail_core.customers(customer_id),
    store_id        BIGINT REFERENCES retail_core.stores(store_id),
    channel         TEXT NOT NULL,        -- online / store / app
    status          TEXT NOT NULL,        -- created/paid/shipped/delivered/cancelled/returned
    order_ts        TIMESTAMPTZ NOT NULL,
    currency        CHAR(3) DEFAULT 'EUR',
    subtotal        NUMERIC(12,2),
    discount_total  NUMERIC(12,2) DEFAULT 0,
    tax_total       NUMERIC(12,2) DEFAULT 0,
    grand_total     NUMERIC(12,2),
    promotion_id    INT REFERENCES retail_core.promotions(promotion_id),
    metadata        JSONB
);

CREATE TABLE IF NOT EXISTS retail_ops.order_items (
    order_item_id   BIGINT PRIMARY KEY,
    order_id        BIGINT NOT NULL REFERENCES retail_ops.orders(order_id),
    variant_id      BIGINT NOT NULL REFERENCES retail_core.product_variants(variant_id),
    quantity        INT NOT NULL,
    unit_price      NUMERIC(10,2) NOT NULL,
    discount        NUMERIC(10,2) DEFAULT 0,
    line_total      NUMERIC(12,2) NOT NULL
);

CREATE TABLE IF NOT EXISTS retail_ops.payments (
    payment_id      BIGINT PRIMARY KEY,
    order_id        BIGINT NOT NULL REFERENCES retail_ops.orders(order_id),
    method          TEXT NOT NULL,        -- card/paypal/giftcard (synthetic)
    amount          NUMERIC(12,2) NOT NULL,
    currency        CHAR(3) DEFAULT 'EUR',
    auth_status     TEXT NOT NULL,        -- authorized/captured/declined/refunded
    processed_at    TIMESTAMPTZ NOT NULL,
    provider_ref    TEXT                  -- synthetic reference
);

CREATE TABLE IF NOT EXISTS retail_ops.shipments (
    shipment_id     BIGINT PRIMARY KEY,
    order_id        BIGINT NOT NULL REFERENCES retail_ops.orders(order_id),
    carrier         TEXT,
    tracking_number TEXT,                 -- synthetic
    status          TEXT NOT NULL,        -- pending/in_transit/delivered/failed
    shipped_at      TIMESTAMPTZ,
    delivered_at    TIMESTAMPTZ,
    dest_region_id  INT REFERENCES retail_core.regions(region_id)
);

CREATE TABLE IF NOT EXISTS retail_ops.returns (
    return_id       BIGINT PRIMARY KEY,
    order_id        BIGINT NOT NULL REFERENCES retail_ops.orders(order_id),
    order_item_id   BIGINT REFERENCES retail_ops.order_items(order_item_id),
    reason          TEXT,                 -- size/quality/changed_mind (synthetic)
    quantity        INT NOT NULL,
    refund_amount   NUMERIC(12,2),
    requested_at    TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retail_ops.customer_events (
    event_id        BIGINT PRIMARY KEY,
    customer_id     BIGINT REFERENCES retail_core.customers(customer_id),
    event_type      TEXT NOT NULL,        -- view/add_to_cart/search/wishlist
    product_id      BIGINT,               -- soft ref (event volume; FK omitted for load speed)
    session_id      TEXT,
    occurred_at     TIMESTAMPTZ NOT NULL,
    payload         JSONB
);

CREATE TABLE IF NOT EXISTS retail_ops.product_reviews (
    review_id       BIGINT PRIMARY KEY,
    product_id      BIGINT NOT NULL REFERENCES retail_core.products(product_id),
    customer_id     BIGINT REFERENCES retail_core.customers(customer_id),
    rating          SMALLINT NOT NULL CHECK (rating BETWEEN 1 AND 5),
    title           TEXT,
    body            TEXT,                 -- synthetic review text (variable length)
    created_at      TIMESTAMPTZ NOT NULL,
    helpful_votes   INT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS retail_ops.store_events (
    store_event_id  BIGINT PRIMARY KEY,
    store_id        BIGINT REFERENCES retail_core.stores(store_id),
    event_type      TEXT NOT NULL,        -- open/close/restock/count/incident
    occurred_at     TIMESTAMPTZ NOT NULL,
    details         JSONB
);

-- ========================= retail_bench (benchmark) =========================

-- Wide, controlled rows used to tune physical size toward the target.
-- Clearly separated from functional data (see 007 size report).
CREATE TABLE IF NOT EXISTS retail_bench.benchmark_payloads (
    payload_id      BIGINT PRIMARY KEY,
    bucket          INT NOT NULL,         -- calibration bucket
    filler_text     TEXT,                 -- variable-width text
    filler_jsonb    JSONB,                -- variable-width jsonb
    filler_bytes    BYTEA,                -- controlled binary padding
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Deliberately hot keys for contention scenarios.
CREATE TABLE IF NOT EXISTS retail_bench.benchmark_hot_keys (
    hot_key_id      INT PRIMARY KEY,
    entity_type     TEXT NOT NULL,        -- variant/store/product
    entity_id       BIGINT NOT NULL,
    weight          NUMERIC(8,4) NOT NULL,-- zipf weight
    counter         BIGINT DEFAULT 0,     -- updated under contention
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Versioned workload configuration snapshots.
CREATE TABLE IF NOT EXISTS retail_bench.benchmark_workload_profiles (
    profile_id      TEXT PRIMARY KEY,     -- e.g. 'mixed_70_20_10'
    version         INT NOT NULL,
    description     TEXT,
    definition      JSONB NOT NULL,       -- full declarative profile
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (profile_id, version)
);

-- Load progress: batches, rows, estimated bytes (resumable).
CREATE TABLE IF NOT EXISTS retail_bench.benchmark_checkpoints (
    checkpoint_id   BIGSERIAL PRIMARY KEY,
    load_id         TEXT NOT NULL,        -- one per generation run
    table_name      TEXT NOT NULL,
    batch_index     INT NOT NULL,
    rows_written    BIGINT NOT NULL,
    bytes_estimated BIGINT NOT NULL,
    last_pk         BIGINT,               -- resume cursor
    status          TEXT NOT NULL,        -- pending/done/failed
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (load_id, table_name, batch_index)
);
