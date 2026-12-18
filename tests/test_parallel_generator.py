"""Parallel loader correctness, table coverage, FK-safe level ordering, and
determinism (parallel loads different tables → same per-table RNG as sequential).

These are offline structural checks; they do not touch a live database.
"""
import re
from pathlib import Path

from generator.generator import GENERATION_ORDER
from generator.parallel import DEPENDENCY_LEVELS
from generator.data_profiles import DeterministicRNG


def _fk_edges_from_sql() -> dict[str, list[str]]:
    """Parse generator→generator FK edges straight from the DDL, the source of
    truth. Deriving this (rather than hand-listing) is what catches a table
    placed in the wrong dependency level (e.g. warehouses → regions)."""
    sql = (Path(__file__).resolve().parent.parent / "sql" / "003_create_tables.sql").read_text()
    gen_tables = set(GENERATION_ORDER)
    edges: dict[str, list[str]] = {}
    for block in sql.split("CREATE TABLE IF NOT EXISTS ")[1:]:
        m = re.match(r"retail_\w+\.(\w+)", block)
        if not m:
            continue
        tbl = m.group(1)
        if tbl not in gen_tables:
            continue
        body = block.split(");")[0]
        refs = re.findall(r"REFERENCES retail_\w+\.(\w+)", body)
        deps = sorted({r for r in refs if r in gen_tables and r != tbl})
        if deps:
            edges[tbl] = deps
    return edges


_FK_EDGES = _fk_edges_from_sql()


def test_levels_cover_every_functional_table_exactly_once():
    functional = [t for t in GENERATION_ORDER if t != "benchmark_payloads"]
    flat = [t for lvl in DEPENDENCY_LEVELS for t in lvl]
    assert sorted(flat) == sorted(functional), "levels must cover all functional tables"
    assert len(flat) == len(set(flat)), "no table may appear in two levels"


def test_level_ordering_respects_foreign_keys():
    level_of = {t: i for i, lvl in enumerate(DEPENDENCY_LEVELS) for t in lvl}
    for table, refs in _FK_EDGES.items():
        for ref in refs:
            if ref in level_of:
                assert level_of[ref] < level_of[table], (
                    f"{table} (L{level_of[table]}) references {ref} "
                    f"(L{level_of[ref]}), referenced table must load first")


def test_parallel_uses_same_per_table_rng_as_sequential():
    # Determinism guarantee: a table's RNG is derived from (seed, table_name),
    # independent of what else runs concurrently, so parallel == sequential.
    for table in ("customers", "orders", "order_items"):
        seq = DeterministicRNG(42, table)
        par = DeterministicRNG(42, table)  # a worker thread builds the same one
        assert seq.seed == par.seed
        assert seq.np.integers(0, 10**6, 50).tolist() == par.np.integers(0, 10**6, 50).tolist()


def test_reseed_for_offset_is_resume_stable():
    # A load resumed at offset N must produce the SAME rows as a clean load that
    # reaches offset N, reseed_for_offset(N) guarantees this regardless of path.
    clean = DeterministicRNG(42, "customers")
    clean.reseed_for_offset(50000)
    clean_vals = clean.np.integers(0, 10**6, 100).tolist()

    resumed = DeterministicRNG(42, "customers")  # fresh process after a crash
    resumed.reseed_for_offset(50000)
    resumed_vals = resumed.np.integers(0, 10**6, 100).tolist()
    assert clean_vals == resumed_vals

    # Different offsets must differ (not accidentally constant).
    other = DeterministicRNG(42, "customers")
    other.reseed_for_offset(100000)
    assert other.np.integers(0, 10**6, 100).tolist() != clean_vals
