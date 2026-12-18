import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LIVE = os.environ.get("STRESSLAB_LIVE") == "1"


def requires_db(fn):
    return pytest.mark.skipif(not LIVE, reason="needs STRESSLAB_LIVE=1 and Lakebase")(fn)


@pytest.fixture(scope="session")
def cfg():
    from stresslab.config import load_config, RunMode
    c = load_config(RunMode.SMOKE)
    c.raw["databricks"]["profile"] = os.environ.get("STRESSLAB_PROFILE", "demo")
    return c


@pytest.fixture(scope="session")
def conn(cfg):
    if not LIVE:
        pytest.skip("needs live DB")
    from stresslab.db import connect
    c = connect(cfg)
    yield c
    c.close()
