"""The three RQ jobs. Skeleton: each marks its job failed with `not_implemented` until the pipeline lands."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from redis import Redis

from .settings import load_settings

log = logging.getLogger("tm_worker.tasks")

NOT_IMPLEMENTED_MESSAGE = "This step is not built yet."
# The stage a job is in while each step runs.
STAGE_OF_STEP = {"prepare": "preparing", "match_chunk": "matching", "reduce": "merging"}


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect() -> Redis:
    return Redis.from_url(load_settings().redis_url, decode_responses=True)


def fail_not_implemented(job_id: str, step: str, redis: Redis | None = None) -> bool:
    """Fail the job unless it is gone or already failed (first failure wins). True if this call failed it."""
    conn = redis or connect()
    key = f"tm:job:{job_id}"
    if not conn.exists(key):
        log.warning("job %s has no record; %s does nothing", job_id, step)
        return False
    if not conn.hsetnx(key, "error_code", "not_implemented"):
        return False
    conn.hset(
        key,
        mapping={
            "state": "failed",
            "stage": STAGE_OF_STEP[step],
            "error_message": NOT_IMPLEMENTED_MESSAGE,
            "finished_at": utc_now(),
        },
    )
    return True


def prepare(job_id: str) -> None:
    """RQ id <job_id>-prepare, queue tm-high, timeout 1200 s."""
    fail_not_implemented(job_id, "prepare")


def match_chunk(job_id: str, chunk: int) -> None:
    """RQ id <job_id>-chunk-<kkk>, queue tm-default, timeout 2400 s."""
    fail_not_implemented(job_id, "match_chunk")


def reduce(job_id: str) -> None:
    """RQ id <job_id>-reduce, queue tm-high, timeout 2400 s."""
    fail_not_implemented(job_id, "reduce")
