"""Live schema tests (need STRESSLAB_LIVE=1 + bootstrapped Lakebase).

Verify schemas exist, tables have PKs, referential integrity holds, and results
persistence works. Skipped automatically without a live DB.
"""
import os

import pytest

LIVE = os.environ.get("STRESSLAB_LIVE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="needs STRESSLAB_LIVE=1 and Lakebase")


def test_schemas_present(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'retail_%'")
        names = {r[0] for r in cur.fetchall()}
    assert {"retail_core", "retail_ops", "retail_bench", "retail_results", "retail_admin"} <= names


def test_at_least_20_tables(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname LIKE 'retail_%' AND c.relkind='r'")
        assert cur.fetchone()[0] >= 20


def test_every_table_has_pk(conn):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT n.nspname, c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            LEFT JOIN pg_constraint con ON con.conrelid=c.oid AND con.contype='p'
            WHERE n.nspname LIKE 'retail_%%' AND c.relkind='r' AND con.conname IS NULL""")
        missing = cur.fetchall()
    assert not missing, f"tables without PK: {missing}"


def test_referential_integrity(conn):
    with conn.cursor() as cur:
        cur.execute("""SELECT count(*) FROM retail_ops.order_items oi
                       LEFT JOIN retail_ops.orders o ON o.order_id=oi.order_id
                       WHERE o.order_id IS NULL""")
        assert cur.fetchone()[0] == 0


def test_results_tables_writable(conn):
    from benchmark.results_store import ResultsStore
    store = ResultsStore(conn)
    run_id = store.create_run(
        profile_id="baseline", config_version="test", mode="smoke_test",
        launched_by="pytest", workspace="w", project="p", branch="b",
        database="retail_stress", dataset_bytes=1, concurrency=1,
        duration_target_s=1, seed=42)
    store.finish_run(run_id, "PASSED", "ok", {"ops_total": 1})
    got = store.get_run(run_id)
    assert got and got["status"] == "PASSED"


def test_double_run_lock(conn):
    from benchmark.results_store import ResultsStore
    store = ResultsStore(conn)
    store.release_lock("pytest-lock")
    assert store.acquire_lock("pytest-lock", "a", "run1", ttl_seconds=60) is True
    assert store.acquire_lock("pytest-lock", "b", "run2", ttl_seconds=60) is False
    store.release_lock("pytest-lock")
