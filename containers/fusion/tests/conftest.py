import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[3]


def full_bench_path() -> Path | None:
    """A FULL MaDI-Bench clone (benchmark code in madi_bench/evaluation and published results/),
    needed only by the two benchmark tests. The repo's data/raw/madi holds the input files only,
    so it is not used here. Looks at $MADI_BENCH, then data/upstream/madi (the README's place for a
    full clone), then data/raw/MaDI-Bench."""
    for p in [os.environ.get("MADI_BENCH"), REPO / "data/upstream/madi", REPO / "data/raw/MaDI-Bench"]:
        if p and (Path(p) / "madi_bench/evaluation").is_dir() and (Path(p) / "results").is_dir():
            return Path(p)
    return None


@pytest.fixture
def bench():
    p = full_bench_path()
    if p is None:
        pytest.skip("needs a full MaDI-Bench clone (set MADI_BENCH or clone into data/upstream/madi)")
    return p


@pytest.fixture
def fixtures():
    return FIXTURES
