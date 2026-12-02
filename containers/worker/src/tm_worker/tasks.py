"""The three RQ jobs: prepare, match_chunk and reduce. Each takes its claim and lease first."""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
import traceback
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from redis.exceptions import RedisError
from rq import Queue
from rq.serializers import JSONSerializer
from rq.timeouts import JobTimeoutException

from . import inputs, publish, stages
from .settings import Settings, load_settings
from .stages import StepFailed
from .state import (
    Ctx,
    Lease,
    abort_publish,
    begin_job,
    chunk_step,
    claim_key,
    fail_job,
    is_running,
    job_key,
    ok_key,
    record_split,
    reserve_publish,
    rq_id,
    set_stage,
    succeed_job,
    take_claim,
    update_chunk,
    utc_now,
    worker_name,
)

__all__ = ["match_chunk", "prepare", "reduce", "utc_now"]

log = logging.getLogger("tm_worker.tasks")

# The exact enqueue options of "RQ jobs" in the plan; the API uses the same.
PREPARE_TIMEOUT_S = 1200
RESULT_TTL_S = 86400
FAILURE_TTL_S = 604800
# An unexpected Python error ends the job with the failure code of the stage it was in.
UNEXPECTED_CODE = {
    "preparing": "ingestion_failed",
    "matching": "matching_failed",
    "merging": "merge_failed",
    "fusing": "fusion_failed",
    "publishing": "publish_failed",
}
CHUNK_OUTPUTS = ("membership.csv", "pairs.csv", "metrics.json", "score.json")
JEV_CHUNK_OUTPUTS = ("jev_pairs.csv", "jev.json")
MERGED_OUTPUTS = ("membership.csv", "pairs.csv")


# ---- enqueueing -------------------------------------------------------------------------------------------


def enqueue(ctx: Ctx, queue: str, func: str, args: list[Any], job_id: str, timeout_s: int) -> None:
    Queue(queue, connection=ctx.rq, serializer=JSONSerializer).enqueue(
        f"tm_worker.tasks.{func}",
        args=args,
        job_id=job_id,
        job_timeout=timeout_s,
        result_ttl=RESULT_TTL_S,
        failure_ttl=FAILURE_TTL_S,
    )


def enqueue_prepare(ctx: Ctx, job_id: str) -> None:
    enqueue(ctx, "tm-high", "prepare", [job_id], rq_id(job_id, "prepare"), PREPARE_TIMEOUT_S)


def enqueue_chunk(ctx: Ctx, job_id: str, k: int) -> None:
    timeout = ctx.settings.timeout_chunk_s
    enqueue(ctx, "tm-default", "match_chunk", [job_id, k], rq_id(job_id, chunk_step(k)), timeout)


def enqueue_reduce(ctx: Ctx, job_id: str) -> None:
    timeout = ctx.settings.timeout_reduce_s
    enqueue(ctx, "tm-high", "reduce", [job_id], rq_id(job_id, "reduce"), timeout)


# ---- helpers ----------------------------------------------------------------------------------------------


class Progress:
    """The job stage a step has reached, so a failure names the stage it happened in."""

    def __init__(self, stage: str):
        self.stage = stage


def job_log_path(settings: Settings, job_id: str, step: str) -> Path:
    return settings.jobs_dir / job_id / "logs" / f"{step}.log"


def log_traceback(settings: Settings, job_id: str, step: str) -> None:
    """The traceback goes to the job's log and the worker's log, never to Redis."""
    text = traceback.format_exc()
    log.error("job %s, %s: unexpected error\n%s", job_id, step, text)
    try:
        path = job_log_path(settings, job_id, step)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n== unexpected error\n{text}")
    except OSError:
        pass


def classify(exc: Exception, stage: str) -> tuple[str, str]:
    """(error code, job stage) for an exception that ends a step."""
    if isinstance(exc, StepFailed):
        return exc.code, exc.stage
    if isinstance(exc, inputs.InputError):
        return exc.code, stage
    if isinstance(exc, JobTimeoutException):  # RQ's own timeout
        return "stage_timeout", stage
    return UNEXPECTED_CODE.get(stage, "matching_failed"), stage


