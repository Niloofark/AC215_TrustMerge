"""Job state in Redis: key names, guarded writes, claims, leases and the chunk entries."""

from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import threading
from datetime import UTC, datetime
from types import TracebackType

from redis import Redis
from redis.backoff import ExponentialBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from .settings import Settings

log = logging.getLogger("tm_worker.state")

JOBS_KEY = "tm:jobs"
LEASE_TTL_S = 30
LEASE_RENEW_S = 10

# What the job's record says when it fails, per error code. Never stderr, paths or secrets.
ERROR_MESSAGES = {
    "not_implemented": "This step is not built yet.",
    "mapping_incomplete": "The column mapping does not cover every source.",
    "ingestion_failed": "The upload could not be read or prepared.",
    "matching_failed": "Matching failed.",
    "merge_failed": "Merging the matches of the chunks failed.",
    "fusion_failed": "Fusion failed.",
    "publish_failed": "The finished run could not be published.",
    "publish_conflict": "A run with this ID already exists.",
    "stage_timeout": "A step took too long and was stopped.",
    "worker_lost": "The worker stopped while this job was running.",
    "jev_unavailable": "The Jev method is not available.",
    "jev_budget_exceeded": "The Jev spending limit for this run was reached.",
    "jev_error": "The Jev service returned an error.",
}


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def job_key(job_id: str) -> str:
    return f"tm:job:{job_id}"


def chunks_key(job_id: str) -> str:
    return f"tm:job:{job_id}:chunks"


def ok_key(job_id: str) -> str:
    return f"tm:job:{job_id}:ok"


def claim_key(job_id: str, step: str) -> str:
    return f"tm:job:{job_id}:claim:{step}"


def lease_key(job_id: str, step: str) -> str:
    return f"tm:job:{job_id}:lease:{step}"


def publish_key(job_id: str) -> str:
    return f"tm:job:{job_id}:publish"


def publish_recovery_key(job_id: str) -> str:
    return f"tm:job:{job_id}:publish-recovery"


def chunk_step(k: int) -> str:
    return f"chunk-{k:03d}"


def rq_id(job_id: str, step: str) -> str:
    """The fixed RQ job ID of a step ("prepare", "chunk-000", "reduce")."""
    return f"{job_id}-{step}"


class Ctx:
    """The settings and two Redis clients: text for the job state, bytes for RQ."""

    def __init__(self, settings: Settings):
        self.settings = settings
        retry = Retry(ExponentialBackoff(cap=2, base=0.2), retries=6)  # rides out a Redis restart
        opts = {"retry": retry, "health_check_interval": 30}
        self.redis = Redis.from_url(settings.redis_url, decode_responses=True, **opts)
        self.rq = Redis.from_url(settings.redis_url, **opts)

    def close(self) -> None:
        for conn in (self.redis, self.rq):
            try:
                conn.close()
            except RedisError:
                pass

    def __enter__(self) -> Ctx:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ---- guarded writes (one Lua call each, so a reader never sees half a change) ------------------------------

# Fails a job. 1 = failed now, 0 = it already has an error_code or has succeeded, -1 = no such job.
# ARGV: code, stage ("" keeps the current one), message, time.
FAIL_LUA = """
local key = KEYS[1]
if redis.call('EXISTS', key) == 0 then return -1 end
if redis.call('HGET', key, 'state') == 'succeeded' then return 0 end
if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
if redis.call('HSETNX', key, 'error_code', ARGV[1]) == 0 then return 0 end
local stage = ARGV[2]
if stage == '' then stage = redis.call('HGET', key, 'stage') or 'queued' end
redis.call('HSET', key, 'state', 'failed', 'stage', stage, 'error_message', ARGV[3], 'finished_at', ARGV[4])
return 1
"""

# Reserve the publish commit. A failure cannot become terminal until this key is removed.
# ARGV: run_id.
RESERVE_PUBLISH_LUA = """
local key = KEYS[1]
local state, errored = redis.call('HGET', key, 'state'), redis.call('HEXISTS', key, 'error_code')
if state ~= 'running' or errored == 1 then return 0 end
local current = redis.call('GET', KEYS[2])
if current and current ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], ARGV[1])
return 1
"""

# queued -> running. ARGV: time.
BEGIN_LUA = """
local key = KEYS[1]
local state, errored = redis.call('HGET', key, 'state'), redis.call('HEXISTS', key, 'error_code')
if state ~= 'queued' or errored == 1 then return 0 end
redis.call('HSET', key, 'state', 'running', 'stage', 'preparing', 'started_at', ARGV[1])
return 1
"""

