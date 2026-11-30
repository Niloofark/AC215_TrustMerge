"""The `tm-worker` command: runs the RQ worker, or `tm-worker smoke` to check the stage tools."""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from redis import Redis
from redis.exceptions import RedisError
from rq import Worker
from rq.serializers import JSONSerializer

from . import __version__
from .settings import Settings, load_settings
from .smoke import STAGE_ENV_KEYS, run_smoke
from .tasks import utc_now

log = logging.getLogger("tm_worker")

QUEUES = ("tm-high", "tm-default")  # prepare and reduce first, so a finished job's reduce skips the chunks
CAPABILITIES_KEY = "tm:capabilities"
WORKER_TTL_S = 60  # RQ keeps a worker's key 60 s longer, so a dead worker shows for 2 minutes at most
JEV_PROBE_TIMEOUT_S = 10


def command_answers_help(
    cmd: Sequence[str], env: Mapping[str, str], timeout_s: float = JEV_PROBE_TIMEOUT_S
) -> bool:
    """True if `<cmd> --help` runs and exits 0. It gets only the stage environment, not the credentials."""
    stage_env = {k: env[k] for k in STAGE_ENV_KEYS if k in env}
    try:
        args = [*cmd, "--help"]
        done = subprocess.run(args, env=stage_env, capture_output=True, timeout=timeout_s, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def capabilities(
    settings: Settings,
    env: Mapping[str, str],
    jev_probe: Callable[[Sequence[str], Mapping[str, str]], bool] = command_answers_help,
) -> dict[str, object]:
    """What this worker can do. `jev` is Jev fusion; `jev_matching` also needs a working matcher command."""
    has_key = bool(env.get("OPENROUTER_API_KEY", "").strip())
    if not settings.jev_enabled:
        jev = jev_matching = {"available": False, "reason": "Jev is turned off on the worker."}
    elif not has_key:
        jev = jev_matching = {"available": False, "reason": "No Jev key is set on the worker."}
    else:
        jev = {"available": True, "reason": None}
        if jev_probe(settings.jev_match_cmd, env):
            jev_matching = jev
        else:
            jev_matching = {"available": False, "reason": "The Jev matcher is not installed on the worker."}
    if settings.calibrated_model_dir.is_dir():
        calibrated = {"available": True, "reason": None}
    else:
        calibrated = {"available": False, "reason": "The calibrated model is not on the worker."}
    return {
        "jev": jev,
        "jev_matching": jev_matching,
        "calibrated": calibrated,
        "chunk_rows": settings.chunk_rows,
        "worker_version": __version__,
        "written_at": utc_now(),
    }


def wait_for_redis(
    redis: Redis, tries: int = 30, delay_s: float = 1.0, sleep: Callable[[float], None] | None = None
) -> None:
    for attempt in range(1, tries + 1):
        try:
            redis.ping()
            return
        except RedisError as exc:
            log.warning("Redis not ready (%d of %d): %s", attempt, tries, type(exc).__name__)
            if attempt < tries:
                (sleep or time.sleep)(delay_s)
    raise SystemExit(f"Redis did not answer after {tries} tries")


def build_worker(redis: Redis) -> Worker:
    return Worker(list(QUEUES), connection=redis, serializer=JSONSerializer, worker_ttl=WORKER_TTL_S)


def run_worker(settings: Settings, env: Mapping[str, str]) -> int:
    redis = Redis.from_url(settings.redis_url)
    wait_for_redis(redis)
    redis.set(CAPABILITIES_KEY, json.dumps(capabilities(settings, env)))
    log.info("worker %s listening on %s", __version__, ", ".join(QUEUES))
    build_worker(redis).work()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="tm-worker", description=__doc__)
    sub = ap.add_subparsers(dest="command")
    smoke = sub.add_parser(
        "smoke", help="run ingestion, matching and fusion on small fixtures and check that fused.csv exists"
    )
    smoke.add_argument("--fixtures", type=Path, required=True, help="the tests/fixtures folder")
    smoke.add_argument(
        "--work-dir", type=Path, default=None, help="where to work (default: a temporary folder)"
    )
    return ap.parse_args(argv)


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    env = os.environ if env is None else env
    settings = load_settings(env)
    if args.command == "smoke":
        return run_smoke(settings, args.fixtures, args.work_dir)
    return run_worker(settings, env)