def run_guarded(
    ctx: Ctx,
    job_id: str,
    step: str,
    stage: str,
    body: Callable[[Progress], None],
    on_fail: Callable[[str], None] | None = None,
) -> None:
    """Run a step's body. On any error: record it in the job (first failure wins), then re-raise for RQ."""
    progress = Progress(stage)
    try:
        body(progress)
    except Exception as exc:
        if not isinstance(exc, StepFailed | inputs.InputError | JobTimeoutException):
            log_traceback(ctx.settings, job_id, step)
        code, at = classify(exc, progress.stage)
        try:
            fail_job(ctx, job_id, code, at)
            if on_fail is not None:
                on_fail(code)
        except RedisError as redis_error:  # reconcile fails the job later
            log.error("job %s: could not record %s: %s", job_id, code, type(redis_error).__name__)
        raise


def hook_delay(seconds: float) -> None:
    """The slow-source test hook."""
    time.sleep(seconds)


def load_spec(job: Path) -> dict[str, Any]:
    try:
        spec = json.loads((job / "spec.json").read_text(encoding="utf-8"))
        spec["source_name"], spec["mappings"]
    except (OSError, ValueError, KeyError, TypeError):
        raise inputs.InputError("ingestion_failed", "spec.json is missing or unreadable") from None
    spec.setdefault("matching_method", "splink")
    spec.setdefault("fusion_method", "tuned")
    return spec


def run_id_of(created_at: str, job_id: str) -> str:
    """upload-<YYYYMMDD-HHMMSS>-<first 8 of job_id>, the time being the job's created_at in UTC."""
    stamp = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    return f"upload-{stamp:%Y%m%d-%H%M%S}-{job_id[:8]}"


def check_methods(settings: Settings, spec: dict[str, Any]) -> None:
    """Fail early, before any long work, when a chosen method cannot run on this worker."""
    matching, fusion = spec["matching_method"], spec["fusion_method"]
    if "jev" in (matching, fusion) and not (
        settings.jev_enabled and os.environ.get("OPENROUTER_API_KEY", "").strip()
    ):
        raise StepFailed("jev_unavailable", "preparing", "Jev is off or has no key on this worker")
    if fusion == "calibrated" and (matching == "jev" or not settings.calibrated_model_dir.is_dir()):
        raise StepFailed("fusion_failed", "preparing", "the calibrated method is not available")


# ---- prepare ----------------------------------------------------------------------------------------------


def prepare(job_id: str) -> None:
    """RQ id <job_id>-prepare, queue tm-high, timeout 1200 s."""
    with Ctx(load_settings()) as ctx:
        run_prepare(ctx, job_id)


def run_prepare(ctx: Ctx, job_id: str) -> None:
    if ctx.redis.hget(job_key(job_id), "state") != "queued":
        log.info("job %s is not queued; prepare does nothing", job_id)
        return
    if not take_claim(ctx, job_id, "prepare"):
        log.info("job %s: prepare was already taken", job_id)
        return
    with Lease(ctx, job_id, "prepare"):
        if not begin_job(ctx, job_id):
            return
        run_guarded(ctx, job_id, "prepare", "preparing", lambda prog: prepare_body(ctx, job_id))


def prepare_body(ctx: Ctx, job_id: str) -> None:
    settings = ctx.settings
    job = settings.jobs_dir / job_id
    deadline = stages.Deadline(settings.timeout_prepare_s)
    spec = load_spec(job)
    source, mappings = spec["source_name"], spec["mappings"]
    check_methods(settings, spec)

    sizes = prepare_files(
        settings, job, source, mappings, deadline, job_log_path(settings, job_id, "prepare")
    )
    # Before the first enqueue, so reduce can never write `merging` before `matching`.
    if not record_split(ctx, job_id, sizes):
        log.warning("job %s is no longer running; prepare stops before queueing the chunks", job_id)
        return
    for k in range(len(sizes)):
        enqueue_chunk(ctx, job_id, k)


def prepare_files(
    settings: Settings,
    job: Path,
    source: str,
    mappings: list[dict[str, str]],
    deadline: stages.Deadline,
    logfile: Path,
) -> list[int]:
    data = job / "input" / "data"
    benchmark = inputs.copy_benchmark(settings.baseline_data_dir, data)
    if source in benchmark:
        raise inputs.InputError("ingestion_failed", f"{source} is the name of a benchmark source")
    inputs.write_upload(job / "input" / "upload.csv", mappings, source, data / f"{source}.csv")
    mapping_csv = job / "input" / "schema_mapping.csv"
    bench_mapping = settings.baseline_mapping.read_text(encoding="utf-8")
    mapping_csv.write_text(inputs.compose_mapping(bench_mapping, source, mappings), encoding="utf-8")
    inputs.check_coverage(data, mapping_csv)  # before any Gemini path
    (job / "labels-empty").mkdir(exist_ok=True)

    env = stages.stage_env(os.environ)
    stages.run_stage(
        stages.INGEST,
        stages.ingest_cmd(settings, job),
        env,
        deadline.left(),
        logfile,
    )
    sizes = inputs.split_chunks(job / "normalized", source, job, settings.chunk_rows)
    if not sizes:
        raise inputs.InputError("ingestion_failed", "no upload rows after ingestion")
    return sizes


