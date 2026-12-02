"""The `tm-worker` command: runs the RQ worker, or `tm-worker smoke` to check the stage tools."""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from redis import Redis
from redis.exceptions import RedisError
from rq import Worker
from rq.serializers import JSONSerializer

from . import __version__
from .reconcile import reconcile_loop
from .settings import Settings, load_settings
from .smoke import run_smoke
from .stages import STAGE_ENV_KEYS
from .state import Ctx, utc_now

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
        if not jev_probe(settings.jev_match_cmd, env):
            jev_matching = {"available": False, "reason": "The Jev matcher is not installed on the worker."}
        elif not jev_probe([*settings.matching_cmd, "merge"], env):  # merging the chunks needs part M's stage
            jev_matching = {
                "available": False,
                "reason": "The matching tool in the worker has no merge stage.",
            }
        else:
            jev_matching = jev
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
    stop = threading.Event()
    reconciler = Ctx(settings)  # its own connections: the reconcile thread never shares one with RQ
    threading.Thread(target=reconcile_loop, args=(reconciler, stop), name="reconcile", daemon=True).start()
    log.info("worker %s listening on %s", __version__, ", ".join(QUEUES))
    try:
        build_worker(redis).work()
    finally:
        stop.set()
        reconciler.close()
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
    once = sub.add_parser("run-once", help="process one staged Splink and tuned fusion job without Redis")
    once.add_argument("job_dir", type=Path, help="staged folder named for the job ID")
    sub.add_parser("run-cloud", help="process one accepted job from private cloud storage")
    local = sub.add_parser(
        "submit-local", help="start a job without the API: tm-worker submit-local <csv> <mapping csv>"
    )
    local.add_argument("upload", type=Path, help="the CSV to add as a new source")
    local.add_argument("mapping", type=Path, help="its confirmed mapping, in the form of schema_mapping.csv")
    local.add_argument("--matching-method", choices=["splink", "jev"], default="splink")
    local.add_argument("--fusion-method", choices=["tuned", "calibrated", "jev"], default="tuned")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    env = os.environ if env is None else env
    settings = load_settings(env)
    if args.command == "smoke":
        return run_smoke(settings, args.fixtures, args.work_dir)
    if args.command == "run-once":
        from .inputs import InputError
        from .once import run_once
        from .stages import StepFailed

        try:
            print(run_once(settings, args.job_dir))
        except StepFailed as exc:
            log.error("run-once: %s", exc)
            return 3 if exc.code == "publish_conflict" else 1
        except (InputError, OSError, ValueError) as exc:
            log.error("run-once failed: %s", exc)
            return 1
        return 0
    if args.command == "submit-local":
        return submit_local_command(settings, args)
    if args.command == "run-cloud":
        from .cloud import run_cloud

        return run_cloud(settings, env)
    return run_worker(settings, env)


def submit_local_command(settings: Settings, args: argparse.Namespace) -> int:
    from .local import SubmitError, submit_local

    with Ctx(settings) as ctx:
        try:
            job_id = submit_local(ctx, args.upload, args.mapping, args.matching_method, args.fusion_method)
        except (SubmitError, OSError) as exc:
            print(f"submit-local: FAILED: {exc}")
            return 1
    print(job_id)
    return 0
