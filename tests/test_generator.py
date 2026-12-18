"""Generator determinism, cardinality scaling, resume."""
import pytest

from generator.data_profiles import (Cardinalities, DeterministicRNG,
                                     SeasonalClock, ZipfSelector)
from generator.generator import Generator, GENERATION_ORDER


def test_rng_deterministic():
    a = DeterministicRNG(42, "customers")
    b = DeterministicRNG(42, "customers")
    assert a.np.integers(0, 10**6, 100).tolist() == b.np.integers(0, 10**6, 100).tolist()
    assert a.seed == b.seed


def test_rng_independent_per_table():
    a = DeterministicRNG(42, "customers")
    b = DeterministicRNG(42, "products")
    assert a.seed != b.seed


def test_cardinality_scaling_returns_ints():
    c = Cardinalities().scaled(0.001)
    for k, v in c.__dict__.items():
        assert isinstance(v, int), f"{k} is {type(v)}"
    # fixed dims unchanged
    assert c.countries == 10
    assert c.segments == 5
    # fact tables scaled down
    assert c.orders < Cardinalities().orders


def test_zipf_produces_skew():
    rng = DeterministicRNG(1, "z")
    z = ZipfSelector(1_000_000, 1.2, rng.np)
    picks = z.pick(20000)
    # top 1% of keys should capture a large share under s=1.2
    top = (picks < 10000).mean()
    assert top > 0.3


def test_seasonal_clock_in_window():
    import datetime as dt
    rng = DeterministicRNG(1, "clk")
    clk = SeasonalClock(dt.date(2021, 1, 1), dt.date(2025, 12, 31), ["2024-11"], 4.0)
    ts = clk.sample(rng.np, 1000)
    lo = int(dt.datetime(2021, 1, 1).timestamp())
    hi = int(dt.datetime(2025, 12, 31, 23, 59, 59).timestamp()) + 40 * 86400
    assert all(lo <= int(t) <= hi for t in ts)


def test_all_builders_produce_valid_tuples():
    from stresslab.config import load_config, RunMode
    import datetime as dt
    cfg = load_config(RunMode.SMOKE)
    g = Generator.__new__(Generator)
    g.cfg = cfg
    g.seed = cfg.master_seed
    tw = cfg.dataset["time_window"]
    g.clock = SeasonalClock(dt.date.fromisoformat(tw["start"]), dt.date.fromisoformat(tw["end"]), [], 4.0)
    g.null_rate = 0.03
    g.txt_range = [40, 800]
    g.json_range = [200, 4000]
    g.card = Cardinalities().scaled(0.001)
    for name in GENERATION_ORDER:
        rng = DeterministicRNG(42, name)
        cols, rows = getattr(g, f"_build_{name}")(rng, 0, 3)
        rowlist = list(rows)
        assert len(rowlist) == 3
        assert all(len(r) == len(cols) for r in rowlist)


def test_builder_deterministic():
    from stresslab.config import load_config, RunMode
    import datetime as dt
    cfg = load_config(RunMode.SMOKE)
    g = Generator.__new__(Generator)
    g.cfg = cfg; g.seed = cfg.master_seed
    g.card = Cardinalities().scaled(0.001)
    g.null_rate = 0.03; g.txt_range = [40, 800]; g.json_range = [200, 4000]
    tw = cfg.dataset["time_window"]
    g.clock = SeasonalClock(dt.date.fromisoformat(tw["start"]), dt.date.fromisoformat(tw["end"]), [], 4.0)
    a = list(g._build_products(DeterministicRNG(42, "products"), 0, 5)[1])
    b = list(g._build_products(DeterministicRNG(42, "products"), 0, 5)[1])
    assert a == b
