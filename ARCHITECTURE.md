# Architecture, Retail Performance Lab

## Planes (kept separate to avoid false results)

| Plane | Component | Notes |
|---|---|---|
| **Control** | FastAPI (`app/backend/main.py`) + React UI (`app/frontend`) | App config, run lifecycle, state. NEVER runs long loads in-request. |
| **Data** | Lakebase Postgres `retail_stress` (project `retail-stress-lab`, branch `retail-stress-main`) | All retail tables + config + results. |
| **Generation / Execution** | Async worker (`app/backend/worker.py`) run as a Databricks **Job** (`resources/jobs.yaml`) | Long generation & benchmark work. |
| **Observability** | `retail_results.*` tables + `demo_config` logs | Samples, metrics, errors, resource metrics. |

```
 React UI ──HTTP──▶ FastAPI (control)
                      │  enqueues job spec (retail_admin.demo_config)
                      │  triggers ▼
                 Databricks Job ──▶ Worker
                      │                │
                      │      generator.Generator (COPY, calibration, checkpoints)
                      │      benchmark.WorkloadEngine (concurrency, ramp/spike/soak)
                      ▼                ▼
                 Lakebase Postgres (retail_core/ops/bench/results/admin)
                      ▲
 React UI ──polls──── FastAPI reads samples/metrics/logs
```

## Why the worker is separate
Generating ~500 GiB and driving hundreds of concurrent connections must not
block the HTTP process (App request timeouts, memory). The App writes a job
spec and triggers the worker Job; the UI polls progress from `retail_results`.

## Measurement-source discipline (req 1.4)
Every metric row carries `measurement_source`:
- `client`, latency measured in the benchmark client (`benchmark/metrics.py`).
- `lakebase_pg`, from Postgres catalog/stats (sizes, connections, xacts).
- `databricks_api`, from control-plane APIs (CU, autoscaling) where available.
- `configured`, a configured capacity (not observed).
- `not_available`, could not be captured.
Client latency is never reported as a Lakebase-internal metric.

## Data model (5 schemas, 38 tables)
- `retail_core` (12): brands, countries, regions, segments, suppliers, categories,
  warehouses, stores, customers, products, product_variants, promotions.
- `retail_ops` (10): inventory, inventory_movements, orders, order_items, payments,
  shipments, returns, customer_events, product_reviews, store_events.
- `retail_bench` (4): benchmark_payloads (calibration), benchmark_hot_keys,
  benchmark_workload_profiles, benchmark_checkpoints.
- `retail_results` (8): test_runs, test_scenarios, test_samples, test_operation_metrics,
  test_errors, test_resource_metrics, test_query_catalog, test_comparisons.
- `retail_admin` (4): demo_config, run_locks, load_registry, managed_resources.

## Sizing & calibration
The generator estimates cardinalities from a byte target, loads via COPY in
bounded batches with resumable checkpoints, builds indexes **before** the
calibration payload (so index bytes count toward the target), then tops up
`benchmark_payloads` (clearly-labelled) until within ±tolerance. Sizes are read
from `pg_total_relation_size` / `pg_indexes_size` (measurement_source=lakebase_pg).

## Safety
Modes dry_run / smoke (1 GiB) / validation (10 GiB) / full (500 GiB, gated by the
phrase `CONFIRM FULL 500GB`). Double-run locks (`retail_admin.run_locks`), per-run
budgets, cooperative cancellation, cleanup only for resources tagged/marked as
created by this demo (`retail-stress-lab`).
