"""Central config: merge precedence, unit helpers, naming single-source."""
from stresslab.config import (RunMode, bytes_to_gib, gib_to_bytes, human_bytes,
                             load_config)


def test_modes_target_sizes():
    assert load_config(RunMode.SMOKE).target_bytes == 1 * 1024**3
    assert load_config(RunMode.VALIDATION).target_bytes == 10 * 1024**3
    assert load_config(RunMode.FULL).target_bytes == 500 * 1024**3


def test_unit_helpers_roundtrip():
    assert gib_to_bytes(500) == 500 * 1024**3
    assert abs(bytes_to_gib(gib_to_bytes(10)) - 10) < 1e-9
    assert "GiB" in human_bytes(5 * 1024**3)


def test_naming_from_config_only():
    # Names come from config/*.yaml, the single source of truth. The instance and
    # the (autoscaling-tier) project share the name retail-stress-lab.
    c = load_config(RunMode.DRY_RUN)
    assert c.project_id == "retail-stress-lab"
    assert c.branch_id == "production"
    assert c.database == "retail_stress"
    assert c.project_path == "projects/retail-stress-lab"
    assert c.endpoint_path.endswith("/endpoints/primary")
    assert set(c.schemas) == {"core", "ops", "bench", "results", "admin"}


def test_merge_overrides_default():
    smoke = load_config(RunMode.SMOKE)
    default = load_config(RunMode.DRY_RUN)
    # override changed target, kept seed
    assert smoke.target_bytes != default.target_bytes
    assert smoke.master_seed == default.master_seed


def test_full_requires_confirmation_phrase():
    c = load_config(RunMode.FULL)
    assert c.get("modes", "full_test", "requires_explicit_confirmation") is True
    assert c.get("modes", "full_test", "confirmation_phrase") == "CONFIRM FULL 500GB"
