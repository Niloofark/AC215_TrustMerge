"""Reconcile: finds running jobs whose worker died, and fails them with `worker_lost`."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime

from redis.exceptions import RedisError

from . import local, publish
from .state import JOBS_KEY, Ctx, chunk_step, fail_job, job_key, lease_key, ok_key, rq_id

log = logging.getLogger("tm_worker.reconcile")

INTERVAL_S = 30
QUEUED_GRACE_S = 60  # a queued job younger than this may not have been enqueued yet
BATCH_SIZE = 1000
# A step is alive if it holds a lease, or its RQ job waits in a queue. RQ's `started` is not enough: it stays
# set for about ten minutes after a worker is killed, and every step takes its lease first.
RQ_WAITING = {"queued", "deferred", "scheduled"}


def age_s(created_at: str | None, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat((created_at or "").replace("Z", "+00:00"))).total_seconds()
    except ValueError:
        return 0.0


def next_steps(ctx: Ctx, job_id: str, record: dict[str, str], now: datetime) -> list[str]:
    """The steps a job is waiting on: prepare, the chunks not yet succeeded, or reduce."""
    if record.get("state") == "queued":
        if age_s(record.get("created_at"), now) <= QUEUED_GRACE_S:
            return []
        return ["submit-local"] if local.is_submitting(ctx, job_id) else ["prepare"]
    if record.get("state") != "running":
        return []
    if record.get("stage") == "publishing":
        return ["reduce"]
    if "chunks_total" not in record:
        return ["prepare"]
    total = int(record["chunks_total"])
    done = {int(k) for k in ctx.redis.smembers(ok_key(job_id))}
    pending = [chunk_step(k) for k in range(total) if k not in done]
    return pending or ["reduce"]


def step_alive(ctx: Ctx, job_id: str, step: str) -> bool:
    if ctx.redis.exists(lease_key(job_id, step)):
        return True
    status = ctx.rq.hget(f"rq:job:{rq_id(job_id, step)}", "status")
    return status is not None and status.decode() in RQ_WAITING


class Reconciler:
    """Each pass looks at every unfinished job. A step dead on two passes in a row fails its job."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.dead: set[tuple[str, str]] = set()  # (job, step) seen dead on the last pass

    def run_pass(self, now: datetime | None = None) -> list[str]:
        """One pass. Returns the jobs it failed."""
        now = now or datetime.now(UTC)
        ctx = self.ctx
        dead_now: set[tuple[str, str]] = set()
        failed: list[str] = []
        cursor = 0
        while True:
            cursor, entries = ctx.redis.zscan(JOBS_KEY, cursor=cursor, count=BATCH_SIZE)
            job_ids = [job_id for job_id, _score in entries]
            pipe = ctx.redis.pipeline(transaction=False)
            for job_id in job_ids:
                pipe.hgetall(job_key(job_id))
            records = pipe.execute()
            for job_id, record in zip(job_ids, records, strict=True):
                if record.get("state") == "succeeded" and publish.recover_commit(ctx, job_id, record):
                    continue
                for step in next_steps(ctx, job_id, record, now):
                    if step_alive(ctx, job_id, step):
                        continue
                    if (job_id, step) in self.dead:
                        if step == "reduce" and publish.has_pending_commit(ctx, job_id, record):
                            publish.recover_commit(ctx, job_id, record)
                            break
                        if step == "submit-local":
                            outcome = local.recover_submission(ctx, job_id, record, now)
                            if outcome == "failed":
                                failed.append(job_id)
                            if outcome is not None:
                                break
                        if fail_job(ctx, job_id, "worker_lost"):
                            log.warning("job %s: %s has no lease and no queued job; it is lost", job_id, step)
                            failed.append(job_id)
                        break
                    dead_now.add((job_id, step))
            if cursor == 0:
                break
        self.dead = dead_now
        return failed


def reconcile_loop(ctx: Ctx, stop: threading.Event, interval_s: float | None = None) -> None:
    """Run at start, then every interval, until `stop` is set. A Redis error is logged; the loop goes on."""
    if interval_s is None:
        test_ttl_s = ctx.settings.test_recovery_ttl_s
        interval_s = test_ttl_s / 3 if test_ttl_s else INTERVAL_S
    reconciler = Reconciler(ctx)
    while True:
        try:
            reconciler.run_pass()
        except RedisError as exc:
            log.warning("reconcile: Redis error, will try again: %s", type(exc).__name__)
        except Exception:
            log.exception("reconcile: unexpected error, will try again")
        if stop.wait(interval_s):
            return
