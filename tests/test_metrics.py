"""Percentiles, criteria evaluation, error classification, measurement_source."""
from benchmark.metrics import (MetricsCollector, OpResult, classify_error,
                              evaluate_criteria, percentiles)
from stresslab.config import MeasurementSource


def test_percentiles_basic():
    p = percentiles(list(range(1, 101)))
    assert 49 <= p["p50"] <= 51
    assert 94 <= p["p95"] <= 96
    assert p["min"] == 1 and p["max"] == 100


def test_percentiles_empty():
    p = percentiles([])
    assert p["p50"] is None


def test_collector_windows_and_summary():
    mc = MetricsCollector("A@1", window_seconds=1, concurrency_requested=1)
    for i in range(200):
        mc.record(OpResult("point_read", "products", float(i % 30), ok=(i % 25 != 0),
                           committed=True))
    s = mc.flush_window(concurrency_observed_hint=1)
    assert s.ops_total == 200
    assert s.measurement_source == MeasurementSource.CLIENT.value
    summ = mc.summary()
    assert summ["ops_total"] == 200
    assert summ["ops_failed"] == 8   # every 25th
    assert summ["measurement_source"] == MeasurementSource.CLIENT.value


def test_evaluate_criteria_pass_warn_fail():
    ok = {"error_rate_pct": 0.1, "p95_ms": 20, "p99_ms": 40}
    status, _ = evaluate_criteria(ok, {"max_error_rate_pct": 1.0, "max_p95_ms": 50, "max_p99_ms": 150})
    assert status == "PASSED"

    warn = {"error_rate_pct": 0.1, "p95_ms": 90, "p99_ms": 40}
    status, _ = evaluate_criteria(warn, {"max_error_rate_pct": 1.0, "max_p95_ms": 50, "max_p99_ms": 150})
    assert status == "WARNING"

    fail = {"error_rate_pct": 5.0, "p95_ms": 20, "p99_ms": 40}
    status, _ = evaluate_criteria(fail, {"max_error_rate_pct": 1.0, "max_p95_ms": 50, "max_p99_ms": 150})
    assert status == "FAILED"


def test_error_classification_and_redaction():
    class E(Exception):
        sqlstate = "40P01"
    cls, ss, msg = classify_error(E("deadlock detected"))
    assert cls == "deadlock" and ss == "40P01"

    class E2(Exception):
        sqlstate = "28P01"
    _, _, msg2 = classify_error(E2("password authentication failed for token abc"))
    assert "redacted" in msg2.lower()
