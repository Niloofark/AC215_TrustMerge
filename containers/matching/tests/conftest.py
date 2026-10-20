from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
# Committed with the benchmark inputs, at the team-pinned MaDI-Bench commit
SCHEMA = REPO / "data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json"


@pytest.fixture(scope="session")
def schema() -> Path:
    if not SCHEMA.is_file():
        pytest.skip(f"benchmark schema not found at {SCHEMA}")
    return SCHEMA
