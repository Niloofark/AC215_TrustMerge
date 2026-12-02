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
TM_JOBS_ENABLED       "true" turns on the job routes (/api/jobs); off, they answer 503 (default false)
TM_REDIS_URL          the job queue's Redis (default redis://localhost:6379/0)
TM_JOBS_DIR           folder with one sub-folder per job (default /data/jobs)
TM_APP_RUNS_DIR       folder the worker publishes finished app runs to (default /data/app_runs)
TM_MAX_ROWS           most rows in an uploaded CSV (default 20000)
TM_MAX_COLUMNS        most columns in an uploaded CSV (default 50)
TM_JEV_MAX_ROWS       most rows in a job that uses Jev (default 2000)
TM_BASELINE_SOURCES   comma-separated benchmark source names a new source can't take
                      (default forbes,dbpedia,fullcontact)
TM_EXTRACT_ENABLED    "true" turns on pasted-text reading (default false)
TM_EXTRACT_AUTH       "file" requires a readable service-account file (default); "adc" uses
                      Application Default Credentials, such as a Cloud Run service identity
TM_EXTRACT_MODEL      Vertex model id (default gemini-3.8-flash)
TM_EXTRACT_PROJECT    Vertex project (default trustmerge)
TM_EXTRACT_LOCATION   Vertex location (default global)
TM_EXTRACT_PER_MINUTE calls allowed per API process per minute (default 10)
TM_EXTRACT_TIMEOUT_S  one Vertex call timeout in seconds (default 30)
TM_EXTRACT_THINKING   LOW, MEDIUM, HIGH, or empty to omit thinking config (default LOW)
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

PACKAGE_DIR = Path(__file__).resolve().parent
API_ROOT = PACKAGE_DIR.parents[1]

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not (raw.isdigit() and int(raw) > 0):
        raise ValueError(f"{name} must be a positive whole number, not {raw!r}")
    return int(raw)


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
    jobs_enabled: bool = False
    # repr=False keeps a Redis password in the URL out of the repr.
    redis_url: str = field(default="redis://localhost:6379/0", repr=False)
    jobs_dir: Path = Path("/data/jobs")
    app_runs_dir: Path = Path("/data/app_runs")
    max_rows: int = 20_000
    max_columns: int = 50
    jev_max_rows: int = 2_000
    baseline_sources: tuple[str, ...] = ("forbes", "dbpedia", "fullcontact")
    extract_enabled: bool = False
    extract_auth: Literal["file", "adc"] = "file"
    extract_model: str = "gemini-3.8-flash"
    extract_project: str = "trustmerge"
    extract_location: str = "global"
    iap_audience: str = ""
    iap_allowed_emails: frozenset[str] = field(default_factory=frozenset, repr=False)
    extract_per_minute: int = 10
    extract_timeout_s: int = 30
    extract_thinking: Literal["LOW", "MEDIUM", "HIGH"] | None = "LOW"


def load_settings() -> Settings:
    sample_dir = Path(os.environ.get("TM_SAMPLE_RUNS_DIR", API_ROOT / "sample_data" / "runs"))
    origins = os.environ.get("TM_CORS_ORIGINS", "http://localhost:5173,http://localhost:3000")
    log_format = os.environ.get("TM_LOG_FORMAT", "text").strip().lower()
    if log_format not in {"text", "json"}:
        raise ValueError(f"TM_LOG_FORMAT must be text or json, not {log_format!r}")
    max_bytes = os.environ.get("TM_REVIEW_LOG_MAX_BYTES", "").strip()
    if max_bytes and not (max_bytes.isdigit() and int(max_bytes) > 0):
        raise ValueError(f"TM_REVIEW_LOG_MAX_BYTES must be a positive number of bytes, not {max_bytes!r}")
    extract_thinking = os.environ.get("TM_EXTRACT_THINKING", "LOW").strip().upper()
    if extract_thinking not in {"", "LOW", "MEDIUM", "HIGH"}:
        raise ValueError("TM_EXTRACT_THINKING must be LOW, MEDIUM, HIGH, or empty")
    extract_auth = os.environ.get("TM_EXTRACT_AUTH", "file").strip().lower()
    if extract_auth not in {"file", "adc"}:
        raise ValueError("TM_EXTRACT_AUTH must be file or adc")
    iap_audience = os.environ.get("TM_IAP_AUDIENCE", "").strip()
    raw_emails = os.environ.get("TM_IAP_ALLOWED_EMAILS", "").strip()
    emails = (
        frozenset(email.strip().lower() for email in raw_emails.split(",")) if raw_emails else frozenset()
    )
    if bool(iap_audience) != bool(emails) or (_flag("TM_IAP_REQUIRED", "false") and not iap_audience):
        raise ValueError("Signed-in access requires both TM_IAP_AUDIENCE and TM_IAP_ALLOWED_EMAILS")
    if any(not re.fullmatch(r"[^@*,\s]+@[^@*,\s]+", email) for email in emails):
        raise ValueError("TM_IAP_ALLOWED_EMAILS must contain explicit email addresses")

    return Settings(
        iap_audience=iap_audience,
        iap_allowed_emails=emails,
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
        jobs_enabled=_flag("TM_JOBS_ENABLED", "false"),
        redis_url=os.environ.get("TM_REDIS_URL", "").strip() or "redis://localhost:6379/0",
        jobs_dir=Path(os.environ.get("TM_JOBS_DIR", "/data/jobs")),
        app_runs_dir=Path(os.environ.get("TM_APP_RUNS_DIR", "/data/app_runs")),
        max_rows=_positive_int("TM_MAX_ROWS", 20_000),
        max_columns=_positive_int("TM_MAX_COLUMNS", 50),
        jev_max_rows=_positive_int("TM_JEV_MAX_ROWS", 2_000),
        baseline_sources=tuple(
            s.strip()
            for s in os.environ.get("TM_BASELINE_SOURCES", "forbes,dbpedia,fullcontact").split(",")
            if s.strip()
        ),
        extract_enabled=_flag("TM_EXTRACT_ENABLED", "false"),
        extract_auth=extract_auth,
        extract_model=os.environ.get("TM_EXTRACT_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash",
        extract_project=os.environ.get("TM_EXTRACT_PROJECT", "trustmerge").strip() or "trustmerge",
        extract_location=os.environ.get("TM_EXTRACT_LOCATION", "global").strip() or "global",
        extract_per_minute=_positive_int("TM_EXTRACT_PER_MINUTE", 10),
        extract_timeout_s=_positive_int("TM_EXTRACT_TIMEOUT_S", 30),
        extract_thinking=extract_thinking or None,
    )
