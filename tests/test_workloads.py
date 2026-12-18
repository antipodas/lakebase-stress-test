"""Profiles, op-mix normalisation, key picker, scenario plan, SQL-guard."""
import collections
import random

import pytest

from benchmark.profiles import builtin_profiles, DEFAULT_CRITERIA
from benchmark.runner import SCENARIO_PLAN
from benchmark.workload_engine import _normalise, _pick_op
from benchmark.scenarios.operations import OP_TABLE, KeyPicker


def test_builtin_profiles_present():
    p = builtin_profiles()
    for key in ["baseline", "read_heavy", "mixed_70_20_10", "write_heavy",
                "checkout_tx", "hot_keys", "connection_churn"]:
        assert key in p
    # mixed variations for sensitivity
    for key in ["mixed_80_15_05", "mixed_50_30_20", "mixed_40_30_30"]:
        assert key in p


def test_op_mix_normalises_and_samples():
    cum = _normalise({"select": 0.7, "update": 0.2, "insert": 0.1})
    r = random.Random(1)
    c = collections.Counter(_pick_op(cum, r.random()) for _ in range(20000))
    assert abs(c["select"] / 20000 - 0.7) < 0.03
    assert abs(c["update"] / 20000 - 0.2) < 0.03


def test_key_picker_uniform_bounds():
    kp = KeyPicker({"products": 100}, "uniform", 1.2, seed=1)
    picks = [kp.pick("products") for _ in range(1000)]
    assert min(picks) >= 1 and max(picks) <= 100


def test_key_picker_hot_concentration():
    kp = KeyPicker({"product_variants": 1_000_000}, "uniform", 1.2, hot_key_pct=0.9, seed=1)
    picks = [kp.pick("product_variants") for _ in range(2000)]
    hot = sum(1 for x in picks if x <= kp.hot_pool["product_variants"]) / 2000
    assert hot > 0.8


def test_scenario_plan_covers_A_to_L():
    keys = list(SCENARIO_PLAN.keys())
    assert any(k.startswith("A_") for k in keys)
    assert any(k.startswith("F_hot") for k in keys)
    assert any(k.startswith("J_ramp") for k in keys)
    assert any(k.startswith("K_spike") for k in keys)
    # every plan target profile must exist
    profs = builtin_profiles()
    for pid, _ in SCENARIO_PLAN.values():
        assert pid in profs


def test_all_ops_resolvable():
    for op in ["select", "update", "insert", "checkout_tx", "update_hot",
               "point_read", "delete_temp"]:
        assert op in OP_TABLE


def test_default_criteria_complete():
    for k in ["max_error_rate_pct", "max_p95_ms", "max_p99_ms",
              "min_throughput_ops", "max_timeouts", "max_recovery_seconds"]:
        assert k in DEFAULT_CRITERIA


def test_runner_headline_flat_summary():
    """Regression: the run summary must carry FLAT headline metrics the UI reads
    (throughput_ops/lat_p95_ms/...). A null/partial summary previously blanked
    the frontend."""
    from benchmark.runner import BenchmarkRunner

    class FakeSample:
        def __init__(self, t): self.throughput_ops = t

    class FakeResult:
        summary = {"ops_total": 5000, "ops_failed": 10, "p50_ms": 5.0,
                   "p95_ms": 30.0, "p99_ms": 40.0}
        samples = [FakeSample(900.0), FakeSample(1200.0), FakeSample(50.0)]

    h = BenchmarkRunner._headline([FakeResult()])
    assert h["throughput_ops"] == 1200.0  # peak sustained, not tail window
    for k in ["throughput_ops", "lat_p50_ms", "lat_p95_ms", "lat_p99_ms",
              "error_rate_pct", "total_ops", "timeouts"]:
        assert k in h, f"missing headline metric {k}"
    assert h["total_ops"] == 5000
    assert abs(h["error_rate_pct"] - 0.2) < 1e-6

    # empty results still returns a fully-populated (zeroed) summary, never None
    empty = BenchmarkRunner._headline([])
    assert empty["throughput_ops"] == 0 and "lat_p95_ms" in empty