# Sets the stage while the job is running and has no error. ARGV: stage.
STAGE_LUA = """
local key = KEYS[1]
local state, errored = redis.call('HGET', key, 'state'), redis.call('HEXISTS', key, 'error_code')
if state ~= 'running' or errored == 1 then return 0 end
redis.call('HSET', key, 'stage', ARGV[1])
return 1
"""

# After the split: chunks_total, one queued entry per chunk and stage matching, in one step.
# KEYS: job, chunks. ARGV: total, then field/value pairs of the chunk entries.
SPLIT_LUA = """
local key = KEYS[1]
local state, errored = redis.call('HGET', key, 'state'), redis.call('HEXISTS', key, 'error_code')
if state ~= 'running' or errored == 1 then return 0 end
redis.call('HSET', key, 'chunks_total', ARGV[1], 'stage', 'matching')
redis.call('DEL', KEYS[2])
redis.call('HSET', KEYS[2], unpack(ARGV, 2))
return 1
"""

# running -> succeeded. ARGV: run_id, time.
SUCCEED_LUA = """
local key = KEYS[1]
local state, errored = redis.call('HGET', key, 'state'), redis.call('HEXISTS', key, 'error_code')
if state ~= 'running' or errored == 1 then return 0 end
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end
redis.call('HSET', key, 'state', 'succeeded', 'stage', 'done', 'run_id', ARGV[1], 'finished_at', ARGV[2])
redis.call('DEL', KEYS[2])
return 1
"""

# End a reserved publish as a failure. ARGV: run_id, code, stage, message, time, lock token.
# A token ('' = none) must still own the lock in KEYS[3]: a recoverer that lost it cannot abort.
ABORT_PUBLISH_LUA = """
local key = KEYS[1]
if ARGV[6] ~= '' and redis.call('GET', KEYS[3]) ~= ARGV[6] then return 0 end
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end
if redis.call('HGET', key, 'state') ~= 'running' then return 0 end
redis.call('HSET', key, 'state', 'failed', 'error_code', ARGV[2], 'stage', ARGV[3],
           'error_message', ARGV[4], 'finished_at', ARGV[5])
redis.call('DEL', KEYS[2])
return 1
"""


# Renew or release a lock only while its token is still the one in the key. ARGV: token, new life (s).
RENEW_LOCK_LUA = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('EXPIRE', KEYS[1], ARGV[2])
"""
RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('DEL', KEYS[1])
"""


def fail_job(ctx: Ctx, job_id: str, code: str, stage: str | None = None) -> bool:
    """First failure wins. True if this call failed the job."""
    args = (code, stage or "", ERROR_MESSAGES[code], utc_now())
    outcome = ctx.redis.eval(FAIL_LUA, 2, job_key(job_id), publish_key(job_id), *args)
    if outcome == -1:
        log.warning("job %s has no record; nothing to fail with %s", job_id, code)
    return outcome == 1


def begin_job(ctx: Ctx, job_id: str) -> bool:
    return ctx.redis.eval(BEGIN_LUA, 1, job_key(job_id), utc_now()) == 1


def set_stage(ctx: Ctx, job_id: str, stage: str) -> bool:
    return ctx.redis.eval(STAGE_LUA, 1, job_key(job_id), stage) == 1


def is_running(ctx: Ctx, job_id: str) -> bool:
    """True while the job is running and has no error."""
    state, error = ctx.redis.hmget(job_key(job_id), "state", "error_code")
    return state == "running" and error is None


def record_split(ctx: Ctx, job_id: str, rows: list[int]) -> bool:
    """Write chunks_total, a queued entry for each chunk and stage matching, only while the job is running."""
    args: list[str] = [str(len(rows))]
    for k, n in enumerate(rows):
        args += [str(k), json.dumps(chunk_entry("queued", n))]
    return ctx.redis.eval(SPLIT_LUA, 2, job_key(job_id), chunks_key(job_id), *args) == 1


def succeed_job(ctx: Ctx, job_id: str, run_id: str) -> bool:
    return ctx.redis.eval(SUCCEED_LUA, 2, job_key(job_id), publish_key(job_id), run_id, utc_now()) == 1


def reserve_publish(ctx: Ctx, job_id: str, run_id: str) -> bool:
    return ctx.redis.eval(RESERVE_PUBLISH_LUA, 2, job_key(job_id), publish_key(job_id), run_id) == 1


