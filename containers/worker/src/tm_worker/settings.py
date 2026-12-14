"""Worker settings, read from TM_* environment variables. A bad value stops the worker at start."""

from __future__ import annotations

import json
import math
import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

CHUNK_ROWS_MIN = 200
CHUNK_ROWS_MAX = 20_000
BENCH_INPUT_PARTS = ("use cases", "companies", "base", "input")

# The calibrated model: the folder /data/models/current.json names (a copy of
# gs://trustmerge-models/current.json, the model the training pipeline's gate last accepted) when it is on the
# data share, else the model in use before the gate (train-20261111-051511)
CURRENT_CALIBRATED_POINTER = "/data/models/current.json"
DEFAULT_CALIBRATED_MODEL = "/data/models/20261111-051511_tuned_validation_pipeline__logreg"
DEFAULT_COMMANDS = {
    "ingestion_cmd": "/opt/venvs/ingestion/bin/python /opt/ingestion/cli.py",
    "matching_cmd": "/opt/venvs/matching/bin/python /opt/matching/cli.py",
    "jev_match_cmd": "/opt/venvs/matching/bin/python /opt/matching/jev_match.py",
    "fusion_cmd": "/opt/venvs/fusion/bin/fusion-run",
}
COMMAND_VARS = {
    "ingestion_cmd": "TM_INGESTION_CMD",
    "matching_cmd": "TM_MATCHING_CMD",
    "jev_match_cmd": "TM_JEV_MATCH_CMD",
    "fusion_cmd": "TM_FUSION_CMD",
}


@dataclass(frozen=True)
class Settings:
    # repr=False keeps a Redis password in the URL out of anything that prints the settings.
    redis_url: str = field(repr=False)
    jobs_dir: Path
    app_runs_dir: Path
    runs_dir: Path
    model_store: Path
    bench: Path
    baseline_data_dir: Path
    baseline_mapping: Path
    frozen_tuned_run: Path
    calibrated_model_dir: Path
    chunk_rows: int
    jev_enabled: bool
    jev_max_usd_per_run: float
    jev_cache_dir: Path
    timeout_prepare_s: int
    timeout_chunk_s: int
    timeout_reduce_s: int
    # Stage commands as argument arrays, never shell strings.
    ingestion_cmd: tuple[str, ...]
    matching_cmd: tuple[str, ...]
    jev_match_cmd: tuple[str, ...]
    fusion_cmd: tuple[str, ...]
    # Test hooks: all off unless TM_TEST_HOOKS=1.
    test_hooks: bool = False
    test_slow_source: str | None = None
    test_delay_s: float = 0.0
    test_fail_once_source: str | None = None
    test_recovery_ttl_s: int | None = None

    @property
    def bench_input(self) -> Path:
        return self.bench.joinpath(*BENCH_INPUT_PARTS)

    @property
    def schema_path(self) -> Path:
        return self.bench_input / "schemamatching" / "target_schema.json"


def _text(env: Mapping[str, str], name: str, default: str) -> str:
    return env.get(name, "").strip() or default


def _flag(env: Mapping[str, str], name: str) -> bool:
    return env.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _int(env: Mapping[str, str], name: str, default: int, low: int, high: int | None = None) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    ok = raw.isdigit() and int(raw) >= low and (high is None or int(raw) <= high)
    if not ok:
        allowed = f"{low} to {high}" if high is not None else f"{low} or more"
        raise ValueError(f"{name} must be a whole number, {allowed}; not {raw!r}")
    return int(raw)


def _float(env: Mapping[str, str], name: str, default: float, *, above_zero: bool) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, not {raw!r}") from None
    if not math.isfinite(value) or value < 0 or (above_zero and value == 0):
        raise ValueError(f"{name} must be {'above' if above_zero else 'at least'} 0, not {raw!r}")
    return value


def _command(env: Mapping[str, str], key: str) -> tuple[str, ...]:
    name = COMMAND_VARS[key]
    words = shlex.split(_text(env, name, DEFAULT_COMMANDS[key]))
    if not words:
        raise ValueError(f"{name} must not be empty")
    return tuple(words)


