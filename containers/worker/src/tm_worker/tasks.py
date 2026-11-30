"""The three RQ jobs. Skeleton: each marks its job failed with `not_implemented` until the pipeline lands."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Literal

from redis import Redis

from .settings import load_settings

log = logging.getLogger("tm_worker.tasks")

NOT_IMPLEMENTED_MESSAGE = "This step is not built yet."
# The stage a job is in while each step runs.
STAGE_OF_STEP = {"prepare": "preparing", "match_chunk": "matching", "reduce": "merging"}
Step = Literal["prepare", "match_chunk", "reduce"]

# Fails a job in one step, so no reader sees `error_code` while `state` is still queued.
# Returns 1 if it failed the job, 0 if it already has an error_code (first failure wins), -1 if it is gone.
FAIL_JOB_LUA = """
if redis.call('EXISTS', KEYS[1]) == 0 then return -1 end
if redis.call('HSETNX', KEYS[1], 'error_code', ARGV[1]) == 0 then return 0 end
redis.call('HSET', KEYS[1], 'state', 'failed', 'stage', ARGV[2], 'error_message', ARGV[3],
    'finished_at', ARGV[4])
return 1
"""


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect() -> Redis:
    return Redis.from_url(load_settings().redis_url, decode_responses=True)


def fail_not_implemented(job_id: str, step: Step, redis: Redis | None = None) -> bool:
    """Fail the job unless it is gone or already failed (first failure wins). True if this call failed it."""
    conn = redis or connect()
    args = ("not_implemented", STAGE_OF_STEP[step], NOT_IMPLEMENTED_MESSAGE, utc_now())
    outcome = conn.eval(FAIL_JOB_LUA, 1, f"tm:job:{job_id}", *args)
    if outcome == -1:
        log.warning("job %s has no record; %s does nothing", job_id, step)
    return outcome == 1


def prepare(job_id: str) -> None:
    """RQ id <job_id>-prepare, queue tm-high, timeout 1200 s."""
    fail_not_implemented(job_id, "prepare")


def match_chunk(job_id: str, chunk: int) -> None:
    """RQ id <job_id>-chunk-<kkk>, queue tm-default, timeout 2400 s."""
    fail_not_implemented(job_id, "match_chunk")


def reduce(job_id: str) -> None:
    """RQ id <job_id>-reduce, queue tm-high, timeout 2400 s."""
    fail_not_implemented(job_id, "reduce")