# ---- match_chunk ------------------------------------------------------------------------------------------


def match_chunk(job_id: str, chunk: int) -> None:
    """RQ id <job_id>-chunk-<kkk>, queue tm-default, timeout 2400 s."""
    with Ctx(load_settings()) as ctx:
        run_match_chunk(ctx, job_id, chunk)


def run_match_chunk(ctx: Ctx, job_id: str, k: int) -> None:
    step = chunk_step(k)
    if not take_claim(ctx, job_id, step):
        log.info("job %s: %s was already taken", job_id, step)
        return
    with Lease(ctx, job_id, step):
        if not is_running(ctx, job_id):
            update_chunk(ctx, job_id, k, state="skipped", finished_at=utc_now())
            return
        update_chunk(ctx, job_id, k, state="running", worker=worker_name(), started_at=utc_now())

        def failed(code: str) -> None:
            update_chunk(ctx, job_id, k, state="failed", finished_at=utc_now(), error_code=code)

        run_guarded(ctx, job_id, step, "matching", lambda prog: match_body(ctx, job_id, k, prog), failed)
        update_chunk(ctx, job_id, k, state="succeeded", finished_at=utc_now())
        finish_chunk(ctx, job_id, k)


def match_body(ctx: Ctx, job_id: str, k: int, prog: Progress) -> None:
    settings = ctx.settings
    job = settings.jobs_dir / job_id
    deadline = stages.Deadline(settings.timeout_chunk_s)
    spec = load_spec(job)
    total = int(ctx.redis.hget(job_key(job_id), "chunks_total") or 1)
    if settings.test_hooks and settings.test_slow_source == spec["source_name"] and settings.test_delay_s:
        hook_delay(settings.test_delay_s)
    logfile = job_log_path(settings, job_id, chunk_step(k))
    match_files(settings, job, k, spec, total, deadline, logfile)


def match_files(
    settings: Settings,
    job: Path,
    k: int,
    spec: dict[str, Any],
    total: int,
    deadline: stages.Deadline,
    logfile: Path,
) -> None:
    stages.run_stage(
        stages.MATCH,
        stages.match_cmd(settings, job, k),
        stages.stage_env(os.environ),
        deadline.left(),
        logfile,
    )
    out = job / "chunks" / f"{k:03d}" / "matching"
    if spec["matching_method"] == "jev":
        jev_cmd = stages.jev_match_cmd(settings, job, k, spec["source_name"], total)
        (job / "jev").mkdir(exist_ok=True)
        env = stages.stage_env(os.environ, jev=True)
        stages.run_stage(stages.JEV_MATCH, jev_cmd, env, deadline.left(), logfile)
    wanted = CHUNK_OUTPUTS + (JEV_CHUNK_OUTPUTS if spec["matching_method"] == "jev" else ())
    missing = [name for name in wanted if not (out / name).is_file()]
    if missing:
        code = "jev_error" if all(m in JEV_CHUNK_OUTPUTS for m in missing) else "matching_failed"
        raise StepFailed(code, "matching", f"matching wrote no {', '.join(missing)}")


def finish_chunk(ctx: Ctx, job_id: str, k: int) -> bool:
    """Fan-in: when the last chunk has succeeded, exactly one worker queues reduce. True if this call did."""
    try:
        conn = ctx.redis
        conn.sadd(ok_key(job_id), str(k))
        total = conn.hget(job_key(job_id), "chunks_total")
        if total is None or conn.scard(ok_key(job_id)) != int(total):
            return False
        if not is_running(ctx, job_id):  # failed meanwhile: no reduce
            return False
        if not conn.set(claim_key(job_id, "reduce-enqueue"), "1", nx=True):
            return False
        enqueue_reduce(ctx, job_id)
        return True
    except RedisError as exc:  # reconcile finds a job that never got its reduce
        log.error("job %s: could not queue reduce: %s", job_id, type(exc).__name__)
        return False


# ---- reduce -----------------------------------------------------------------------------------------------


