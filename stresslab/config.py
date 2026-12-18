"""Central configuration loader for Retail Lakebase Stress Lab.

Single source of truth. Loads ``config/default.yaml`` and deep-merges an
optional mode override (smoke/validation/full) or an arbitrary file pointed to
by ``$STRESSLAB_CONFIG``. Nothing else in the codebase should hardcode a
resource name or tunable, always go through :func:`load_config`.
"""
from __future__ import annotations

import copy
import enum
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

# Repo root = parent of this package's parent (…/lakebase-stress-test).
REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"

_KiB = 1024
_MiB = 1024 * _KiB
_GiB = 1024 * _MiB


class MeasurementSource(str, enum.Enum):
    """Where a metric was actually captured.

    Requirement 1.4: never present a client-side measurement as a Lakebase
    metric. Every stored metric carries one of these tags.
    """

    CLIENT = "client"                 # measured in the benchmark client process
    LAKEBASE_PG = "lakebase_pg"       # from Postgres (pg_stat_*, pg_relation_size…)
    DATABRICKS_API = "databricks_api" # from Databricks/Lakebase control-plane APIs
    NOT_AVAILABLE = "not_available"   # metric could not be captured
    CONFIGURED = "configured"         # a configured capacity, not observed


class RunMode(str, enum.Enum):
    DRY_RUN = "dry_run"
    SMOKE = "smoke_test"
    VALIDATION = "validation_test"
    FULL = "full_test"

    @property
    def override_file(self) -> str | None:
        return {
            RunMode.DRY_RUN: None,
            RunMode.SMOKE: "smoke.yaml",
            RunMode.VALIDATION: "validation.yaml",
            RunMode.FULL: "full.yaml",
        }[self]


# ---- unit helpers (unambiguous: GiB = binary, GB = decimal) -----------------
def gib_to_bytes(gib: float) -> int:
    return int(gib * _GiB)


def bytes_to_gib(b: float) -> float:
    return b / _GiB


def bytes_to_gb(b: float) -> float:
    return b / 1_000_000_000


def human_bytes(b: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(b) < 1024.0:
            return f"{b:,.2f} {unit}"
        b /= 1024.0
    return f"{b:,.2f} PiB"


def _deep_merge(base: dict, override: Mapping) -> dict:
    """Recursively merge ``override`` onto a copy of ``base``."""
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, Mapping):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


@dataclass
class Config:
    """Typed accessor over the merged config dict.

    Kept intentionally thin: ``.raw`` holds the full dict, plus convenience
    properties for the values used all over the codebase.
    """

    raw: dict
    mode: RunMode

    # ---- Databricks / Lakebase identity ----
    @property
    def profile(self) -> str:
        return self.raw["databricks"]["profile"]

    @property
    def region(self) -> str:
        return self.raw["databricks"]["region"]

    @property
    def cloud(self) -> str:
        return self.raw["databricks"]["cloud"]

    @property
    def uc_catalog(self) -> str:
        return self.raw["databricks"]["uc_catalog"]

    @property
    def uc_catalog_fallback(self) -> str:
        return self.raw["databricks"]["uc_catalog_fallback"]

    @property
    def instance_name(self) -> str:
        return self.raw["lakebase"].get("instance_name", self.raw["lakebase"]["project_id"])

    @property
    def instance_dns(self) -> str | None:
        return self.raw["lakebase"].get("instance_dns")

    @property
    def project_id(self) -> str:
        return self.raw["lakebase"]["project_id"]

    @property
    def branch_id(self) -> str:
        return self.raw["lakebase"]["branch_id"]

    @property
    def endpoint_id(self) -> str:
        return self.raw["lakebase"]["primary_endpoint_id"]

    @property
    def database(self) -> str:
        return self.raw["lakebase"]["database"]

    # Resource-name paths used by the CLI (postgres command).
    @property
    def project_path(self) -> str:
        return f"projects/{self.project_id}"

    @property
    def branch_path(self) -> str:
        return f"{self.project_path}/branches/{self.branch_id}"

    @property
    def endpoint_path(self) -> str:
        return f"{self.branch_path}/endpoints/{self.endpoint_id}"

    # ---- schemas ----
    @property
    def schemas(self) -> dict:
        return self.raw["schemas"]

    def schema(self, key: str) -> str:
        return self.raw["schemas"][key]

    # ---- dataset ----
    @property
    def target_bytes(self) -> int:
        return int(self.raw["dataset"]["target_bytes"])

    @property
    def tolerance_pct(self) -> float:
        return float(self.raw["dataset"]["tolerance_pct"])

    @property
    def master_seed(self) -> int:
        return int(self.raw["seed"]["master_seed"])

    # ---- passthrough sections ----
    @property
    def loader(self) -> dict:
        return self.raw["loader"]

    @property
    def dataset(self) -> dict:
        return self.raw["dataset"]

    @property
    def seed(self) -> dict:
        return self.raw["seed"]

    @property
    def lakebase(self) -> dict:
        return self.raw["lakebase"]

    @property
    def benchmark(self) -> dict:
        return self.raw["benchmark"]

    @property
    def ops(self) -> dict:
        return self.raw["ops"]

    @property
    def resource_tags(self) -> dict:
        return {self.raw["ops"]["resource_tag_key"]: self.raw["ops"]["resource_tag_value"]}

    def get(self, *path: str, default: Any = None) -> Any:
        node: Any = self.raw
        for p in path:
            if not isinstance(node, dict) or p not in node:
                return default
            node = node[p]
        return node


def load_config(mode: str | RunMode = RunMode.DRY_RUN, config_dir: Path | None = None) -> Config:
    """Load and merge configuration for a given run mode.

    Precedence (low → high): default.yaml → mode override → $STRESSLAB_CONFIG.
    """
    cdir = config_dir or CONFIG_DIR
    if isinstance(mode, str):
        mode = RunMode(mode)

    with open(cdir / "default.yaml") as f:
        merged = yaml.safe_load(f)

    override_file = mode.override_file
    if override_file:
        path = cdir / override_file
        if path.exists():
            with open(path) as f:
                merged = _deep_merge(merged, yaml.safe_load(f) or {})

    env_override = os.environ.get("STRESSLAB_CONFIG")
    if env_override and Path(env_override).exists():
        with open(env_override) as f:
            merged = _deep_merge(merged, yaml.safe_load(f) or {})

    return Config(raw=merged, mode=mode)
