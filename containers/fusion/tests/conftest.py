import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[3]


def bench_path() -> Path | None:
    """MaDI-Bench clone for the integration tests: $MADI_BENCH, else the repo's data/raw/ clone."""
    for p in [os.environ.get("MADI_BENCH"), REPO / "data/raw/madi", REPO / "data/raw/MaDI-Bench", "/data/raw/madi"]:
        if p and (Path(p) / "use cases/companies/base").is_dir():
            return Path(p)
    return None


@pytest.fixture
def bench():
    p = bench_path()
    if p is None:
        pytest.skip("MaDI-Bench clone not available (set MADI_BENCH)")
    return p


@pytest.fixture
def fixtures():
    return FIXTURES
