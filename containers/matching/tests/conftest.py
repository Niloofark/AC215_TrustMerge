from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
# Committed with the benchmark inputs, at the team-pinned MaDI-Bench commit
SCHEMA = REPO / "data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json"


@pytest.fixture(scope="session")
def schema() -> Path:
    # Committed with the code, so a missing file means the path changed: fail rather than skip the run tests
    if not SCHEMA.is_file():
        pytest.fail(f"benchmark schema not found at {SCHEMA}")
    return SCHEMA