def default_calibrated_model(pointer: str | Path | None = None, fallback: str | Path | None = None) -> Path:
    """The model current.json names, in the folder beside it, when that folder holds a model; else the pinned.

    current.json is the training pipeline's pointer to the model its gate last accepted
    (gs://trustmerge-models/current.json); model folders are never changed after training. A pointer that
    cannot be read, or that names a folder that is not on the share, falls back to the pinned model.
    """
    pointer = Path(pointer or CURRENT_CALIBRATED_POINTER)
    pinned = Path(fallback or DEFAULT_CALIBRATED_MODEL)
    try:
        model = json.loads(pointer.read_text(encoding="utf-8")).get("model")
    except (OSError, ValueError, AttributeError):
        return pinned
    if not isinstance(model, str) or not model or "/" in model or model in {".", ".."}:
        return pinned
    folder = pointer.parent / model
    return folder if (folder / "model.json").is_file() else pinned


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    bench = Path(_text(env, "TM_BENCH", "/data/raw/madi"))
    hooks = env.get("TM_TEST_HOOKS", "").strip() == "1"
    return Settings(
        redis_url=_text(env, "TM_REDIS_URL", "redis://localhost:6379/0"),
        jobs_dir=Path(_text(env, "TM_JOBS_DIR", "/data/jobs")),
        app_runs_dir=Path(_text(env, "TM_APP_RUNS_DIR", "/data/app_runs")),
        runs_dir=Path(_text(env, "TM_RUNS_DIR", "/data/runs")),
        model_store=Path(_text(env, "TM_MODEL_STORE", "/data/matching-models")),
        bench=bench,
        baseline_data_dir=Path(
            _text(env, "TM_BASELINE_DATA_DIR", str(bench.joinpath(*BENCH_INPUT_PARTS, "data")))
        ),
        baseline_mapping=Path(_text(env, "TM_BASELINE_MAPPING", "/data/normalized/schema_mapping.csv")),
        frozen_tuned_run=Path(_text(env, "TM_FROZEN_TUNED_RUN", "/opt/tm_worker/frozen/tuned_validation")),
        calibrated_model_dir=Path(_text(env, "TM_CALIBRATED_MODEL_DIR", "") or default_calibrated_model()),
        chunk_rows=_int(env, "TM_CHUNK_ROWS", 2000, CHUNK_ROWS_MIN, CHUNK_ROWS_MAX),
        jev_enabled=_flag(env, "TM_JEV_ENABLED"),
        jev_max_usd_per_run=_float(env, "TM_JEV_MAX_USD_PER_RUN", 1.0, above_zero=True),
        jev_cache_dir=Path(_text(env, "TM_JEV_CACHE_DIR", "/data/jev")),
        timeout_prepare_s=_int(env, "TM_TIMEOUT_PREPARE_S", 1200, 1),
        timeout_chunk_s=_int(env, "TM_TIMEOUT_CHUNK_S", 2400, 1),
        timeout_reduce_s=_int(env, "TM_TIMEOUT_REDUCE_S", 2400, 1),
        ingestion_cmd=_command(env, "ingestion_cmd"),
        matching_cmd=_command(env, "matching_cmd"),
        jev_match_cmd=_command(env, "jev_match_cmd"),
        fusion_cmd=_command(env, "fusion_cmd"),
        test_hooks=hooks,
        test_slow_source=_text(env, "TM_TEST_SLOW_SOURCE", "") or None if hooks else None,
        test_delay_s=_float(env, "TM_TEST_DELAY_S", 0.0, above_zero=False) if hooks else 0.0,
        test_fail_once_source=_text(env, "TM_TEST_FAIL_ONCE_SOURCE", "") or None if hooks else None,
        test_recovery_ttl_s=(_int(env, "TM_TEST_RECOVERY_TTL_S", 0, 6) or None) if hooks else None,
    )
