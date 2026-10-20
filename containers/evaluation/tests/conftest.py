import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
BENCH = REPO / "data/raw/madi"          # committed benchmark inputs, including the fusion gold and labelled pairs
TASK = BENCH / "use cases/companies/base"


@pytest.fixture
def bench() -> Path:
    if not TASK.is_dir():
        pytest.skip(f"benchmark inputs not found at {TASK}")
    return BENCH


@pytest.fixture
def full_clone() -> Path:
    """A full MaDI-Bench clone (for the byte-identical check of the vendored scorer); skipped otherwise."""
    for p in (REPO / "data/raw/MaDI-Bench", REPO / "data/upstream/madi"):
        if (p / "madi_bench/evaluation/fusion_score.py").is_file():
            return p
    pytest.skip("no full MaDI-Bench clone")