def abort_publish(
    ctx: Ctx, job_id: str, run_id: str, code: str = "publish_failed", lock: RecoveryLock | None = None
) -> bool:
    """Fail a reserved publish. With a `lock`, only while it still owns the recovery lock."""
    args = (run_id, code, "publishing", ERROR_MESSAGES[code], utc_now(), lock.token if lock else "")
    keys = (job_key(job_id), publish_key(job_id), publish_recovery_key(job_id))
    return ctx.redis.eval(ABORT_PUBLISH_LUA, 3, *keys, *args) == 1


# ---- chunk entries ----------------------------------------------------------------------------------------


def chunk_entry(state: str, rows: int, **more: object) -> dict[str, object]:
    return {
        "state": state,
        "rows": rows,
        "worker": None,
        "started_at": None,
        "finished_at": None,
        "error_code": None,
    } | more


def update_chunk(ctx: Ctx, job_id: str, k: int, **changes: object) -> None:
    """Change fields of chunk k's entry. Only chunk k's own job calls this, so there is no race."""
    raw = ctx.redis.hget(chunks_key(job_id), str(k))
    entry = json.loads(raw) if raw else chunk_entry("queued", 1)
    entry.update(changes)
    ctx.redis.hset(chunks_key(job_id), str(k), json.dumps(entry))


def chunk_states(ctx: Ctx, job_id: str) -> dict[int, dict[str, object]]:
    return {int(k): json.loads(v) for k, v in ctx.redis.hgetall(chunks_key(job_id)).items()}


# ---- claims and leases ------------------------------------------------------------------------------------


def take_claim(ctx: Ctx, job_id: str, step: str) -> bool:
    """The first worker to ask owns the step; a duplicate delivery gets False."""
    return bool(ctx.redis.set(claim_key(job_id, step), "1", nx=True))


def worker_name() -> str:
    try:
        from rq import get_current_job

        current = get_current_job()
        if current is not None and current.worker_name:
            return str(current.worker_name)
    except Exception:  # not inside RQ
        pass
    return f"{socket.gethostname()}:{os.getpid()}"


class Lease:
    """A short-lived key a step renews while it runs. If it expires, the worker died."""

    def __init__(self, ctx: Ctx, job_id: str, step: str):
        self.ctx, self.key, self.step = ctx, lease_key(job_id, step), step
        test_ttl_s = ctx.settings.test_recovery_ttl_s
        self._ttl_s = test_ttl_s or LEASE_TTL_S
        self._renew_s = test_ttl_s / 3 if test_ttl_s else LEASE_RENEW_S
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _take(self) -> bool:
        self.ctx.redis.set(self.key, worker_name(), ex=self._ttl_s)
        return True

    def _renew_once(self) -> None:
        self._take()

    def _renew(self) -> None:
        while not self._stop.wait(self._renew_s):
            try:
                self._renew_once()
            except RedisError as exc:  # keep going: Redis may be restarting
                log.warning("lease %s: could not renew: %s", self.step, type(exc).__name__)

    def _drop(self) -> None:
        self.ctx.redis.delete(self.key)

    def acquire(self) -> bool:
        """Take the key and start renewing it. False if it could not be taken."""
        if not self._take():
            return False
        self._thread = threading.Thread(target=self._renew, name=f"lease-{self.step}", daemon=True)
        self._thread.start()
        return True

    def release(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            self._drop()
        except RedisError:
            log.warning("lease %s: could not release it", self.step)

    def __enter__(self) -> Lease:
        self.acquire()
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.release()


class LockBusy(Exception):
    """Another owner holds the lock."""


class RecoveryLock(Lease):
    """The publish-recovery lock: one owner, renewed while it works; renew and release check the token."""

    def __init__(self, ctx: Ctx, job_id: str):
        super().__init__(ctx, job_id, "publish-recovery")
        self.key = publish_recovery_key(job_id)
        self.token = secrets.token_hex(16)
        self.lost = False

    def _take(self) -> bool:
        return bool(self.ctx.redis.set(self.key, self.token, nx=True, ex=self._ttl_s))

    def _renew_once(self) -> None:
        if self.ctx.redis.eval(RENEW_LOCK_LUA, 1, self.key, self.token, self._ttl_s) != 1:
            self.lost = True  # it expired and may belong to another owner now
            self._stop.set()

    def _drop(self) -> None:
        self.ctx.redis.eval(RELEASE_LOCK_LUA, 1, self.key, self.token)

    def held(self) -> bool:
        """True while this owner still holds the lock. Check right before a change that cannot be undone."""
        return not self.lost and self.ctx.redis.get(self.key) == self.token

    def __enter__(self) -> RecoveryLock:
        if not self.acquire():
            raise LockBusy(self.key)
        return self