def reduce(job_id: str) -> None:
    """RQ id <job_id>-reduce, queue tm-high, timeout 2400 s."""
    with Ctx(load_settings()) as ctx:
        run_reduce(ctx, job_id)


def all_chunks_done(ctx: Ctx, job_id: str) -> bool:
    total = ctx.redis.hget(job_key(job_id), "chunks_total")
    return total is not None and ctx.redis.scard(ok_key(job_id)) == int(total)


def run_reduce(ctx: Ctx, job_id: str) -> None:
    # Checked before the claim, so a reduce started too early cannot use up the one the fan-in queues.
    if not (is_running(ctx, job_id) and all_chunks_done(ctx, job_id)):
        log.info("job %s is not running with every chunk done; reduce does nothing", job_id)
        return
    if not take_claim(ctx, job_id, "reduce"):
        log.info("job %s: reduce was already taken", job_id)
        return
    with Lease(ctx, job_id, "reduce"):
        if not is_running(ctx, job_id):
            return
        run_guarded(ctx, job_id, "reduce", "merging", lambda prog: reduce_body(ctx, job_id, prog))


def reduce_body(ctx: Ctx, job_id: str, prog: Progress) -> None:
    settings = ctx.settings
    job = settings.jobs_dir / job_id
    deadline = stages.Deadline(settings.timeout_reduce_s)
    record = ctx.redis.hgetall(job_key(job_id))
    spec = load_spec(job)
    source, method = spec["source_name"], spec["fusion_method"]
    total = int(record["chunks_total"])
    jev_matching = spec["matching_method"] == "jev"
    logfile = job_log_path(settings, job_id, "reduce")
    run_id = run_id_of(record["created_at"], job_id)

    if not set_stage(ctx, job_id, "merging"):
        return
    merge_files(settings, job, source, total, jev_matching, deadline, logfile)

    prog.stage = "fusing"
    if not set_stage(ctx, job_id, "fusing"):
        return
    if settings.test_hooks and settings.test_fail_once_source == source and not record.get("retry_of"):
        raise StepFailed("fusion_failed", "fusing", "test hook: fail once")
    fuse = stages.FUSE_JEV if method == "jev" else stages.FUSE
    fuse_env = stages.stage_env(os.environ, jev=method == "jev")
    if method == "jev":
        settings.jev_cache_dir.mkdir(parents=True, exist_ok=True)
    stages.run_stage(
        fuse, stages.fuse_cmd(settings, job, run_id, source, method), fuse_env, deadline.left(), logfile
    )

    prog.stage = "publishing"
    if not set_stage(ctx, job_id, "publishing"):
        return
    staged = job / "staging" / run_id
    publish.check_run(staged, run_id, source)
    publish.check_free(run_id, settings.runs_dir, settings.app_runs_dir)
    publish.write_marker(job, run_id, source)
    if not reserve_publish(ctx, job_id, run_id):
        log.warning("job %s is no longer running; nothing is published", job_id)
        return
    try:
        publish.rename_into(staged, settings.app_runs_dir, run_id)
    except Exception:
        if not publish.already_published(staged, settings.app_runs_dir, run_id, source):
            abort_publish(ctx, job_id, run_id)
            raise
        log.warning("job %s: run %s was already published by another worker; adopting it", job_id, run_id)
    succeeded = succeed_job(ctx, job_id, run_id)
    if not succeeded:
        log.warning("job %s failed while its run %s was being published", job_id, run_id)
    publish.cleanup_job(job, settings.model_store, source)
    if succeeded:
        publish.clear_marker(job)  # last, so a crash during cleanup is finished by reconcile


def merge_files(
    settings: Settings,
    job: Path,
    source: str,
    total: int,
    jev_matching: bool,
    deadline: stages.Deadline,
    logfile: Path,
) -> None:
    merged = job / "matching"
    if total > 1 or jev_matching:
        merge_cmd = stages.merge_cmd(settings, job, total, source, jev_matching)
        stages.run_stage(stages.MERGE, merge_cmd, stages.stage_env(os.environ), deadline.left(), logfile)
    else:
        merged.mkdir(parents=True, exist_ok=True)
        for name in ("membership.csv", "pairs.csv", "metrics.json"):
            shutil.copy2(job / "chunks" / "000" / "matching" / name, merged / name)
    missing = [name for name in MERGED_OUTPUTS if not (merged / name).is_file()]
    if missing:
        raise StepFailed("merge_failed", "merging", f"merge wrote no {', '.join(missing)}")
