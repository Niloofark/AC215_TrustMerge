"""Runtime settings, read from environment variables.

TM_RUNS_DIR           folder with one sub-folder per fusion run (default /data/runs)
TM_STATE_DIR          folder where reviewer decisions are written (default /data/app_state)
TM_SAMPLE_RUNS_DIR    extra read-only runs that ship with the image (default: <api>/sample_data/runs)
TM_INCLUDE_SAMPLE_RUN "true" to also list the sample runs (default true)
TM_SCHEMA_PATH        target schema JSON (default: bundled MaDI-Bench companies schema)
TM_DEFAULT_THRESHOLD  auto-accept threshold used when the client does not pass one (default 0.75)
TM_CORS_ORIGINS       comma-separated origins allowed to call the API
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
API_ROOT = PACKAGE_DIR.parents[1]


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    runs_dir: Path
    state_dir: Path
    sample_runs_dir: Path | None
    schema_path: Path
    default_threshold: float
    cors_origins: tuple[str, ...]


def load_settings() -> Settings:
    sample_dir = Path(os.environ.get("TM_SAMPLE_RUNS_DIR", API_ROOT / "sample_data" / "runs"))
    origins = os.environ.get("TM_CORS_ORIGINS", "http://localhost:5173,http://localhost:3000")
    return Settings(
        runs_dir=Path(os.environ.get("TM_RUNS_DIR", "/data/runs")),
        state_dir=Path(os.environ.get("TM_STATE_DIR", "/data/app_state")),
        sample_runs_dir=sample_dir if _flag("TM_INCLUDE_SAMPLE_RUN", "true") else None,
        schema_path=Path(
            os.environ.get("TM_SCHEMA_PATH", PACKAGE_DIR / "resources" / "companies_target_schema.json")
        ),
        default_threshold=float(os.environ.get("TM_DEFAULT_THRESHOLD", "0.75")),
        cors_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
    )
