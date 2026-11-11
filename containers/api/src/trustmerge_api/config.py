"""Runtime settings, read from environment variables.

TM_RUNS_DIR           folder with one sub-folder per fusion run (default /data/runs)
TM_REVIEWS_DIR        folder where reviewer actions are written, one <run_id>.jsonl per run
                      (default /data/reviews)
TM_SAMPLE_RUNS_DIR    extra read-only runs that ship with the image (default: <api>/sample_data/runs)
TM_INCLUDE_SAMPLE_RUN "true" to also list the sample runs (default true)
TM_SCHEMA_PATH        target schema JSON (default: bundled MaDI-Bench companies schema)
TM_DEFAULT_THRESHOLD  auto-accept threshold when neither the request nor the run's run.json sets one
                      (default 0.75)
TM_CORS_ORIGINS       comma-separated origins allowed to call the API
TM_LOG_FORMAT         "text" (default) or "json": one JSON object per log line, for Cloud Logging
TM_REVIEW_LOG_MAX_BYTES  largest review log per run, in bytes; a decision that would grow it further is
                      refused (default: no limit). The public Cloud Run deployment sets it.
TM_API_KEY            when set (and not empty), every request except GET /api/health, FastAPI's docs
                      (/docs, /redoc, /openapi.json) and CORS preflights needs the header X-API-Key
                      with exactly this value, or the API answers 401 (default: unset, no check). The
                      Cloud Run deployment reads it from Secret Manager. Never logged or printed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

PACKAGE_DIR = Path(__file__).resolve().parent
API_ROOT = PACKAGE_DIR.parents[1]


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    runs_dir: Path
    reviews_dir: Path
    sample_runs_dir: Path | None
    schema_path: Path
    default_threshold: float
    cors_origins: tuple[str, ...]
    log_format: Literal["text", "json"] = "text"
    review_log_max_bytes: int | None = None
    # repr=False keeps the key out of the repr, and so out of anything that prints or logs the settings.
    api_key: str | None = field(default=None, repr=False)


def load_settings() -> Settings:
    sample_dir = Path(os.environ.get("TM_SAMPLE_RUNS_DIR", API_ROOT / "sample_data" / "runs"))
    origins = os.environ.get("TM_CORS_ORIGINS", "http://localhost:5173,http://localhost:3000")
    log_format = os.environ.get("TM_LOG_FORMAT", "text").strip().lower()
    if log_format not in {"text", "json"}:
        raise ValueError(f"TM_LOG_FORMAT must be text or json, not {log_format!r}")
    max_bytes = os.environ.get("TM_REVIEW_LOG_MAX_BYTES", "").strip()
    if max_bytes and not (max_bytes.isdigit() and int(max_bytes) > 0):
        raise ValueError(f"TM_REVIEW_LOG_MAX_BYTES must be a positive number of bytes, not {max_bytes!r}")
    return Settings(
        runs_dir=Path(os.environ.get("TM_RUNS_DIR", "/data/runs")),
        reviews_dir=Path(os.environ.get("TM_REVIEWS_DIR", "/data/reviews")),
        sample_runs_dir=sample_dir if _flag("TM_INCLUDE_SAMPLE_RUN", "true") else None,
        schema_path=Path(
            os.environ.get("TM_SCHEMA_PATH", PACKAGE_DIR / "resources" / "companies_target_schema.json")
        ),
        default_threshold=float(os.environ.get("TM_DEFAULT_THRESHOLD", "0.75")),
        cors_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
        log_format=log_format,
        review_log_max_bytes=int(max_bytes) if max_bytes else None,
        api_key=os.environ.get("TM_API_KEY", "").strip() or None,
    )
